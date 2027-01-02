"""Votes must never be lost, and voters must never be told otherwise."""

import html
import re
from contextvars import Context
from types import SimpleNamespace

import pymysql
import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.models import (
    ApprovalBallot,
    ApprovalVote,
    CandidateVote,
    CumulativeVote,
    Meeting,
    Motion,
    Option,
    PreferenceBallot,
    PreferenceVote,
    ScoreVote,
    Voter,
    YesNoVote,
)
from app.services.voting import ballots

# Each motion type's vote table, and the column holding the voter's number (if any).
VOTE_TABLES = {
    "YES_NO": (YesNoVote, None),
    "FPTP": (CandidateVote, None),
    "PREFERENCE": (PreferenceVote, "preference_rank"),
    "SCORE": (ScoreVote, "score"),
    "CUMULATIVE": (CumulativeVote, "points"),
    "APPROVAL": (ApprovalVote, None),
}
ALL_TYPES = tuple(VOTE_TABLES)

RECORDED = "Your vote for this motion has been recorded."
NOT_SAVED = "Your vote was not saved"
OUTDATED = "This motion was changed after you opened it, so your vote was not saved."

DEADLOCK = 1213
LOCK_WAIT_TIMEOUT = 1205


class Browser:
    """One person's browser. Every request gets its own database session, as when live."""

    def __init__(self, app, user=None):
        self._client = app.test_client()
        if user is not None:
            with self._client.session_transaction() as session:
                session["_user_id"] = str(user.id)
                session["_fresh"] = True

    def get(self, url):
        return self._read(
            Context().run(self._client.get, url, follow_redirects=True)
        )

    def post(self, url, form):
        return self._read(
            Context().run(self._client.post, url, data=form, follow_redirects=True)
        )

    @staticmethod
    def _read(response):
        response.page = html.unescape(response.get_data(as_text=True))
        return response


@pytest.fixture()
def voter(app):
    return Browser(app)


@pytest.fixture()
def host(app, admin_user):
    return Browser(app, admin_user)


@pytest.fixture()
def make_motion(db_session, admin_user):
    """Create a motion of the given type, with one voter."""

    def create(motion_type, status="OPEN"):
        meeting = Meeting(title="Annual General Meeting", admin_id=admin_user.id)
        db_session.add(meeting)
        db_session.flush()
        motion = Motion(
            meeting_id=meeting.id,
            title="Presidnet",
            type=motion_type,
            status=status,
            num_winners=1 if motion_type == "PREFERENCE" else None,
            score_max=10 if motion_type == "SCORE" else None,
            budget_points=10 if motion_type == "CUMULATIVE" else None,
        )
        member = Voter(
            meeting_id=meeting.id, student_id="S1", name="Member", code=f"V{meeting.id}"
        )
        db_session.add_all([motion, member])
        db_session.flush()
        names = ["Yes", "No", "Abstain"] if motion_type == "YES_NO" else ["Alice", "Bob"]
        options = [Option(motion_id=motion.id, text=name) for name in names]
        db_session.add_all(options)
        db_session.commit()
        return SimpleNamespace(
            id=motion.id,
            type=motion_type,
            option_ids=[option.id for option in options],
            option_names=names,
            meeting_url=f"/admin/meetings/{meeting.id}",
            vote_url=f"/vote/{member.code}/motion/{motion.id}",
            dashboard_url=f"/vote/{member.code}",
        )

    return create


@pytest.fixture()
def fail_commits(monkeypatch):
    """Make the next commits fail after the vote's rows were sent to the database."""

    def fail(times, code):
        real_commit = Session.commit
        failures = iter(range(times))

        def commit(session):
            if next(failures, None) is None:
                return real_commit(session)
            session.flush()
            raise OperationalError(
                "COMMIT", {}, pymysql.err.OperationalError(code, "simulated failure")
            )

        monkeypatch.setattr(Session, "commit", commit)
        monkeypatch.setattr(ballots.time, "sleep", lambda seconds: None)

    return fail


def fill_in(motion, favourite=0):
    """The form a browser sends for a voter who prefers the given option."""
    first = motion.option_ids[favourite]
    second = motion.option_ids[1 - favourite]
    return {
        "YES_NO": {"option": first},
        "FPTP": {"option": first},
        "PREFERENCE": {f"opt_{first}_rank": 1, f"opt_{second}_rank": 2},
        "SCORE": {f"opt_{first}_score": 9, f"opt_{second}_score": 1},
        "CUMULATIVE": {f"opt_{first}_points": 7, f"opt_{second}_points": 3},
        "APPROVAL": {"approval_options": [first]},
    }[motion.type]


def expected_votes(motion, favourite=0):
    """What saved_votes() returns for the same voter."""
    first = motion.option_ids[favourite]
    second = motion.option_ids[1 - favourite]
    return {
        "YES_NO": {first: None},
        "FPTP": {first: None},
        "PREFERENCE": {first: 1, second: 2},
        "SCORE": {first: 9, second: 1},
        "CUMULATIVE": {first: 7, second: 3},
        "APPROVAL": {first: None},
    }[motion.type]


@pytest.fixture()
def saved_votes(db_session):
    def read(motion):
        db_session.expire_all()
        model, column = VOTE_TABLES[motion.type]
        votes = model.query.filter_by(motion_id=motion.id, status="active").all()
        return {vote.option_id: column and getattr(vote, column) for vote in votes}

    return read


@pytest.fixture()
def saved_motion(db_session):
    def read(motion):
        db_session.expire_all()
        return db_session.get(Motion, motion.id)

    return read


@pytest.fixture()
def motion_details(saved_motion):
    """Everything that an edit could change."""

    def read(motion):
        saved = saved_motion(motion)
        details = {
            column.key: getattr(saved, column.key)
            for column in Motion.__table__.columns
            if column.key != "status"
        }
        details["options"] = [(option.id, option.text) for option in saved.options]
        return details

    return read


def count_saved_rows():
    return sum(model.query.count() for model in ballots.BALLOT_MODELS)


def open_ballot_page(browser, motion):
    """Open the ballot page, and return the version that it will send back."""
    page = browser.get(motion.vote_url).page
    versions = set(re.findall(r'name="ballot_version" value="([^"]+)"', page))
    assert len(versions) == 1  # the mobile and desktop forms agree
    return {"ballot_version": versions.pop()}


def edit(browser, motion, **changes):
    """Save the Edit Motion dialog, sending the fields that a browser would send."""
    form = {"title": "President", "type": motion.type, "num_winners": "1"}
    if motion.type != "YES_NO":
        form["options"] = "\r\n".join(motion.option_names)
    form.update(
        {
            "YES_NO": {"approved_threshold_pct": "50"},
            "SCORE": {"score_max": "10"},
            "CUMULATIVE": {"budget_points": "10"},
            "APPROVAL": {
                "approval_threshold_type": "percentage",
                "approval_threshold_value": "50",
                "approval_percentage_basis": "ballots_cast",
            },
        }.get(motion.type, {})
    )
    form.update(changes)
    return browser.post(f"/admin/motion/{motion.id}/update", form)


def set_status(browser, motion, status):
    return browser.post(f"/update_motion_status/{motion.id}", {"status": status})


def dialog_text(page, dialog_id):
    """The words that somebody sees in a dialog."""
    dialog = re.search(
        rf'<div class="modal fade" id="{dialog_id}".*?</form>', page, re.DOTALL
    ).group()
    return " ".join(re.sub(r"<[^>]+>", " ", dialog).split())


# --- Voting ---------------------------------------------------------------------------


@pytest.mark.parametrize("motion_type", ALL_TYPES)
def test_vote_is_saved_and_can_be_changed(motion_type, voter, make_motion, saved_votes):
    motion = make_motion(motion_type)

    assert RECORDED in voter.post(motion.vote_url, fill_in(motion)).page
    assert saved_votes(motion) == expected_votes(motion)

    assert RECORDED in voter.post(motion.vote_url, fill_in(motion, favourite=1)).page
    assert saved_votes(motion) == expected_votes(motion, favourite=1)
    assert "Voted" in voter.get(motion.dashboard_url).page


@pytest.mark.parametrize("motion_type", ["YES_NO", "FPTP", "SCORE", "CUMULATIVE"])
def test_empty_form_is_not_reported_as_recorded(
    motion_type, voter, make_motion, saved_votes
):
    motion = make_motion(motion_type)

    response = voter.post(motion.vote_url, {})
    assert response.status_code == 400
    assert NOT_SAVED in response.page
    assert RECORDED not in response.page
    assert count_saved_rows() == 0

    # It must not wipe an earlier vote either.
    voter.post(motion.vote_url, fill_in(motion))
    assert NOT_SAVED in voter.post(motion.vote_url, {}).page
    assert saved_votes(motion) == expected_votes(motion)


def test_blank_ballots_still_count_where_they_are_allowed(voter, make_motion):
    preference = make_motion("PREFERENCE")
    approval = make_motion("APPROVAL")

    assert RECORDED in voter.post(preference.vote_url, {}).page
    assert RECORDED in voter.post(approval.vote_url, {"approval_none": "1"}).page

    assert PreferenceBallot.query.filter_by(motion_id=preference.id).count() == 1
    assert ApprovalBallot.query.filter_by(motion_id=approval.id).one().none_above is True


@pytest.mark.parametrize(
    "motion_type, field, values",
    [
        ("PREFERENCE", "rank", ["0", "1.5", "first"]),
        ("SCORE", "score", ["-1", "10.5", "nan", "inf", "high"]),
        ("CUMULATIVE", "points", ["-1", "9", "nan", "inf", "all"]),
    ],
)
def test_invalid_number_is_rejected_and_shown_again(
    motion_type, field, values, voter, make_motion
):
    motion = make_motion(motion_type)

    for value in values:
        response = voter.post(
            motion.vote_url, {f"opt_{motion.option_ids[0]}_{field}": value}
        )
        assert response.status_code == 400, value
        assert NOT_SAVED in response.page, value
        assert f'value="{value}"' in response.page

    assert count_saved_rows() == 0


def test_option_from_another_motion_is_rejected(voter, make_motion):
    for motion_type in ("YES_NO", "FPTP", "APPROVAL"):
        other_motion = make_motion(motion_type)
        motion = make_motion(motion_type)
        assert OUTDATED in voter.post(motion.vote_url, fill_in(other_motion)).page

    assert count_saved_rows() == 0


def test_vote_after_closing_is_not_saved(voter, db_session, make_motion):
    motion = make_motion("FPTP")
    db_session.get(Motion, motion.id).status = "CLOSED"
    db_session.commit()

    page = voter.post(motion.vote_url, fill_in(motion)).page

    assert "This poll is closed" in page
    assert RECORDED not in page
    assert count_saved_rows() == 0


# --- Database problems while saving ---------------------------------------------------


@pytest.mark.parametrize("motion_type", ALL_TYPES)
def test_deadlock_is_retried_until_the_vote_is_saved(
    motion_type, voter, make_motion, saved_votes, fail_commits
):
    motion = make_motion(motion_type)
    fail_commits(times=ballots.MAX_SAVE_ATTEMPTS - 1, code=DEADLOCK)

    assert RECORDED in voter.post(motion.vote_url, fill_in(motion)).page
    assert saved_votes(motion) == expected_votes(motion)


@pytest.mark.parametrize("motion_type", ALL_TYPES)
def test_failed_save_is_reported_to_the_voter(
    motion_type, voter, make_motion, fail_commits, caplog
):
    motion = make_motion(motion_type)
    fail_commits(times=ballots.MAX_SAVE_ATTEMPTS, code=DEADLOCK)

    response = voter.post(motion.vote_url, fill_in(motion))

    assert response.request.path == motion.dashboard_url
    assert NOT_SAVED in response.page
    assert RECORDED not in response.page
    assert count_saved_rows() == 0
    # The server log explains the failure without revealing how the person voted.
    assert f"Vote on motion {motion.id} not saved" in caplog.text
    assert "option_id" not in caplog.text


def test_error_that_will_not_go_away_is_not_retried(voter, make_motion, fail_commits):
    motion = make_motion("FPTP")
    fail_commits(times=1, code=LOCK_WAIT_TIMEOUT)  # a second try would succeed

    assert NOT_SAVED in voter.post(motion.vote_url, fill_in(motion)).page
    assert count_saved_rows() == 0


# --- Editing and opening a motion -----------------------------------------------------


@pytest.mark.parametrize("motion_type", ALL_TYPES)
def test_opened_motion_can_never_be_edited(
    motion_type, voter, host, make_motion, saved_votes, motion_details
):
    motion = make_motion(motion_type)
    original = motion_details(motion)
    new_type = "FPTP" if motion_type == "SCORE" else "SCORE"

    def assert_locked():
        for changes in ({}, {"type": new_type, "options": "Cara\r\nDan"}):
            response = edit(host, motion, **changes)
            assert response.status_code == 409
            assert "can no longer be edited" in response.get_json()["error"]
        assert motion_details(motion) == original

    assert_locked()  # open, and nobody has voted
    voter.post(motion.vote_url, fill_in(motion))
    assert_locked()
    set_status(host, motion, "CLOSED")
    assert_locked()
    assert saved_votes(motion) == expected_votes(motion)


@pytest.mark.parametrize("motion_type", ALL_TYPES)
def test_draft_can_be_edited_until_it_is_opened(
    motion_type, host, make_motion, saved_motion
):
    motion = make_motion(motion_type, status="DRAFT")

    assert edit(host, motion, title="President").status_code == 200
    edited = saved_motion(motion)
    assert (edited.title, edited.type) == ("President", motion_type)
    assert [option.text for option in edited.options] == motion.option_names

    set_status(host, motion, "OPEN")
    assert edit(host, motion, title="Treasurer").status_code == 409
    assert saved_motion(motion).title == "President"


def test_draft_can_change_type_and_candidates(host, make_motion, saved_motion):
    motion = make_motion("FPTP", status="DRAFT")

    response = edit(
        host, motion, type="SCORE", options="Alice\r\n\r\n Cara ", score_max="5"
    )

    assert response.status_code == 200
    edited = saved_motion(motion)
    assert (edited.type, edited.score_max) == ("SCORE", 5)
    assert [option.text for option in edited.options] == ["Alice", "Cara"]


def test_draft_with_votes_is_locked(
    voter, host, db_session, make_motion, saved_votes
):
    """Motions could be moved back to Draft before opening became final."""
    motion = make_motion("FPTP")
    voter.post(motion.vote_url, fill_in(motion))
    db_session.get(Motion, motion.id).status = "DRAFT"
    db_session.commit()

    assert edit(host, motion).status_code == 409
    assert saved_votes(motion) == expected_votes(motion)


def test_opened_motion_never_goes_back_to_draft(
    voter, host, make_motion, saved_motion, saved_votes
):
    motion = make_motion("FPTP")
    voter.post(motion.vote_url, fill_in(motion))

    for requested, expected in [
        ("DRAFT", "OPEN"),
        ("CLOSED", "CLOSED"),
        ("DRAFT", "CLOSED"),
        ("OPEN", "OPEN"),
    ]:
        set_status(host, motion, requested)
        assert saved_motion(motion).status == expected

    assert saved_votes(motion) == expected_votes(motion)


def test_draft_changes_status_only_by_being_opened(host, make_motion, saved_motion):
    motion = make_motion("FPTP", status="DRAFT")

    set_status(host, motion, "CLOSED")  # would lock it without a warning
    assert saved_motion(motion).status == "DRAFT"
    edit(host, motion, status="OPEN")
    assert saved_motion(motion).status == "DRAFT"

    set_status(host, motion, "OPEN")
    assert saved_motion(motion).status == "OPEN"


def test_motion_without_candidates_cannot_be_opened(host, make_motion, saved_motion):
    motion = make_motion("FPTP", status="DRAFT")
    assert edit(host, motion, options="").status_code == 200
    host.get(motion.meeting_url)  # the dialog reloads the page, showing "Motion updated"

    page = set_status(host, motion, "OPEN").page

    assert "Add candidates before opening this motion." in page
    assert saved_motion(motion).status == "DRAFT"


@pytest.mark.parametrize(
    "motion_type, rule",
    [
        ("YES_NO", "Threshold 50% of Yes and No votes"),
        ("FPTP", ""),
        ("PREFERENCE", "Winners 1"),
        ("SCORE", "Max score 10"),
        ("CUMULATIVE", "Budget points 10"),
        ("APPROVAL", "Threshold 50% of ballots cast"),
    ],
)
def test_host_is_shown_what_will_be_locked_before_opening(
    motion_type, rule, host, make_motion
):
    motion = make_motion(motion_type, status="DRAFT")
    edit(host, motion)  # fills in the counting rules, as the dialog would

    page = host.get(motion.meeting_url).page
    warning = dialog_text(page, f"statusModal{motion.id}")
    assert "Open this motion for voting?" in warning
    assert "can't be edited or moved back to Draft" in warning
    assert f"Title President Type {motion_type}" in warning
    if motion_type != "YES_NO":
        assert "Candidates Alice Bob" in warning
    assert rule in warning
    assert page.count('edit-motion-btn"') == 2  # phone and desktop buttons
    assert 'locked-motion-btn"' not in page

    page = set_status(host, motion, "OPEN").page
    assert "Open this motion for voting?" not in page
    assert dialog_text(page, f"statusModal{motion.id}").endswith("Open Closed Update")
    assert page.count('locked-motion-btn"') == 2
    assert 'edit-motion-btn"' not in page


# --- Ballot pages left open while the host makes changes ------------------------------


@pytest.mark.parametrize("motion_type", ALL_TYPES[1:])
def test_ballot_page_opened_before_a_candidate_change_is_rejected(
    motion_type, voter, host, make_motion
):
    motion = make_motion(motion_type, status="DRAFT")
    opened_before_edit = open_ballot_page(voter, motion)
    assert edit(host, motion, options="Alice\r\nBobby").status_code == 200
    set_status(host, motion, "OPEN")

    # Blank forms matter too: they would count as a vote for nobody.
    for choices in (fill_in(motion), {}):
        response = voter.post(motion.vote_url, {**opened_before_edit, **choices})
        assert OUTDATED in response.page
        assert RECORDED not in response.page
        # The voter is taken to the new ballot, ready to vote again.
        assert response.request.path == motion.vote_url
        assert "Bobby" in response.page

    assert count_saved_rows() == 0


def test_ballot_page_opened_before_a_type_change_is_rejected(voter, host, make_motion):
    motion = make_motion("FPTP", status="DRAFT")
    opened_before_edit = open_ballot_page(voter, motion)
    assert edit(host, motion, type="PREFERENCE").status_code == 200
    set_status(host, motion, "OPEN")

    # Without the version check, this would be saved as a blank preference ballot.
    page = voter.post(motion.vote_url, {**opened_before_edit, **fill_in(motion)}).page

    assert OUTDATED in page
    assert count_saved_rows() == 0


def test_vote_on_a_deleted_motion_is_not_reported_as_recorded(
    voter, host, make_motion
):
    motion = make_motion("FPTP")
    assert host.post(f"/admin/motion/{motion.id}/delete", {}).status_code == 200

    response = voter.post(motion.vote_url, fill_in(motion))

    assert response.request.path == motion.dashboard_url
    assert "This motion is no longer available. Your vote was not saved." in response.page
    assert RECORDED not in response.page
    assert "This motion is no longer available." in voter.get(motion.vote_url).page
    assert count_saved_rows() == 0

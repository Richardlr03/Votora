from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    ApprovalBallot,
    ApprovalVote,
    Meeting,
    Motion,
    Option,
    PreferenceBallot,
    PreferenceVote,
    Voter,
    YesNoVote,
)


def test_approval_ballot_is_editable_and_none_above_is_exclusive(client, db_session):
    meeting = Meeting(title="Approval Route Meeting")
    db_session.add(meeting)
    db_session.flush()
    voter = Voter(meeting_id=meeting.id, student_id="APP1", name="Approver", code="APPROUTE")
    motion = Motion(
        meeting_id=meeting.id,
        title="Committee",
        type="APPROVAL",
        status="OPEN",
        approval_threshold_type="percentage",
        approval_threshold_value=50,
        approval_percentage_basis="ballots_cast",
    )
    db_session.add_all([voter, motion])
    db_session.flush()
    alice = Option(motion_id=motion.id, text="Alice")
    bob = Option(motion_id=motion.id, text="Bob")
    db_session.add_all([alice, bob])
    db_session.commit()
    url = f"/vote/{voter.code}/motion/{motion.id}"

    assert client.post(url, data={"approval_options": [str(alice.id), str(bob.id)]}).status_code == 302
    assert ApprovalVote.query.filter_by(voter_id=voter.id, motion_id=motion.id).count() == 2

    assert client.post(url, data={"approval_none": "1"}).status_code == 302
    ballot = ApprovalBallot.query.filter_by(voter_id=voter.id, motion_id=motion.id).one()
    assert ballot.none_above is True
    assert ApprovalVote.query.filter_by(voter_id=voter.id, motion_id=motion.id).count() == 0

    response = client.post(
        url,
        data={"approval_options": str(alice.id), "approval_none": "1"},
    )
    assert response.status_code == 400
    db_session.refresh(ballot)
    assert ballot.none_above is True


def test_approval_ballot_cannot_be_edited_after_close(client, db_session):
    meeting = Meeting(title="Closed Approval Meeting")
    db_session.add(meeting)
    db_session.flush()
    voter = Voter(meeting_id=meeting.id, student_id="APP2", name="Approver", code="APPCLOSE")
    motion = Motion(meeting_id=meeting.id, title="Committee", type="APPROVAL", status="CLOSED")
    db_session.add_all([voter, motion])
    db_session.flush()
    option = Option(motion_id=motion.id, text="Alice")
    db_session.add(option)
    db_session.commit()

    response = client.post(
        f"/vote/{voter.code}/motion/{motion.id}",
        data={"approval_options": str(option.id)},
    )
    assert response.status_code == 302
    assert ApprovalBallot.query.count() == 0


def test_voter_dashboard_invalid_code_renders_invalid_page(client):
    response = client.get("/vote/INVALID01")
    assert response.status_code == 200
    html = response.get_data(as_text=True).lower()
    assert "invalid voting link" in html


def test_qr_join_page_renders_for_open_meeting(client, db_session):
    meeting = Meeting(
        title="QR Join Meeting",
        join_token="join-token-123",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.commit()

    response = client.get("/join/meeting/join-token-123")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "QR Join Meeting" in html
    assert "Member ID" in html
    assert "Full name" in html


def test_qr_join_page_renders_custom_member_id_label(client, db_session):
    meeting = Meeting(
        title="Custom Label Meeting",
        join_token="join-token-custom",
        registration_open=True,
        member_id_label="Employee number",
    )
    db_session.add(meeting)
    db_session.commit()

    response = client.get("/join/meeting/join-token-custom")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Employee number" in html


def test_qr_join_creates_voter_and_redirects_to_dashboard(client, db_session):
    meeting = Meeting(
        title="Registration Meeting",
        join_token="join-token-abc",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.commit()

    response = client.post(
        "/join/meeting/join-token-abc",
        data={"student_id": "500123456", "name": "Taylor Smith"},
    )

    assert response.status_code == 302

    voter = Voter.query.filter_by(meeting_id=meeting.id, student_id="500123456").first()
    assert voter is not None
    assert voter.name == "Taylor Smith"
    assert response.headers["Location"].endswith(f"/vote/{voter.code}")


def test_qr_join_rejects_duplicate_student_id(client, db_session):
    meeting = Meeting(
        title="Duplicate Meeting",
        join_token="join-token-dup",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.commit()

    existing = Voter(
        meeting_id=meeting.id,
        student_id="500123456",
        name="Existing User",
        code="EXIST123",
    )
    db_session.add(existing)
    db_session.commit()

    response = client.post(
        "/join/meeting/join-token-dup",
        data={"student_id": "500123456", "name": "New User"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "already joined the meeting" in html


def test_qr_join_welcome_back_when_member_id_and_name_match(client, db_session):
    meeting = Meeting(
        title="Welcome Back Meeting",
        join_token="join-token-welcome",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.flush()

    existing = Voter(
        meeting_id=meeting.id,
        student_id="500123456",
        name="Taylor Smith",
        code="WELCOME1",
    )
    db_session.add(existing)
    db_session.commit()

    response = client.post(
        "/join/meeting/join-token-welcome",
        data={"student_id": "500123456", "name": "Taylor Smith"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/vote/WELCOME1")


def test_qr_join_welcome_back_ignores_name_case_and_spacing(client, db_session):
    meeting = Meeting(
        title="Case Insensitive Meeting",
        join_token="join-token-case",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.flush()

    existing = Voter(
        meeting_id=meeting.id,
        student_id="500123457",
        name="Taylor Smith",
        code="WELCOME2",
    )
    db_session.add(existing)
    db_session.commit()

    response = client.post(
        "/join/meeting/join-token-case",
        data={"student_id": "500123457", "name": "  taylor   smith "},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/vote/WELCOME2")


def test_qr_join_closed_registration_allows_returning_voter(client, db_session):
    meeting = Meeting(
        title="Closed Returning Meeting",
        join_token="join-token-return",
        registration_open=False,
    )
    db_session.add(meeting)
    db_session.flush()

    existing = Voter(
        meeting_id=meeting.id,
        student_id="500123458",
        name="Taylor Smith",
        code="RETURN01",
    )
    db_session.add(existing)
    db_session.commit()

    response = client.post(
        "/join/meeting/join-token-return",
        data={"student_id": "500123458", "name": "Taylor Smith"},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/vote/RETURN01")


def test_qr_join_error_clears_after_reload(client, db_session):
    meeting = Meeting(
        title="Reload Meeting",
        join_token="join-token-reload",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.flush()

    existing = Voter(
        meeting_id=meeting.id,
        student_id="500123456",
        name="Existing User",
        code="RELOAD01",
    )
    db_session.add(existing)
    db_session.commit()

    client.post(
        "/join/meeting/join-token-reload",
        data={"student_id": "500123456", "name": "New User"},
        follow_redirects=True,
    )

    response = client.get("/join/meeting/join-token-reload")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "already joined the meeting" not in html


def test_qr_join_blocks_closed_registration(client, db_session):
    meeting = Meeting(
        title="Closed Meeting",
        join_token="join-token-closed",
        registration_open=False,
    )
    db_session.add(meeting)
    db_session.commit()

    response = client.post(
        "/join/meeting/join-token-closed",
        data={"student_id": "500123456", "name": "Taylor Smith"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Registration is closed for this meeting." in html


def test_qr_join_closed_registration_page_shows_returning_voter_form(client, db_session):
    meeting = Meeting(
        title="Closed Form Meeting",
        join_token="join-token-closed-form",
        registration_open=False,
    )
    db_session.add(meeting)
    db_session.commit()

    response = client.get("/join/meeting/join-token-closed-form")

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Registration is closed for new voters." in html
    assert "Already joined?" in html
    assert 'name="student_id"' in html


def _failed_commit(session):
    session.rollback()
    return False


def test_qr_join_handles_concurrent_integrity_error(client, db_session, monkeypatch):
    meeting = Meeting(
        title="Concurrent Join Meeting",
        join_token="join-token-race",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.flush()

    existing = Voter(
        meeting_id=meeting.id,
        student_id="500123456",
        name="Existing User",
        code="RACE1234",
    )
    db_session.add(existing)
    db_session.commit()

    monkeypatch.setattr("app.routes.public.commit_session", _failed_commit)

    response = client.post(
        "/join/meeting/join-token-race",
        data={"student_id": "500123456", "name": "New User"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "already joined the meeting" in html


def test_qr_join_integrity_error_without_existing_voter_shows_retry_message(
    client, db_session, monkeypatch
):
    meeting = Meeting(
        title="Retry Join Meeting",
        join_token="join-token-retry",
        registration_open=True,
    )
    db_session.add(meeting)
    db_session.commit()

    monkeypatch.setattr("app.routes.public.commit_session", _failed_commit)

    response = client.post(
        "/join/meeting/join-token-retry",
        data={"student_id": "500999999", "name": "New User"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "Please try again" in html


def test_vote_motion_handles_concurrent_integrity_error(client, db_session, monkeypatch):
    meeting = Meeting(title="Vote Race Meeting")
    db_session.add(meeting)
    db_session.flush()

    voter = Voter(
        meeting_id=meeting.id,
        student_id="500888888",
        name="Vote Race Voter",
        code="VOTERACE",
    )
    motion = Motion(meeting_id=meeting.id, title="Approve budget", type="YES_NO", status="OPEN")
    db_session.add_all([voter, motion])
    db_session.flush()

    yes_option = Option(motion_id=motion.id, text="Yes")
    no_option = Option(motion_id=motion.id, text="No")
    db_session.add_all([yes_option, no_option])
    db_session.commit()

    def rejected_commit(session):
        raise IntegrityError("COMMIT", {}, Exception("simulated conflict"))

    monkeypatch.setattr(Session, "commit", rejected_commit)

    response = client.post(
        f"/vote/{voter.code}/motion/{motion.id}",
        data={"option": str(yes_option.id)},
    )

    assert response.status_code == 302
    assert response.headers["Location"].endswith(f"/vote/{voter.code}")
    assert YesNoVote.query.count() == 0

    page = client.get(response.headers["Location"]).get_data(as_text=True)
    assert "Your vote was not saved" in page
    assert "has been recorded" not in page


def test_yes_no_vote_upsert_last_choice_wins(client, db_session):
    meeting = Meeting(title="Upsert Route Meeting")
    db_session.add(meeting)
    db_session.flush()

    voter = Voter(
        meeting_id=meeting.id,
        student_id="610000002",
        name="Route Upsert Voter",
        code="UPSERT02",
    )
    motion = Motion(
        meeting_id=meeting.id,
        title="Approve budget",
        type="YES_NO",
        status="OPEN",
    )
    db_session.add_all([voter, motion])
    db_session.flush()

    yes_option = Option(motion_id=motion.id, text="Yes")
    no_option = Option(motion_id=motion.id, text="No")
    db_session.add_all([yes_option, no_option])
    db_session.commit()

    vote_url = f"/vote/{voter.code}/motion/{motion.id}"
    client.post(vote_url, data={"option": str(yes_option.id)})
    client.post(vote_url, data={"option": str(no_option.id)})

    votes = YesNoVote.query.filter_by(voter_id=voter.id, motion_id=motion.id).all()
    assert len(votes) == 1
    assert votes[0].option_id == no_option.id


def test_empty_preference_ballot_is_recorded_as_submitted(client, db_session):
    meeting = Meeting(title="Blank Preference Meeting")
    db_session.add(meeting)
    db_session.flush()

    voter = Voter(
        meeting_id=meeting.id,
        student_id="620000001",
        name="Blank Ballot Voter",
        code="BLANK001",
    )
    motion = Motion(
        meeting_id=meeting.id,
        title="Committee election",
        type="PREFERENCE",
        status="OPEN",
        num_winners=1,
    )
    db_session.add_all([voter, motion])
    db_session.flush()
    db_session.add_all(
        [
            Option(motion_id=motion.id, text="Alice"),
            Option(motion_id=motion.id, text="Bob"),
        ]
    )
    db_session.commit()

    response = client.post(
        f"/vote/{voter.code}/motion/{motion.id}",
        data={},
    )

    assert response.status_code == 302
    ballot = PreferenceBallot.query.filter_by(
        voter_id=voter.id, motion_id=motion.id
    ).one()
    assert ballot.status == "active"
    assert PreferenceVote.query.filter_by(
        voter_id=voter.id, motion_id=motion.id
    ).count() == 0

    dashboard = client.get(f"/vote/{voter.code}").get_data(as_text=True)
    assert "Voted" in dashboard


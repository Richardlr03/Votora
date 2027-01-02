"""Check and save voters' ballots.

submit_ballot() returns only once the database has committed the ballot. Anything else
raises a BallotError, so a voter is never told their vote was recorded when it was not.
"""

import hashlib
import math
import random
import time

from flask import current_app
from sqlalchemy import select, union
from sqlalchemy.exc import SQLAlchemyError

from app.models import (
    ApprovalBallot,
    ApprovalVote,
    CandidateVote,
    CumulativeVote,
    Motion,
    PreferenceBallot,
    PreferenceVote,
    ScoreVote,
    Voter,
    YesNoVote,
)
from app.services.voting.approval import validate_approval_ballot
from app.services.voting.simple_vote import upsert_single_option_vote

DEFAULT_SCORE_MAX = 10
MAX_SAVE_ATTEMPTS = 5
MYSQL_DEADLOCK = 1213

MOTION_LOCKED_MESSAGE = (
    "This motion has been opened for voting, so it can no longer be edited. "
    "If something is wrong, close it and add a new motion."
)

# Every table that can hold part of a ballot.
BALLOT_MODELS = (
    YesNoVote,
    CandidateVote,
    PreferenceBallot,
    PreferenceVote,
    ScoreVote,
    CumulativeVote,
    ApprovalBallot,
    ApprovalVote,
)


class BallotError(Exception):
    """The ballot was not saved. The message is written for the voter."""


class BallotClosed(BallotError):
    """The motion is not open for voting."""

    def __init__(self):
        super().__init__("This poll is closed and can no longer be edited.")


class BallotOutdated(BallotError):
    """The motion changed after the voter opened the ballot page."""

    def __init__(self):
        super().__init__(
            "This motion was changed after you opened it, so your vote was not saved. "
            "Please check your choices and submit again."
        )


class BallotInvalid(BallotError):
    """The voter needs to correct their choices."""

    def __init__(self, reason):
        super().__init__(f"Your vote was not saved. {reason}")


class BallotNotSaved(BallotError):
    """The database could not save the ballot."""

    def __init__(self):
        super().__init__(
            "Your vote was not saved because of a temporary problem. Please try again."
        )


def ballot_version(motion):
    """Fingerprint what a ballot page offers, to spot pages opened before an edit."""
    options = sorted((option.id, option.text) for option in motion.options)
    contents = repr((motion.type, motion.score_max, motion.budget_points, options))
    return hashlib.sha256(contents.encode("utf-8")).hexdigest()[:16]


def motion_ids_with_votes(session, motion_ids):
    """Return which of these motions somebody has already voted on."""
    motion_ids = list(motion_ids)
    if not motion_ids:
        return set()
    voted = union(
        *(
            select(model.motion_id).where(model.motion_id.in_(motion_ids)).distinct()
            for model in BALLOT_MODELS
        )
    )
    return set(session.scalars(voted))


def locked_motion_ids(session, motions):
    """Return which of these motions can no longer be edited.

    Opening a motion locks it for good. A draft with votes is locked too: some motions
    were moved back to Draft before opening became final.
    """
    opened = {motion.id for motion in motions if motion.status != "DRAFT"}
    drafts = {motion.id for motion in motions if motion.status == "DRAFT"}
    return opened | motion_ids_with_votes(session, drafts)


def submit_ballot(session, voter_id, motion_id, form):
    """Save the submitted ballot, replacing any earlier one. Raises BallotError if not."""
    for attempt in range(1, MAX_SAVE_ATTEMPTS + 1):
        try:
            _save_ballot(session, voter_id, motion_id, form)
            return
        except BallotError:
            session.rollback()
            raise
        except SQLAlchemyError as exc:
            session.rollback()
            # Log only the database's own message: the full error lists the query
            # parameters, which would reveal how this person voted.
            reason = getattr(exc, "orig", None) or type(exc).__name__
            current_app.logger.warning(
                "Vote on motion %s not saved (attempt %s of %s): %s",
                motion_id,
                attempt,
                MAX_SAVE_ATTEMPTS,
                reason,
            )
            if attempt == MAX_SAVE_ATTEMPTS or not _is_temporary(exc):
                raise BallotNotSaved() from None
            time.sleep(random.uniform(0.02, 0.1) * attempt)


def _is_temporary(exc):
    """Deadlocks and dropped connections normally succeed on another attempt."""
    if getattr(exc, "connection_invalidated", False):
        return True
    details = getattr(getattr(exc, "orig", None), "args", ())
    return bool(details) and details[0] == MYSQL_DEADLOCK


def _save_ballot(session, voter_id, motion_id, form):
    # Start a new transaction, so that everything read after the locks below is current
    # rather than from a snapshot taken when the request began.
    session.rollback()

    # One ballot at a time per voter: the second half of a double tap waits here, then
    # replaces the first instead of colliding with it.
    voter = session.get(Voter, voter_id, with_for_update=True)
    # Voters share this lock with each other, but the host cannot edit or close the
    # motion until the ballot is saved.
    motion = session.get(Motion, motion_id, with_for_update={"read": True})
    if voter is None or motion is None or motion.status != "OPEN":
        raise BallotClosed()

    current_version = ballot_version(motion)
    if form.get("ballot_version", current_version) != current_version:
        raise BallotOutdated()

    if motion.type == "PREFERENCE":
        choices = _read_ranks(motion, form)
        _save_submission(session, PreferenceBallot, voter_id, motion_id)
        _save_choices(session, PreferenceVote, voter_id, motion_id, choices)
    elif motion.type == "SCORE":
        choices = _read_scores(motion, form)
        _save_choices(session, ScoreVote, voter_id, motion_id, choices)
    elif motion.type == "CUMULATIVE":
        choices = _read_points(motion, form)
        _save_choices(session, CumulativeVote, voter_id, motion_id, choices)
    elif motion.type == "APPROVAL":
        choices, none_above = _read_approvals(motion, form)
        _save_submission(
            session, ApprovalBallot, voter_id, motion_id, none_above=none_above
        )
        _save_choices(session, ApprovalVote, voter_id, motion_id, choices)
    else:
        option_id = _read_selected_option(motion, form)
        vote_model = CandidateVote if motion.type == "FPTP" else YesNoVote
        upsert_single_option_vote(session, vote_model, voter_id, motion_id, option_id)

    session.commit()


# The _read_* functions check the form and return {option_id: {column: value}}.


def _read_selected_option(motion, form):
    selected = form.get("option")
    if not selected:
        raise BallotInvalid("Please select an option.")
    if selected not in {str(option.id) for option in motion.options}:
        raise BallotOutdated()
    return int(selected)


def _read_numbers(motion, form, field, convert, error):
    """Read each option's number, such as opt_12_rank, leaving out blank ones."""
    numbers = {}
    for option in motion.options:
        raw = (form.get(f"opt_{option.id}_{field}") or "").strip()
        if not raw:
            continue
        try:
            numbers[option.id] = convert(raw)
        except ValueError:
            raise BallotInvalid(error) from None
    return numbers


def _finite_number(raw):
    number = float(raw)
    if not math.isfinite(number):
        raise ValueError("not a finite number")
    return number


def _read_ranks(motion, form):
    def rank(raw):
        number = int(raw)
        if number < 1:
            raise ValueError("rank below 1")
        return number

    # Leaving every candidate blank is a valid ballot that supports nobody.
    ranks = _read_numbers(
        motion, form, "rank", rank, "Ranks must be whole numbers, starting from 1."
    )
    return {option_id: {"preference_rank": value} for option_id, value in ranks.items()}


def _read_scores(motion, form):
    score_max = motion.score_max or DEFAULT_SCORE_MAX

    def score(raw):
        number = round(_finite_number(raw), 1)
        if not 0 <= number <= score_max:
            raise ValueError("score out of range")
        return number

    scores = _read_numbers(
        motion, form, "score", score, f"Scores must be numbers from 0 to {score_max}."
    )
    if not scores:
        raise BallotInvalid("Please score at least one candidate.")
    return {option_id: {"score": value} for option_id, value in scores.items()}


def _read_points(motion, form):
    budget = motion.budget_points
    if budget is None:
        raise BallotInvalid("Budget is not set for this motion.")

    points = _read_numbers(
        motion, form, "points", _finite_number, "Points must be numbers."
    )
    if any(value < 0 for value in points.values()):
        raise BallotInvalid("Points cannot be negative.")
    total = sum(points.values())
    if abs(total - budget) > 1e-6:
        raise BallotInvalid(
            f"You must allocate exactly {budget} points.\nCurrent total: {total:g}."
        )
    return {
        option.id: {"points": points.get(option.id, 0.0)} for option in motion.options
    }


def _read_approvals(motion, form):
    selected = form.getlist("approval_options")
    if not {str(option.id) for option in motion.options}.issuperset(selected):
        raise BallotOutdated()
    none_above = form.get("approval_none") == "1"
    try:
        option_ids = validate_approval_ballot(
            [int(value) for value in selected],
            none_above,
            {option.id for option in motion.options},
        )
    except ValueError as exc:
        raise BallotInvalid(str(exc)) from None
    return {option_id: {} for option_id in option_ids}, none_above


def _save_submission(session, model, voter_id, motion_id, **values):
    """Record that the voter submitted a ballot, even one that supports nobody."""
    ballot = (
        session.query(model)
        .filter_by(voter_id=voter_id, motion_id=motion_id)
        .one_or_none()
    )
    if ballot is None:
        ballot = model(voter_id=voter_id, motion_id=motion_id)
        session.add(ballot)
    ballot.status = "active"
    for column, value in values.items():
        setattr(ballot, column, value)


def _save_choices(session, model, voter_id, motion_id, choices):
    """Make the voter's rows match their choices.

    Rows are changed in place rather than deleted and added again. On MySQL, a DELETE
    that matches nothing still locks the gap where other voters' rows belong, and two
    voters doing that at once deadlock.
    """
    saved = {
        vote.option_id: vote
        for vote in session.query(model).filter_by(
            voter_id=voter_id, motion_id=motion_id
        )
    }
    for option_id, values in choices.items():
        vote = saved.pop(option_id, None)
        if vote is None:
            vote = model(voter_id=voter_id, motion_id=motion_id, option_id=option_id)
            session.add(vote)
        vote.status = "active"
        for column, value in values.items():
            setattr(vote, column, value)
    for vote in saved.values():
        session.delete(vote)

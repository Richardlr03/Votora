from flask import Response, current_app, flash, redirect, render_template, request, send_from_directory, session, url_for

from app.extensions import db
from app.models import ApprovalBallot, Meeting, Motion, Voter
from app.services.db_integrity import commit_session
from app.services.security import generate_voter_code
from app.services.support_email import is_valid_email, send_feedback_report
from app.services.voting.ballots import (
    BallotError,
    BallotInvalid,
    BallotOutdated,
    ballot_version,
    submit_ballot,
)

PUBLIC_SITEMAP_ENDPOINTS = (
    "index",
    "login",
    "signup",
    "join_meeting",
    "voting_systems",
    "forgot_password",
    "support",
    "privacy_policy",
    "terms_and_conditions",
    "why_votora",
)

JOIN_QR_FORM_SESSION_KEY = "join_qr_form"

# RFC 9116 security.txt. Renew "Expires" before it passes (keep it under a year ahead);
# tests/routes/test_security_txt.py fails once it has expired.
SECURITY_TXT_LINES = (
    "Contact: https://github.com/Richardlr03/Votora/security/advisories/new",
    "Contact: mailto:security@votora.me",
    "Expires: 2027-12-01T00:00:00Z",
    "Policy: https://github.com/Richardlr03/Votora/blob/main/SECURITY.md",
    "Preferred-Languages: en",
    "Canonical: https://www.votora.me/.well-known/security.txt",
)


def _normalize_join_name(name):
    return " ".join((name or "").split()).casefold()


def _voter_name_matches(voter, submitted_name):
    return _normalize_join_name(voter.name) == _normalize_join_name(submitted_name)


def _typed_numbers(motion, field):
    """What the voter typed for each option, to show again when a ballot is rejected."""
    return {
        option.id: request.form.get(f"opt_{option.id}_{field}", "")
        for option in motion.options
    }


def _login_voter(voter, welcome_back=False):
    if welcome_back:
        flash("Welcome back! Redirecting to your voting dashboard.", "success")
    session["voter_id"] = voter.id
    session["voter_name"] = voter.name
    session["voter_code"] = voter.code
    return redirect(url_for("voter_dashboard", code=voter.code))


def _redirect_join_qr_error(token, error_message, student_id="", name=""):
    flash(error_message, "join_error")
    session[JOIN_QR_FORM_SESSION_KEY] = {
        "token": token,
        "student_id": student_id,
        "name": name,
    }
    return redirect(url_for("join_meeting_by_token", token=token))


def _handle_existing_voter_sign_in(
    existing_voter, token, member_id_label, form_student_id, form_name
):
    if _voter_name_matches(existing_voter, form_name):
        return _login_voter(existing_voter, welcome_back=True)
    return _redirect_join_qr_error(
        token,
        f"This {member_id_label.lower()} has already joined the meeting.",
        form_student_id,
        form_name,
    )


def register_public_routes(app):
    @app.route("/favicon.ico")
    def favicon():
        return send_from_directory(
            app.static_folder,
            "Votora_Favicon.png",
            mimetype="image/png",
        )

    @app.route("/robots.txt")
    def robots_txt():
        sitemap_url = url_for("sitemap_xml", _external=True)
        lines = [
            "User-agent: *",
            "Allow: /",
            "Disallow: /admin/",
            "Disallow: /vote/",
            "Disallow: /join/meeting/",
            "Disallow: /check-username",
            "Disallow: /reset-password/",
            "Disallow: /update_motion_status/",
            "",
            f"Sitemap: {sitemap_url}",
        ]
        return Response("\n".join(lines) + "\n", mimetype="text/plain")

    @app.route("/.well-known/security.txt")
    def security_txt():
        return Response(
            "\n".join(SECURITY_TXT_LINES) + "\n",
            mimetype="text/plain",
        )

    @app.route("/sitemap.xml")
    def sitemap_xml():
        url_entries = []
        for endpoint in PUBLIC_SITEMAP_ENDPOINTS:
            loc = url_for(endpoint, _external=True)
            url_entries.append(f"  <url><loc>{loc}</loc></url>")

        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(url_entries)
            + "\n</urlset>\n"
        )
        return Response(xml, mimetype="application/xml")

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/join", methods=["GET", "POST"])
    def join_meeting():
        if request.method == "POST":
            raw_code = request.form.get("voter_code") or ""
            code = raw_code.strip().upper()

            if not code:
                flash("Please enter a private key.", "join_error")
                return redirect(url_for("join_meeting"))

            voter = Voter.query.filter_by(code=code).first()
            if voter:
                session["voter_id"] = voter.id
                session["voter_name"] = voter.name
                session["voter_code"] = voter.code
                return redirect(url_for("voter_dashboard", code=voter.code))

            flash("Invalid private key. Please try again.", "join_error")
            return redirect(url_for("join_meeting"))

        return render_template("voter/join.html")

    @app.route("/join/meeting/<token>", methods=["GET", "POST"])
    def join_meeting_by_token(token):
        meeting = Meeting.query.filter_by(join_token=token, status="active").first_or_404()

        form_student_id = ""
        form_name = ""

        saved_form = session.pop(JOIN_QR_FORM_SESSION_KEY, None)
        if saved_form and saved_form.get("token") == token:
            form_student_id = saved_form.get("student_id", "")
            form_name = saved_form.get("name", "")

        if request.method == "POST":
            form_student_id = (request.form.get("student_id") or "").strip().upper()
            form_name = (request.form.get("name") or "").strip()
            member_id_label = meeting.member_id_label

            if not form_student_id:
                return _redirect_join_qr_error(
                    token,
                    f"{member_id_label} is required.",
                    form_student_id,
                    form_name,
                )
            if not form_name:
                return _redirect_join_qr_error(
                    token,
                    "Full name is required.",
                    form_student_id,
                    form_name,
                )

            existing_voter = Voter.query.filter_by(
                meeting_id=meeting.id, student_id=form_student_id
            ).first()
            if existing_voter:
                return _handle_existing_voter_sign_in(
                    existing_voter,
                    token,
                    member_id_label,
                    form_student_id,
                    form_name,
                )

            if not meeting.registration_open:
                return _redirect_join_qr_error(
                    token,
                    "Registration is closed for this meeting.",
                    form_student_id,
                    form_name,
                )

            voter = Voter(
                meeting_id=meeting.id,
                student_id=form_student_id,
                name=form_name,
                code=generate_voter_code(),
            )
            db.session.add(voter)
            if commit_session(db.session):
                return _login_voter(voter)

            existing_voter = Voter.query.filter_by(
                meeting_id=meeting.id, student_id=form_student_id
            ).first()
            if existing_voter:
                return _handle_existing_voter_sign_in(
                    existing_voter,
                    token,
                    member_id_label,
                    form_student_id,
                    form_name,
                )

            return _redirect_join_qr_error(
                token,
                "Could not complete check-in due to a concurrent request. Please try again.",
                form_student_id,
                form_name,
            )

        return render_template(
            "voter/join_qr.html",
            meeting=meeting,
            registration_open=meeting.registration_open,
            form_student_id=form_student_id,
            form_name=form_name,
        )

    @app.route("/voter-logout")
    def voter_logout():
        session.pop("voter_id", None)
        session.pop("voter_name", None)
        session.pop("voter_code", None)
        return redirect(url_for("join_meeting"))

    @app.route("/voting-systems")
    def voting_systems():
        return render_template("voting_systems.html")

    @app.route("/support", methods=["GET", "POST"])
    def support():
        if request.method == "POST":
            reporter_email = (request.form.get("email") or "").strip().lower()
            role = (request.form.get("role") or "").strip()
            page_url = (request.form.get("page_url") or "").strip()
            browser_device = (request.form.get("browser_device") or "").strip()
            description = (request.form.get("description") or "").strip()

            if not is_valid_email(reporter_email):
                flash("Please enter a valid email address.", "support_error")
                return redirect(url_for("support"))

            if role not in {"admin", "voter", "other"}:
                flash("Please select your role.", "support_error")
                return redirect(url_for("support"))

            if not description:
                flash("Please describe what happened.", "support_error")
                return redirect(url_for("support"))

            if len(description) > 8000:
                flash("Description must be 8000 characters or fewer.", "support_error")
                return redirect(url_for("support"))

            if len(page_url) > 500:
                flash("Page / URL must be 500 characters or fewer.", "support_error")
                return redirect(url_for("support"))

            if len(browser_device) > 200:
                flash("Browser / device must be 200 characters or fewer.", "support_error")
                return redirect(url_for("support"))

            try:
                send_feedback_report(
                    reporter_email=reporter_email,
                    role=role,
                    page_url=page_url,
                    browser_device=browser_device,
                    description=description,
                )
            except Exception as exc:
                current_app.logger.exception(exc)
                flash(
                    "We could not send your report right now. Please try again shortly.",
                    "support_error",
                )
                return redirect(url_for("support"))

            flash(
                "Thanks — your report was sent. We'll get back to you by email if needed.",
                "success",
            )
            return redirect(url_for("support"))

        return render_template("support.html")

    @app.route("/privacy-policy")
    def privacy_policy():
        return render_template("privacy_policy.html")

    @app.route("/terms-and-conditions")
    def terms_and_conditions():
        return render_template("terms_and_conditions.html")

    @app.route("/why-votora")
    def why_votora():
        return render_template("why_votora.html")

    @app.route("/vote/<code>")
    def voter_dashboard(code):
        voter = Voter.query.filter_by(code=code).first()

        if not voter:
            return render_template(
                "voter/motion_list.html",
                invalid=True,
                voter=None,
                meeting=None,
                motions=None,
                voted_motion_ids=set(),
            )

        meeting = voter.meeting
        if not meeting or meeting.status != "active":
            return render_template("voter/motion_list.html", invalid=True, voter=None, meeting=None, motions=None, voted_motion_ids=set())
        motions = meeting.motions
        voted_motion_ids = {
            *{vote.motion_id for vote in voter.yes_no_votes},
            *{vote.motion_id for vote in voter.candidate_votes},
            *{vote.motion_id for vote in voter.preference_votes},
            *{
                ballot.motion_id
                for ballot in voter.preference_ballots
                if ballot.status == "active"
            },
            *{vote.motion_id for vote in voter.score_votes},
            *{vote.motion_id for vote in voter.cumulative_votes},
            *{
                ballot.motion_id
                for ballot in voter.approval_ballots
                if ballot.status == "active"
            },
        }

        return render_template(
            "voter/motion_list.html",
            invalid=False,
            voter=voter,
            meeting=meeting,
            motions=motions,
            voted_motion_ids=voted_motion_ids,
        )

    @app.route("/vote/<code>/motion/<int:motion_id>", methods=["GET", "POST"])
    def vote_motion(code, motion_id):
        voter = Voter.query.filter_by(code=code).first()

        if not voter:
            return render_template(
                "voter/vote_motion.html",
                invalid=True,
                voter=None,
                meeting=None,
                motion=None,
                simple_vote=None,
                preference_ranks=None,
                score_values=None,
            )

        meeting = voter.meeting
        if not meeting or meeting.status != "active":
            return render_template("voter/vote_motion.html", invalid=True, voter=None, meeting=None, motion=None, simple_vote=None, preference_ranks=None, score_values=None)
        motion = Motion.query.filter_by(id=motion_id, meeting_id=meeting.id).first()
        if motion is None:
            message = "This motion is no longer available."
            if request.method == "POST":
                message += " Your vote was not saved."
            flash(message, "danger")
            return redirect(url_for("voter_dashboard", code=code))

        if request.method == "POST":
            try:
                submit_ballot(db.session, voter.id, motion.id, request.form)
            except BallotInvalid as exc:
                flash(str(exc), "danger")
                return (
                    render_template(
                        "voter/vote_motion.html",
                        invalid=False,
                        voter=voter,
                        meeting=meeting,
                        motion=motion,
                        ballot_version=ballot_version(motion),
                        simple_vote=None,
                        preference_ranks=_typed_numbers(motion, "rank"),
                        score_values=_typed_numbers(motion, "score"),
                        cumulative_values=_typed_numbers(motion, "points"),
                        approval_option_ids=request.form.getlist(
                            "approval_options", type=int
                        ),
                        approval_none_above=request.form.get("approval_none") == "1",
                    ),
                    400,
                )
            except BallotOutdated as exc:
                flash(str(exc), "warning")
                return redirect(url_for("vote_motion", code=code, motion_id=motion_id))
            except BallotError as exc:
                flash(str(exc), "danger")
                return redirect(url_for("voter_dashboard", code=code))

            flash("Your vote for this motion has been recorded.", "success")
            return redirect(url_for("voter_dashboard", code=code))

        simple_vote = None
        preference_ranks = {}
        score_values = {}
        cumulative_values = {}
        approval_option_ids = set()
        approval_none_above = False
        if motion.type == "PREFERENCE":
            votes_for_motion = [
                vote for vote in voter.preference_votes if vote.motion_id == motion.id
            ]
            for vote in votes_for_motion:
                preference_ranks[vote.option_id] = vote.preference_rank
        elif motion.type == "FPTP":
            simple_vote = next(
                (vote for vote in voter.candidate_votes if vote.motion_id == motion.id),
                None,
            )
        elif motion.type == "SCORE":
            votes_for_motion = [
                vote for vote in voter.score_votes if vote.motion_id == motion.id
            ]
            for vote in votes_for_motion:
                score_values[vote.option_id] = vote.score
        elif motion.type == "CUMULATIVE":
            votes_for_motion = [
                vote for vote in voter.cumulative_votes if vote.motion_id == motion.id
            ]
            for vote in votes_for_motion:
                cumulative_values[vote.option_id] = vote.points
        elif motion.type == "APPROVAL":
            ballot = ApprovalBallot.query.filter_by(
                voter_id=voter.id, motion_id=motion.id, status="active"
            ).first()
            approval_none_above = bool(ballot and ballot.none_above)
            approval_option_ids = {
                vote.option_id
                for vote in voter.approval_votes
                if vote.motion_id == motion.id and vote.status == "active"
            }
        else:
            simple_vote = next(
                (vote for vote in voter.yes_no_votes if vote.motion_id == motion.id),
                None,
            )

        return render_template(
            "voter/vote_motion.html",
            invalid=False,
            voter=voter,
            meeting=meeting,
            motion=motion,
            ballot_version=ballot_version(motion),
            simple_vote=simple_vote,
            preference_ranks=preference_ranks,
            score_values=score_values,
            cumulative_values=cumulative_values,
            approval_option_ids=approval_option_ids,
            approval_none_above=approval_none_above,
        )

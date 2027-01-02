<p align="center">
  <img src="static/Votora_Logo.png" alt="Votora logo" width="220">
</p>

# Votora

Votora is a Flask web app for running votes in meetings. A host creates a meeting, adds motions, and lets voters check in with a private key or a QR code. Votes are counted with the system that suits each motion: simple yes/no, first-past-the-post, ranked-choice (STV), score, cumulative, or approval voting. Clubs, societies and committees can run proper elections without counting ballots by hand.

> **Live site:** <https://www.votora.me/>

---

## Key Features

- **Meeting management:** create, edit and delete meetings, with an optional date, start/end time, description, and a custom label for the member ID field (for example "Student ID").
- **Voter check-in, two ways:**
  - The host adds voters by hand, and each voter gets an 8-character private key.
  - Self check-in through a QR code / join link (`/join/meeting/<token>`), which the host can open or close. Voters who return are signed back in by their member ID.
- **Six voting systems per motion** (`YES_NO`, `FPTP`, `PREFERENCE`, `SCORE`, `CUMULATIVE`, `APPROVAL`):
  | Type | How it is counted |
  |---|---|
  | Yes / No / Abstain | Passes when Yes reaches a set percentage of decisive (Yes + No) votes. The default is 50%. |
  | First-past-the-post | The option with the most votes wins, and ties are reported. |
  | Preferential (STV) | Single Transferable Vote with a Droop quota and fractional surplus transfers. Supports multiple winners and keeps a round-by-round log. Remaining ties are broken by lot. |
  | Score | Voters score each option up to a set maximum. The highest total wins, and ties go to whoever has more votes at the highest score. |
  | Cumulative | Voters share out a budget of points across options. The highest total wins, with the same tie-break by level. |
  | Approval | Voters approve any number of options or choose "none of the above". Options are elected by meeting an absolute or percentage threshold. |
- **Motion lifecycle:** `DRAFT` → `OPEN` → `CLOSED`. Voters can only vote on open motions. Opening a motion is final: it can be closed and reopened, but never edited again.
- **Results and audit:** a results page per meeting with tallies, and a page with each individual vote for checking.
- **One ballot per voter:** database unique constraints stop duplicate ballots. Single-choice votes use "last write wins".
- **Host accounts:** sign up, log in with a username or email, and reset a forgotten password by email (signed token, valid for 30 minutes).
- **Staff moderation:** staff can flag users or meetings. *Superstaff* approve or reject flags from a review queue. Approving a flag removes the target and invalidates its votes, and every decision goes into an audit log.
- **Support:** a public feedback/bug-report form emails the team, and dev admins can reply from inside the app.
- **Public pages:** landing page, "Why Votora", voting systems explainer, privacy policy, terms, `robots.txt` and `sitemap.xml`.

---

## Architecture / How It Works

Votora is a server-rendered Flask monolith. It uses the **app factory** pattern (`app.create_app()`), and its code is split into three layers:

- **`app/routes/`:** HTTP handlers grouped by audience (public/voter, auth, host admin, staff).
- **`app/services/`:** business logic. `services/voting/` holds one pure tally function per voting system. Routes call them to build results.
- **`app/models/`:** SQLAlchemy models. Each voting system has its own vote table (and a ballot table for preferential and approval), so each ballot shape can be enforced separately.

Hosts sign in with Flask-Login. Voters do **not** have accounts: they are tied to one meeting and identified by their private key, which is kept in the Flask session.

```mermaid
flowchart LR
    Host([Host]) -->|login / manage| Admin[Admin routes]
    Voter([Voter]) -->|private key or QR link| Public[Public / voter routes]
    Staff([Staff]) -->|flag / review| StaffR[Staff routes]

    Admin --> Tally[services/voting<br/>tally functions]
    Admin --> DB[(MySQL<br/>via SQLAlchemy)]
    Public --> DB
    StaffR --> DB
    Tally --> DB

    Auth[Auth routes] -->|password reset| Resend[[Resend email API]]
    Public -->|support form| Resend
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.12 |
| Web framework | Flask 3.1, Jinja2 templates |
| Auth | Flask-Login, Werkzeug password hashing, itsdangerous signed tokens |
| ORM / migrations | SQLAlchemy 2.0, Flask-SQLAlchemy, Flask-Migrate (Alembic) |
| Database | MySQL (via PyMySQL); SQLite is used in tests |
| Email | [Resend](https://resend.com) |
| Frontend | Bootstrap 5.3, Bootstrap Icons, vanilla JS (`static/js/main.js`) |
| QR codes | `api.qrserver.com` (external image API) |
| Production server | Gunicorn, deployed on Render (`render.yaml`) |
| Testing / CI | pytest, GitHub Actions |

---

## Getting Started

### Prerequisites

- **Python 3.12** (Render pins `3.12.8`)
- **MySQL 8.0** or newer. Use MySQL, not PostgreSQL: some migrations contain MySQL-only SQL.
- A **Resend API key**, only needed for password reset and support emails
- Git

### Installation

```bash
# 1. Clone the repository
git clone https://github.com/Richardlr03/Votora.git
cd Votora

# 2. Create and activate a virtual environment
python -m venv venv
# macOS / Linux
source venv/bin/activate
# Windows (PowerShell)
venv\Scripts\activate
# If PowerShell blocks the script: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# 3. Install dependencies
pip install -r requirements.txt
```

Create an empty MySQL database (the default name is `voting`):

```sql
CREATE DATABASE voting CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

Copy the template to `.env`, fill in the values (see below), and apply the migrations:

```bash
cp .env.example .env        # Windows (PowerShell): Copy-Item .env.example .env
flask --app app db upgrade
```

### Environment Variables

The app loads variables from `.env` through `python-dotenv` (see `app/config.py`).

| Variable | Required | Default | Description |
|---|---|---|---|
| `DATABASE_URL` | Yes (production) | `mysql+pymysql://root:password@127.0.0.1:3306/voting?charset=utf8mb4` | SQLAlchemy database URL. `mysql://` is rewritten to `mysql+pymysql://` automatically. |
| `SECRET_KEY` | Yes (production) | `dev-only-change-me` | Flask session signing key. Also signs password-reset tokens. |
| `RESEND_API_KEY` | For email | *(empty)* | Resend API key, used for password resets and support emails. |
| `SUPPORT_NOTIFY_EMAIL` | For support form | *(empty)* | Inbox that gets feedback/bug reports from `/support`. |
| `SUPPORT_FROM_EMAIL` | No | `Votora Support <support@votora.me>` | Sender address for support emails. |
| `DEV_ADMIN_USERNAMES` | No | *(empty)* | Comma-separated host usernames allowed to use `/admin/support-reply`. |
| `MYSQL_SSL_CA` | No | *(unset)* | Path to a CA certificate, which turns on SSL for MySQL connections. |
| `MYSQL_CONNECT_TIMEOUT` | No | `10` | MySQL connect timeout (seconds). |
| `SQLALCHEMY_POOL_SIZE` | No | `5` | Connection pool size (MySQL only). |
| `SQLALCHEMY_MAX_OVERFLOW` | No | `5` | Extra connections allowed beyond the pool size. |
| `SQLALCHEMY_POOL_TIMEOUT` | No | `30` | Seconds to wait for a pooled connection. |
| `SQLALCHEMY_POOL_RECYCLE` | No | `280` | Seconds before a connection is recycled. |

[`.env.example`](.env.example) lists the variables you usually need to set:

```dotenv
DATABASE_URL=
SECRET_KEY=
RESEND_API_KEY=
SUPPORT_FROM_EMAIL=
SUPPORT_NOTIFY_EMAIL=
DEV_ADMIN_USERNAMES=
```

A local setup might look like this:

```dotenv
DATABASE_URL=mysql+pymysql://root:password@127.0.0.1:3306/voting?charset=utf8mb4
SECRET_KEY=replace-with-a-long-random-string
```

> **Note:** a variable set to an empty value counts as set, so its default does not apply. Delete any line you don't need, or Votora will use the empty value. For example, an empty `DATABASE_URL=` stops the app from starting.

---

## Usage

### Run the development server

```bash
flask --app app --debug run
# or
python run.py
```

Then open <http://127.0.0.1:5000>.

### Run in production

This is the start command Render uses (from `render.yaml`):

```bash
gunicorn app:app -w 1 -k gthread --threads 4 --timeout 120 --bind 0.0.0.0:$PORT
```

`wsgi.py` also exposes `app` for other WSGI servers.

### Database migrations

```bash
flask --app app db upgrade                      # apply all migrations
flask --app app db migrate -m "describe change" # generate a migration after editing models
```

`python create_db.py` creates every table straight from the models without Alembic. It is only meant for quick local experiments.

### Create a staff account

Staff accounts cannot be created through public sign-up. Create them from the CLI:

```bash
flask --app app create-staff admin@example.com "a-strong-password" --role superstaff --username admin
```

- `--role`: `staff` (default) can flag users and meetings; `superstaff` can also approve or reject flags.
- `--username`: optional. It defaults to the part of the email before the `@`.
- Passwords must be at least 8 characters.

Staff then log in at `/login` and open `/staff`.

### Typical flow

1. **Host** signs up at `/signup` and creates a meeting at `/admin/meetings/new`.
2. The host adds motions and voters, or creates a join link/QR code and opens registration.
3. **Voters** go to `/join` and enter their private key, or scan the QR code and check in with their member ID and name.
4. The host sets each motion to `OPEN`. Voters cast ballots at `/vote/<code>`.
5. The host closes the motions and reviews `/admin/meetings/<id>/results` and `/admin/meetings/<id>/votes`.

### Main routes

| Area | Routes |
|---|---|
| Public | `/`, `/why-votora`, `/voting-systems`, `/support`, `/privacy-policy`, `/terms-and-conditions`, `/.well-known/security.txt` |
| Auth | `/signup`, `/login`, `/logout`, `/forgot-password`, `/reset-password/<token>` |
| Voter | `/join`, `/join/meeting/<token>`, `/vote/<code>`, `/vote/<code>/motion/<id>`, `/voter-logout` |
| Host | `/admin/meetings`, `/admin/meetings/<id>`, `/admin/meetings/<id>/motions/new`, `/admin/meetings/<id>/voters/new`, `/admin/meetings/<id>/results`, `/admin/meetings/<id>/votes`, `/admin/support-reply` |
| Staff | `/staff`, `/staff/users`, `/staff/meetings`, `/staff/flags/mine`, `/staff/review`; JSON: `POST /staff/flags`, `POST /staff/flags/<id>/approve`, `POST /staff/flags/<id>/reject` |

### Run the tests

The tests use a temporary SQLite database and refuse to run against any other database. Install the dev dependencies (the app's requirements plus `pytest`), then run:

```bash
pip install -r requirements-dev.txt
pytest
```

---

## Project Structure

```text
.
├── app/
│   ├── __init__.py          # App factory (create_app) and the module-level `app`
│   ├── config.py            # Config class, reads environment variables
│   ├── extensions.py        # db, login_manager, migrate instances
│   ├── models/              # SQLAlchemy models: User, Meeting, Motion, Option, Voter,
│   │                        #   one vote table per system, Flag/AuditLog (staff)
│   ├── routes/
│   │   ├── auth.py          # Sign-up, login, password reset
│   │   ├── public.py        # Landing/info pages, voter join and voting
│   │   ├── admin*.py        # Host dashboard: meetings, motions, voters, results, support reply
│   │   └── staff.py         # Staff moderation and the `create-staff` CLI command
│   └── services/
│       ├── voting/          # Tally logic: yes_no, candidate (FPTP), preference (STV),
│       │                    #   score, cumulative, approval, simple_vote (upsert)
│       ├── security.py      # Voter codes, join tokens, reset tokens, reset emails
│       ├── support_email.py # Feedback report and support reply emails (Resend)
│       └── db_integrity.py  # Commit helper that rolls back on IntegrityError
├── migrations/              # Alembic migration scripts
├── static/                  # CSS, JS, logo and favicon
├── templates/               # Jinja2 templates (admin/, voter/, staff/, login_signup/, ...)
├── tests/                   # pytest suite (models/, routes/, services/)
├── .github/workflows/
│   ├── ci.yml               # Runs the test suite on pull requests and pushes to dev/main
│   └── cla.yml              # CLA Assistant bot that collects CLA signatures on pull requests
├── .env.example             # Template for your local .env
├── CONTRIBUTING.md          # Contribution guide (branching, commits, PR checklist)
├── CLA.md                   # Contributor License Agreement
├── LICENSE.md               # Functional Source License 1.1 (ALv2 future license)
├── SECURITY.md              # How to report security vulnerabilities privately
├── create_db.py             # Create all tables without migrations (local use)
├── run.py                   # Dev entry point
├── wsgi.py                  # WSGI entry point
├── render.yaml              # Render deployment config
├── requirements.txt
├── requirements-dev.txt     # requirements.txt + test tools (pytest)
└── pytest.ini
```

---

## Contributing

Contributions are welcome! In short:

- Branch from `dev` and open pull requests into **`dev`**, never `main`. The maintainer reviews every pull request.
- Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat: …`, `fix: …`, `docs: …`).
- Sign the [Contributor License Agreement](CLA.md) on your first pull request.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full guide.

---

## Security

Found a vulnerability? **Please don't open a public issue.** Report it privately, as described in the
[Security Policy](SECURITY.md), through GitHub's
[Report a vulnerability](https://github.com/Richardlr03/Votora/security/advisories/new)
form or by emailing [security@votora.me](mailto:security@votora.me).

---

## License

Votora is released under the **[Functional Source License, Version 1.1, ALv2 Future License](LICENSE.md)** (FSL-1.1-ALv2).

- You may use, change and redistribute the code for any purpose **except a Competing Use**:
  offering it to others as a commercial product or service that competes with Votora.
- Internal use, non-commercial education and non-commercial research are explicitly allowed.
- Each version becomes available under the **Apache License 2.0** two years after it is released.

Copyright © 2026 Li Zhang Tam. "Votora" and the Votora logo are not licensed for use under the FSL.

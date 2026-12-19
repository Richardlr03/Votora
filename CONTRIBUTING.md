# Contributing to Votora

Thanks for your interest in improving Votora! Please read this guide before you open a pull request.

## Licensing and the CLA

Votora is released under the [Functional Source License 1.1 (Apache 2.0 future license)](LICENSE.md).
It is **source-available**, not open source: you can read, run and change the code for any purpose
except offering a competing product or service. Each version becomes Apache 2.0 two years after it is
released.

Before your first pull request can be merged, you must sign the
[Contributor License Agreement](CLA.md) by commenting on your pull request:

> I have read the CLA Document and I hereby sign the CLA

## Branching

- `dev` is the integration branch, and `main` holds released code. **Never open a pull request into `main`.**
- Branch from an up-to-date `dev`, named `<type>/<short-name>`,
  e.g. `feat/approval-voting`, `fix/abstain-preferential`, `docs/readme`.
- Open your pull request into `dev`. The maintainer reviews and merges every pull request one at a time.
- Keep each pull request focused on one change, so it is quick to review.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/): `<type>: <Summary>`

| Type | Use for |
|---|---|
| `feat` | A new feature |
| `fix` | A bug fix |
| `ui` | Visual or layout changes only |
| `refactor` | Code changes that don't change behaviour |
| `test` | Adding or updating tests |
| `docs` | README and other documentation |
| `chore` | Dependencies, config, tooling |

Example: `feat: Add approval voting`

## Before opening a pull request

- [ ] You have signed the [CLA](CLA.md).
- [ ] `pytest` passes locally (install dev dependencies with `pip install -r requirements-dev.txt`).
      The **CI** check runs the same tests on your pull request and must be green before it is merged.
- [ ] New logic has tests (voting systems go in `tests/services/test_<system>_tally.py`).
- [ ] If you changed a model, generate a migration with
      `flask --app app db migrate -m "describe change"`, review the generated file, and commit it.
- [ ] After rebasing on `dev`, `flask --app app db heads` shows exactly **one** head.
      If it shows more, rebase your migration onto the latest one instead of adding a merge migration.
- [ ] No secrets committed. `.env` stays local; add new variables to `.env.example` and the README table.

## Adding a new voting system

1. Add the vote model (and a ballot model if needed) in `app/models/`, with a unique constraint
   so each voter can submit only one ballot.
2. Add the tally function in `app/services/voting/<system>.py` and export it from `__init__.py`.
3. Add the type to `MOTION_TYPES` in `app/routes/admin_motions.py`, and handle it in the
   voting (`app/routes/public.py`) and results (`app/routes/admin_results.py`) routes.
4. Invalidate its votes in the staff flag-approval flow (`VOTE_MODELS` in `app/routes/staff.py`).
5. Write a migration and tests.

## Reporting bugs

Open a GitHub issue that includes the steps to reproduce the bug, what you expected, and what happened.
To report a security vulnerability, **do not** open a public issue. Follow the
[Security Policy](SECURITY.md) to report it privately.

# Security Policy

People use Votora to run elections, so we take security reports seriously. Thank you for helping
keep Votora and its users safe.

## Supported versions

Only the version running at <https://www.votora.me/> (the latest code on `main`) receives security fixes.

## Reporting a vulnerability

**Please do not report security vulnerabilities in public GitHub issues, discussions or pull requests.**

Report them privately in one of these ways:

1. **GitHub (preferred):** use
   [Report a vulnerability](https://github.com/Richardlr03/Voting-Platform/security/advisories/new)
   on the repository's Security tab.
2. **Email:** [security@votora.me](mailto:security@votora.me)

Please include:

- A description of the vulnerability and its impact (for example, "a voter can change another voter's ballot")
- Steps to reproduce it, or a proof of concept
- The affected URL, route or file, if known
- Your name or handle, if you would like to be credited

## What to expect

- **Acknowledgement** within 3 business days.
- An **initial assessment** within 10 business days, including whether we accept the report and its severity.
- **Updates** as we work on a fix, and a notice when it is released.
- **Credit** in the release notes or security advisory, if you want it.

## Scope

**In scope:**

- The Votora application in this repository
- The hosted service at `votora.me` and `www.votora.me`

Examples of issues we especially want to hear about:

- Casting, changing, viewing or deleting votes without authorisation
- Getting into another host's meetings, voters or results
- Bypassing voter private keys, join tokens or staff permissions
- Account takeover, for example through the password-reset flow
- Leaks of voter names, member IDs or email addresses

**Out of scope:**

- Denial-of-service or load testing against the hosted service
- Social engineering or phishing of Votora users or staff
- Physical attacks
- Reports from automated scanners with no demonstrated impact
- Missing security headers or best practices with no demonstrated exploit

## Safe harbour

We will not take legal action against anyone who acts in good faith and:

- Only tests against accounts and meetings they own, or have permission to use
- Does not access, change or keep other users' data beyond what is needed to show the issue
- Does not disrupt the service or degrade it for other users
- Gives us a reasonable amount of time to fix the issue before disclosing it publicly

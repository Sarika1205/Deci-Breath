# Security

This policy covers Deci-Breath (air and noise for India) and its Maunam noise layer: the web app,
the API and the data pipeline in this repository.

Report vulnerabilities privately through GitHub's **Security → Report a vulnerability** on this
repository. Please do not open public issues for security problems. We aim to reply within
7 days.

## Controls in place

- Argon2id password hashing; constant-time handling of unknown emails.
- 10-minute JWT access tokens; rotating refresh tokens with reuse detection; all sessions
  revoked on password reset and role change.
- httpOnly, Secure, SameSite=Lax cookies; double-submit CSRF token; Origin allow-list.
- Role checks on every route (citizen, contributor, official, admin).
- Pydantic validation with unknown fields rejected; uploads decoded and re-encoded, size- and
  pixel-limited, EXIF stripped.
- Rate limits (Redis) on auth, writes, reads and API keys; API keys stored as SHA-256 hashes.
- CSP, HSTS (production), X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy.
- Audit log of security-relevant actions.
- CI: ruff (incl. bandit rules), mypy, pip-audit, npm audit, CodeQL, Dependabot.
- Secrets only from environment variables; production refuses the development JWT secret.

## Known gaps

Threats, controls and open gaps (for example: no MFA for admin accounts; query coordinates in
server access logs) are listed in [docs/threat-model.md](docs/threat-model.md). Privacy
commitments are in [docs/privacy.md](docs/privacy.md).

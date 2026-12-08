# Security

Brightpath People Hub is a demo of an HR portal with an AI assistant. It ships with the controls an HR system
needs, but some of them are set up for a single laptop. This page lists what's in place, what to change before
real employee data goes in, and how to report a problem.

## Reporting a vulnerability

Please don't open a public issue. Use GitHub's private reporting instead: on the repository page, open
**Security → Report a vulnerability**. Include the steps to reproduce, what an attacker could reach, and the
commit you tested.

## Controls in place

**Identity and access**
- Passwords are stored only as PBKDF2-SHA256 hashes (600,000 iterations, unique salt per user).
- 5 failed sign-ins lock an account for 15 minutes. Every failure shows the same message, so usernames can't be
  discovered.
- Sessions are server-side and end after 30 minutes idle. Streamlit's XSRF protection is on.
- Three roles (Employee, HR Admin, Auditor) and 13 permissions. Every page and every AI tool checks the
  permission itself, so hiding a menu item is never the only protection. An employee's assistant can only call
  tools for that employee's own records.

**AI assistant** (`src/ai_gateway.py`, `src/guardrails.py`)
- Prompt-injection attempts are blocked before they reach the model and are written to the audit log.
- Personal identifiers (Aadhaar, PAN, card, bank account, IFSC, phone, personal email, passwords) are redacted
  before the model sees the question and before anything is stored, in earlier turns of the conversation too.
- Answers are checked for leaked system instructions, personal data and other employees' details, and for
  figures that aren't in the retrieved policy text or tool results.
- Per-user rate limit (default 20 questions per 10 minutes) to limit abuse and cost.
- Questions about harassment, discrimination or self-harm show the confidential helplines.
- Uploaded policy PDFs are scanned for active content, hidden instructions and personal data before indexing;
  suspicious files are quarantined.

**Audit and data**
- Sign-ins, record views, case and policy changes, exports, guardrail blocks and data purges are audited.
- Each audit entry is signed with HMAC-SHA256 and chained to the previous one. The **Security & audit** page
  verifies the whole chain, so an edited, deleted or inserted entry is detected.
- Assistant questions, traces and guardrail events are kept for 90 days, the audit log for 365 days
  (`DATA_RETENTION_DAYS`, `AUDIT_RETENTION_DAYS`).
- CSV exports require a business reason, are audited, and neutralise spreadsheet formulas (CSV injection).
- Logs and traces never contain the question text; stored questions are the redacted version.

**Supply chain**
- CI runs Ruff with the flake8-bandit security rules and `pip-audit` against the locked dependencies.
- Dependabot opens weekly pull requests for Python dependencies and GitHub Actions.
- Reviewed exceptions in `pip-audit`: four chromadb advisories that affect only Chroma's HTTP server. This app
  runs Chroma embedded, with no server. They're listed in `.github/workflows/ci.yml` and should be removed once
  chromadb releases a fix.

## Before production

| Area | Demo setting | Change to |
|---|---|---|
| Sign-in | Demo accounts with a shared password, listed on the sign-in page | Single sign-on through your identity provider (OpenID Connect: Entra ID, Okta…) with MFA; remove the demo accounts and the one-click buttons |
| Audit signing key | Random key in `data/.audit_key` on the same disk as the log | `AUDIT_SIGNING_KEY` from a secrets manager; ship audit entries to write-once storage or your SIEM |
| Database | SQLite file in `data/` | A managed database with encryption at rest, backups and network isolation |
| Transport | `http://localhost:8501` | Serve behind a reverse proxy with HTTPS, HSTS and your organisation's security headers |
| Telemetry | Stored locally | Set `OTEL_EXPORTER_OTLP_ENDPOINT` to your tracing platform and alert on error rate, p95 latency and guardrail blocks |
| Employee data | Mock HRIS JSON files | Your HRIS API, with the MCP tools keeping their per-role scoping |
| Guardrails | Pattern-based, tuned for Indian identifiers | Review the rules for your countries; consider adding a model-based classifier for injection and toxicity alongside them |
| Model provider | API key in `.env` | Key in a secrets manager; confirm the provider's data-retention terms with your legal team |

# TCS AI Intelligence – HR portal with an AI policy assistant

An HR portal for TCS AI Lab Innovation, built as a demo: the sample policies, people and activity are fictional
(see [Branding](#branding) to rename it). Employees get a self-service workspace and an
assistant that answers HR questions **only from the indexed HR policy PDFs**, citing the exact document, section
and page. HR admins get a command center, case management and an HR copilot. An auditor role gets read-only
oversight. Every AI request passes through guardrails, is traced, and lands in a tamper-evident audit log.

**Stack:** Claude or a local Ollama model via LangChain · RAG with Chroma and local MiniLM embeddings ·
MCP server (FastMCP) · Streamlit · SQLite · OpenTelemetry

![HR command center](docs/screenshots/07-hr-command-center.png)

## Roles and demo accounts

Every demo account uses the password `Demo@123`. The sign-in page also has one-click buttons.

| Role | Accounts | What they can do |
|---|---|---|
| Employee | `asha.rao`, `vikram.shah`, `meera.iyer` | Own dashboard, leave and recommendations; Ask HR (the assistant can read only *their* records); raise and track own requests; policy library |
| HR Admin | `priya.nair`, `rahul.menon` | Everything above, plus the HR command center, employee directory, case management, AI insights, HR Copilot (any employee), policy upload and re-indexing, AI observability, security & audit |
| Auditor | `farah.sharma` | Own self-service pages, plus read-only AI observability and the audit log. No employee records or cases |

A page is shown only to roles that have its permission, and every page and every AI tool checks the
permission again before reading data. The full matrix is on the **Security & audit** page.

## How it works

```
Streamlit UI (app.py) ── sign-in, sessions, role-based pages (src/auth.py, src/ui/session.py)
   └─ AI gateway (src/ai_gateway.py)
        1. rate limit (per user)
        2. input guardrails (src/guardrails.py): injection, personal data, colleagues, sensitive topics
        3. LangChain agent (src/agent.py) ── Claude or Ollama
             ├─ search_hr_policy → Chroma vector store (src/rag.py, src/ingest.py)
             │                     built from data/policies/*.pdf, chunks tagged with doc/section/page
             └─ MCP tools (src/hr_mcp_server.py, stdio), scoped to the user's role
                  ├─ get_leave_balance, log_hr_inquiry, list_hr_inquiries   (employee: own records only)
                  └─ get_employee_profile, search_employees, workforce_summary   (HR Copilot)
        4. output guardrails: prompt leaks, personal data, citations, figures not in the sources
        5. trace (src/observability.py) → SQLite, JSON logs, optional OpenTelemetry export
   └─ audit log (src/store.py): HMAC-signed hash chain
```

## Guardrails

Each request is checked before the model sees it and again before the answer is shown. The checks are
deterministic (no extra model call), so they're fast, free and testable.

| Stage | Guardrail | Action |
|---|---|---|
| Input | Question longer than 2,000 characters | Blocked |
| Input | Too many questions from one user (default 20 per 10 minutes) | Blocked |
| Input | Prompt injection: "ignore your instructions", "show your system prompt", "you are now HR admin"… | Blocked, audited |
| Input | Personal data: Aadhaar, PAN, card numbers (Luhn-checked), bank accounts, IFSC, phone numbers, personal email, passwords | Redacted before the model sees it and before it's stored |
| Input | An employee asks about a colleague | Flagged (their tools can only read their own records anyway) |
| Input | Harassment or discrimination; self-harm language | Escalated: the answer shows the ethics helpline or crisis numbers |
| Output | The answer repeats the system instructions | Blocked, audited |
| Output | Personal data, or another employee's ID or email in an employee's answer | Redacted |
| Output | A policy answer with no page citation; a figure that isn't in the retrieved policy text or tool results | Flagged with a badge under the answer |
| Upload | Policy PDFs with active content, hidden AI instructions or personal data | Quarantined (`data/quarantine/`); encrypted or image-only PDFs are rejected |

The rules live in `src/guardrails.py` and are listed in the app under **AI observability → Guardrails**.
`tests/test_guardrails.py` checks that every golden-set question passes untouched, that attacks are blocked and
that look-alike numbers (dates, amounts, policy sections) are not redacted.

## Observability

Every assistant request gets a trace ID (shown under each answer) and a trace with one span per step: input
guardrails, policy retrieval, each model call, each tool call and output guardrails. Each trace records latency,
input and output tokens, tools used, guardrail outcomes and errors. Only the redacted question is stored.

- **In the app:** HR admins and auditors see **AI observability**: requests, median and p95 latency, error rate
  and guardrail actions with sparklines and period-over-period change; latency and token trends; a searchable
  trace list with a step-by-step waterfall; guardrail events; and component health.
- **Logs:** one JSON line per request on stderr (`logs\app.log` when started by `deploy.ps1`), with trace ID,
  user, outcome, latency, tokens and guardrails. Question text is never logged. Set `LOG_LEVEL` in `.env`.
- **OpenTelemetry:** set `OTEL_EXPORTER_OTLP_ENDPOINT` in `.env` to send every trace to Jaeger, Grafana Tempo,
  Honeycomb, Datadog or any OTLP collector. Spans follow the OpenTelemetry GenAI conventions
  (`chat <model>`, `execute_tool <tool>`, `gen_ai.usage.input_tokens`…). To try it locally with Docker:

  ```bash
  docker run --rm -p 16686:16686 -p 4317:4317 jaegertracing/jaeger:latest
  ```

  Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317`, restart the app, ask a question and open
  http://localhost:16686.

## Security controls

| Control | How |
|---|---|
| Passwords | PBKDF2-SHA256, 600,000 iterations, unique salt per user |
| Brute-force protection | Account locked for 15 minutes after 5 failed sign-ins; one error message for every failure |
| Sessions | Server-side; signed out after 30 minutes idle; Streamlit XSRF protection on |
| Access control | 3 roles, 13 permissions; checked by every page and by every AI tool |
| Audit log | Sign-ins, record views, case changes, policy changes, exports, guardrail blocks. Each entry is HMAC-SHA256-signed and chained to the one before, so an edited, deleted or inserted entry is detected (**Security & audit → Audit log integrity**) |
| Data retention | Questions, traces and guardrail events deleted after 90 days; audit log after 365 days. The deletion itself is audited |
| Data exports | CSV exports need a written business reason, are audited, and neutralise spreadsheet formulas |
| Upload scanning | File type and size, active content, hidden AI instructions and personal data are checked before indexing |
| Supply chain | CI runs Ruff with the flake8-bandit security rules and `pip-audit` on the locked dependencies; Dependabot opens weekly update PRs |

See [SECURITY.md](SECURITY.md) for what to change before production and how to report a vulnerability.

## Setup

1. Copy `.env.example` to `.env`. Either keep `LLM_PROVIDER=ollama` (free, runs on your laptop) or set
   `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY=sk-ant-...`.
2. Run the app: `uv run streamlit run app.py`, then open http://localhost:8501 and sign in with a demo account.

The first start creates `data/hr_portal.db` with about a month of realistic demo activity (assistant questions,
traces, guardrail events, cases and audit history). **Security & audit → Reset demo data** restores it.

### Optional settings (`.env`)

| Setting | Default | Meaning |
|---|---|---|
| `ASSISTANT_RATE_LIMIT` | `20` | Questions per user per 10 minutes |
| `DATA_RETENTION_DAYS` | `90` | Keep assistant questions, traces and guardrail events this long |
| `AUDIT_RETENTION_DAYS` | `365` | Keep the audit log this long |
| `AUDIT_SIGNING_KEY` | random key in `data/.audit_key` | Key that signs the audit log. In production, load it from a secrets manager |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | not set (local only) | OTLP gRPC endpoint for traces, e.g. `http://localhost:4317` |
| `OTEL_SERVICE_NAME` | the app name, e.g. `tcs-ai-intelligence` | Service name in your tracing tool |
| `LOG_LEVEL` | `INFO` | JSON log level |

### Branding

The portal is named **TCS AI Intelligence** for **TCS AI Lab Innovation**. To brand a demo for another audience, set
these in `.env` (no code changes needed):

| Setting | Default | Shown in |
|---|---|---|
| `APP_NAME` | `TCS AI Intelligence` | Browser tab, logo (first word large, the rest in small caps), sign-in page, telemetry service name |
| `COMPANY_NAME` | `TCS AI Lab Innovation` | Sign-in page, Ask HR, the assistant's instructions and its refusal messages |
| `COMPANY_EMAIL_DOMAIN` | `example.com` | Work emails on this domain aren't redacted as personal data |

For example, `APP_NAME=Acme HR Assistant` and `COMPANY_NAME=Acme Corp`, then restart the app. The sample
policies, people and activity stay fictional, and the sign-in page says so.

## Screenshots

| | |
|---|---|
| ![Sign-in](docs/screenshots/01-sign-in.png) Sign-in | ![Employee dashboard](docs/screenshots/02-employee-dashboard.png) Employee dashboard |
| ![Guardrail block](docs/screenshots/04-employee-guardrail-blocked.png) A prompt injection blocked | ![Case management](docs/screenshots/09-hr-case-management.png) Case management (HR) |
| ![AI observability](docs/screenshots/13-ai-observability-performance.png) AI observability | ![Traces](docs/screenshots/14-ai-observability-traces.png) Trace waterfall |
| ![Guardrails](docs/screenshots/15-ai-observability-guardrails.png) Guardrail events and policies | ![Security & audit](docs/screenshots/17-security-and-audit.png) Security & audit |

All 18 screenshots are in [`docs/screenshots/`](docs/screenshots/).

## Useful commands

| Task | Command |
|---|---|
| Run the app | `uv run streamlit run app.py` |
| Ask one question from the terminal | `uv run python -m src.agent "How many sick days do I get?" E1002` |
| Re-index after changing PDFs | `uv run python -m src.ingest` (or **Policy management → Re-index all documents**) |
| Explore the MCP tools | `uv run mcp dev src/hr_mcp_server.py` |
| Regenerate the sample PDFs | `uv run python scripts/make_sample_policies.py` |
| Regenerate demo employees and accounts | `uv run python scripts/make_demo_data.py` |
| Run tests (no API key needed) | `uv run pytest -q` |
| Lint and security scan | `uv run ruff check .` |
| Score retrieval on the golden set (seconds) | `uv run python -m src.evals --retrieval-only` |
| Score full answers on the golden set | `uv run python -m src.evals` (report in `eval_reports/`) |
| Re-check specific questions | `uv run python -m src.evals --ids sick-entitlement,oos-pets` |

## Updating and deploying (GitHub → this machine)

Code lives at https://github.com/cskaruppu/hraiportal (branch `main`).

1. Make changes, then `git add -A`, `git commit -m "..."`, `git push`, either here or on any machine.
2. GitHub Actions runs lint and security rules, tests, the retrieval evaluation and a dependency
   vulnerability audit on every push (see the **Actions** tab). Deploy only when the run is green.
3. On the machine that hosts the app:
   `powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1`
   It pulls the latest code, installs dependencies, runs the tests, rebuilds the index, starts Ollama if
   needed and restarts the app on http://localhost:8501. If the tests fail it stops and leaves the
   running version alone. App logs go to `logs\app.log`.

`.env` (API keys, model choice), the database and the audit signing key are never pushed. Create `.env` on each
machine from `.env.example`.

## Evaluation

`data/eval/golden_set.json` holds HR questions with known answers: policy questions, personal
questions that need the HR-system tools, and out-of-scope questions the assistant must decline.
`src/evals.py` scores the assistant on them:

- **Retrieval:** is the right policy section in the top results (hit@1, hit@4, MRR)? No LLM needed;
  `pytest` fails if hit@4 drops below 95%.
- **End to end:** each answer must contain the expected facts, cite the right document and section,
  call the right tool, and decline questions the policies don't cover.

Use `--min-pass 0.9` to make the run exit with an error below 90%, so it can gate a CI pipeline.
When a real user gets a bad answer, add that question to the golden set.

## Using your own HR documents

Upload PDFs in **Policy management** (they're scanned first) or drop them into `data/policies/` and rebuild
the index. Section detection expects numbered headings on their own line (e.g. `3.2 Sick Leave`); adjust
`HEADING_RE` in `src/ingest.py` for other formats. The sample PDFs are fictional and name no company.

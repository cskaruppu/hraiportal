# Level 1 – HR Onboarding & Policy Q&A Assistant

Chat assistant that answers employee HR questions **only from indexed HR policy PDFs**, cites the
exact document, section and page, and uses MCP tools to look up leave balances and log HR inquiries.

**Stack:** Claude (`claude-opus-5-5`) via LangChain · RAG with Chroma + local MiniLM embeddings ·
MCP server (FastMCP) · Streamlit

## How it works

```
Streamlit UI (app.py)
   └─ LangChain agent (src/agent.py) ── Claude Opus 5.5
        ├─ search_hr_policy  → Chroma vector store (src/rag.py, src/ingest.py)
        │                      built from data/policies/*.pdf, chunks tagged with doc/section/page
        └─ MCP tools (src/hr_mcp_server.py, stdio)
             ├─ get_leave_balance(employee_id)   ← data/mock/employees.json
             └─ log_hr_inquiry(employee_id, ...)  → data/mock/hr_inquiries.json
```

## Setup

1. Put your Anthropic API key in `.env`: `ANTHROPIC_API_KEY=sk-ant-...`
2. Run the app: `uv run streamlit run app.py`, then open http://localhost:8501

## Useful commands

| Task | Command |
|---|---|
| Run the app | `uv run streamlit run app.py` |
| Ask one question from the terminal | `uv run python -m src.agent "How many sick days do I get?" E1002` |
| Re-index after changing PDFs | `uv run python -m src.ingest` (or the **Rebuild index** button) |
| Explore the MCP tools | `uv run mcp dev src/hr_mcp_server.py` |
| Regenerate the sample PDFs | `uv run python scripts/make_sample_policies.py` |
| Run tests (no API key needed) | `uv run pytest -q` |
| Score retrieval on the golden set (seconds) | `uv run python -m src.evals --retrieval-only` |
| Score full answers on the golden set | `uv run python -m src.evals` (report in `eval_reports/`) |
| Re-check specific questions | `uv run python -m src.evals --ids sick-entitlement,oos-pets` |

## Updating and deploying (GitHub → this machine)

Code lives at https://github.com/cskaruppu/hraiportal (branch `main`).

1. Make changes, then `git add -A`, `git commit -m "..."`, `git push`, either here or on any machine.
2. GitHub Actions runs lint, tests and the retrieval evaluation on every push (see the **Actions** tab).
   Deploy only when the run is green.
3. On the machine that hosts the app:
   `powershell -ExecutionPolicy Bypass -File scripts\deploy.ps1`
   It pulls the latest code, installs dependencies, runs the tests, rebuilds the index, starts Ollama if
   needed and restarts the app on http://localhost:8501. If the tests fail it stops and leaves the
   running version alone. App logs go to `logs\app.log`.

`.env` (API keys, model choice) is never pushed. Create it on each machine from `.env.example`.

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

Drop PDFs into `data/policies/` and rebuild the index. Section detection expects numbered headings
on their own line (e.g. `3.2 Sick Leave`); adjust `HEADING_RE` in `src/ingest.py` for other formats.
The sample PDFs describe a fictional company, Brightpath Technologies.

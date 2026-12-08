"""AI gateway: the single path from the UI to the assistant.

    rate limit -> input guardrails -> agent (retrieval, model, tools) -> output guardrails -> user

Every request, answered or not, produces a trace (src/observability.py). Guardrail findings go to the
guardrail_events table, and security-relevant ones (blocked prompt injection, prompt leaks) also go to
the tamper-evident audit log. Only redacted text is ever stored: the original question stays in the
user's browser session.
"""

import logging
import os
from collections.abc import Callable
from datetime import timedelta

from src import guardrails as gr
from src import store
from src.auth import User
from src.config import model_name
from src.hr_data import employees
from src.insights import looks_declined, topic_for
from src.observability import Trace, finish, log_event

RATE_LIMIT_REQUESTS = int(os.getenv("ASSISTANT_RATE_LIMIT", "20"))
RATE_LIMIT_WINDOW_MINUTES = 10
SECURITY_RULES = {"prompt_injection", "output.prompt_leak"}  # also written to the audit log


def ask(get_runner: Callable, user: User, history: list[dict], mode: str) -> dict:
    """Answer the last question in `history` for the signed-in `user`. `mode` is "employee" or "hr_admin"
    (the caller checks the permission). `get_runner` returns the agent runner; it is only called when
    the question passes the input guardrails. Returns the assistant message to show."""
    trace = Trace(user.employee_id, mode, model_name())
    question = history[-1]["content"]

    # 1. Input guardrails (rate limit first: it doesn't need to read the question).
    with trace.span("Input guardrails", "guardrail") as span:
        window_start = trace.started_at - timedelta(minutes=RATE_LIMIT_WINDOW_MINUTES)
        recent = store.requests_since(user.employee_id, window_start)
        if recent >= RATE_LIMIT_REQUESTS:
            clean, _ = gr.redact_pii(question, "input")
            detail = f"{recent} questions in {RATE_LIMIT_WINDOW_MINUTES} min"
            check = gr.Check(clean, [gr.Finding("input", "rate_limit", gr.BLOCK, detail)])
        else:
            check = gr.check_input(
                question, role=mode, employee_id=user.employee_id, directory=employees(), own_name=user.name
            )
        span.attrs["findings"] = check.rules

    if check.blocked:
        rule = next(f.rule for f in check.findings if f.action == gr.BLOCK)
        status = "rate_limited" if rule == "rate_limit" else "blocked"
        _record(trace, user, status, check.text, [], check.findings)
        message = gr.BLOCK_MESSAGES.get(rule) or (
            f"You've reached the limit of {RATE_LIMIT_REQUESTS} questions in {RATE_LIMIT_WINDOW_MINUTES} minutes. "
            "Please try again in a few minutes."
        )
        return _reply(trace, message, status=status, check=check, blocked_rule=rule)

    # 2. The agent sees only redacted text, for earlier turns too.
    safe_history = [
        {"role": m["role"], "content": gr.redact_pii(m["content"], "input")[0] if m["role"] == "user" else m["content"]}
        for m in history[:-1]
    ] + [{"role": "user", "content": check.text}]
    try:
        result = get_runner().ask(safe_history, user.employee_id, role=mode, trace=trace)
    except Exception as exc:  # noqa: BLE001 - shown to the user as a friendly message, logged in full
        log_event("assistant.error", logging.ERROR, trace_id=trace.trace_id, error=f"{type(exc).__name__}: {exc}")
        _record(trace, user, "error", check.text, [], check.findings, error=type(exc).__name__)
        return _reply(trace, _error_message(exc, trace), status="error", check=check)

    # 3. Output guardrails.
    with trace.span("Output guardrails", "guardrail") as span:
        out = gr.check_output(
            result["answer"],
            role=mode,
            employee_id=user.employee_id,
            sources=result["sources"],
            tool_outputs=result.get("tool_outputs", []),
            context="\n".join(m["content"] for m in safe_history),
            own_email=user.email,
        )
        span.attrs["findings"] = out.rules

    status = "blocked" if out.blocked else "ok"
    record = _record(trace, user, status, check.text, result["tools_used"], check.findings + out.findings)
    seconds = round(record["latency_ms"] / 1000, 1)
    answered = status == "ok" and bool(out.text) and not looks_declined(out.text)
    top = result["sources"][0] if result["sources"] and answered else {}
    topic = topic_for(top.get("section", ""), top.get("source", ""), check.text) if answered else topic_for(check.text)
    event_id = store.log_chat(
        user.employee_id,
        user.role,
        check.text,
        topic,
        answered,
        result["tools_used"],
        seconds,
        trace_id=trace.trace_id,
    )
    if mode == "hr_admin":
        store.audit(
            user.username,
            user.role,
            "copilot.query",
            target=",".join(dict.fromkeys(result["tools_used"])) or None,
            detail=f"{check.text[:200]} [trace {trace.trace_id[:8]}]",
        )
    reply = _reply(trace, out.text, status=status, check=check, out=out, event_id=event_id)
    reply |= {"sources": result["sources"] if status == "ok" else [], "tools_used": result["tools_used"]}
    reply["seconds"] = seconds
    return reply


def _record(
    trace: Trace, user: User, status: str, question: str, tools: list[str], findings: list, error: str | None = None
) -> dict:
    record = trace.record(status, question=question, tools=tools, guardrails=[f.rule for f in findings], error=error)
    finish(trace, record)
    store.log_guardrail_events(trace.trace_id, user.employee_id, trace.role, findings, created_at=trace.started_at)
    for f in findings:
        if f.rule in SECURITY_RULES:
            store.audit(
                user.username,
                user.role,
                "guardrail.block",
                target=f.rule,
                detail=f"{f.detail} [trace {trace.trace_id[:8]}]",
            )
    return record


def _reply(
    trace: Trace,
    content: str,
    *,
    status: str,
    check: gr.Check,
    out: gr.Check | None = None,
    blocked_rule: str | None = None,
    event_id: int | None = None,
) -> dict:
    out_rules = out.rules if out else []
    return {
        "role": "assistant",
        "content": content,
        "status": status,
        "trace_id": trace.trace_id,
        "sent_question": check.text,
        "input_redactions": check.redactions,
        "output_redactions": out.redactions if out else [],
        "notices": check.notices,
        "grounding": out.grounding if out and status == "ok" else None,
        "blocked_rule": blocked_rule or next((r for r in out_rules if r == "output.prompt_leak"), None),
        "flags": [r for r in out_rules if r.startswith("quality.")],
        "event_id": event_id,
        "sources": [],
        "tools_used": [],
        "seconds": round(trace.now_ms() / 1000, 1),
    }


def _error_message(exc: Exception, trace: Trace) -> str:
    ref = f"Reference: `{trace.trace_id[:8]}`."
    if type(exc).__name__ == "AuthenticationError":
        return f"⚠️ The AI model rejected the API key in `.env`. Check `ANTHROPIC_API_KEY` and restart. {ref}"
    return (
        f"⚠️ The assistant couldn't answer just now (`{type(exc).__name__}`). Please try again in a minute. "
        f"If it keeps happening, share this reference with IT. {ref}"
    )

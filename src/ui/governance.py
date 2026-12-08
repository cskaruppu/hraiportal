"""Trust & governance: the AI observability page (HR Admins and Auditors).

Built from the traces and guardrail_events tables (src/observability.py, src/ai_gateway.py): latency,
volume, errors and token use; every request's span waterfall; guardrail interventions; system health.
"""

import html
import json
import os
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from src import auth, guardrails, store
from src.ai_gateway import RATE_LIMIT_REQUESTS, RATE_LIMIT_WINDOW_MINUTES
from src.config import CHROMA_DIR, llm_provider, llm_status, model_name
from src.hr_data import employees
from src.observability import otel_endpoint, percentile
from src.ui import charts
from src.ui.session import require
from src.ui.theme import card, card_title, fmt_dt, page_header

STATUS_LABEL = {"ok": "✅ Answered", "blocked": "⛔ Blocked", "rate_limited": "⏳ Rate limited", "error": "⚠️ Error"}
ACTION_LABEL = {"block": "⛔ Blocked", "redact": "🔒 Redacted", "flag": "🚩 Flagged", "escalate": "🆘 Escalated"}
KIND_LABEL = {"llm": "Model call", "tool": "Tool call", "guardrail": "Guardrails & retrieval",
              "retrieval": "Guardrails & retrieval"}  # fmt: skip
HEALTH_BADGE = {
    "ok": ":green-badge[:material/check_circle: Healthy]",
    "warn": ":orange-badge[:material/warning: Check]",
    "off": ":gray-badge[:material/remove_circle: Not configured]",
}


def _daily(df: pd.DataFrame, start: datetime, end: datetime, value: pd.Series | None = None) -> pd.DataFrame:
    """Per-day totals with zero-filled gaps. Counts rows unless `value` is given."""
    days = pd.date_range(start.date(), end.date(), freq="D")
    if df.empty:
        return pd.DataFrame({"day": days, "value": 0.0})
    series = (value if value is not None else pd.Series(1, index=df.index)).groupby(df["day"]).sum()
    return pd.DataFrame({"day": days, "value": series.reindex(days, fill_value=0).to_numpy()})


def _frame(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    if not df.empty:
        df["created_at"] = pd.to_datetime(df["created_at"])
        df["day"] = df["created_at"].dt.normalize()
    return df


def _delta(cur: float, prev: float | None, fmt: str) -> str | None:
    if prev is None:
        return None
    return fmt.format(cur - prev)


def observability(user: auth.User) -> None:
    require(user, "observability.read")
    endpoint = otel_endpoint()
    page_header(
        "AI observability",
        "Every assistant request is traced: time per step, token use, tool calls, guardrail outcomes and errors.",
        eyebrow="Trust & governance",
        aside=html.escape(f"Telemetry · OpenTelemetry → {endpoint}" if endpoint else "Telemetry · stored locally"),
    )
    period = st.segmented_control(
        "Period", [7, 14, 30], default=14, format_func=lambda d: f"Last {d} days", label_visibility="collapsed"
    )
    period = period or 14
    now = datetime.now()
    start, prev_start = now - timedelta(days=period), now - timedelta(days=2 * period)
    every = _frame(store.traces(prev_start))
    events = _frame(store.guardrail_events(prev_start))
    if every.empty:
        st.info("No assistant requests yet. Ask a question on the Ask HR page and come back.", icon=":material/info:")
        return
    cur = every[every["created_at"] >= start]
    prev = every[every["created_at"] < start]
    has_prev = every["created_at"].min() <= pd.Timestamp(prev_start + timedelta(days=1))
    ev_cur = events[events["created_at"] >= start] if not events.empty else events

    _kpis(cur, prev if has_prev else None, start, now)
    perf, traces_tab, guard_tab, health = st.tabs(
        [":material/speed: Performance", ":material/timeline: Traces", ":material/shield: Guardrails",
         ":material/monitor_heart: System health"]
    )  # fmt: skip
    with perf:
        _performance(cur, start, now)
    with traces_tab:
        _traces(cur)
    with guard_tab:
        _guardrails(ev_cur, start, now)
    with health:
        _health()


def _kpis(cur: pd.DataFrame, prev: pd.DataFrame | None, start: datetime, now: datetime) -> None:
    def stats(df: pd.DataFrame) -> dict:
        ok = df[df["status"] == "ok"]["latency_ms"].tolist()
        total = len(df)
        return {
            "requests": total,
            "p50": percentile(ok, 50) / 1000,
            "p95": percentile(ok, 95) / 1000,
            "errors": (df["status"] == "error").sum() / total * 100 if total else 0.0,
            "guarded": int((df["guardrails"].fillna("") != "").sum()),
        }

    c, p = stats(cur), stats(prev) if prev is not None else None
    days = cur.groupby("day")
    ok = cur[cur["status"] == "ok"].groupby("day")["latency_ms"]

    def trend(series: pd.Series) -> list[float]:
        return series.reindex(pd.date_range(start.date(), now.date(), freq="D"), fill_value=0).tolist()

    cols = st.columns(5)
    cols[0].metric(
        "Requests",
        f"{c['requests']:,}",
        _delta(c["requests"], p and p["requests"], "{:+,.0f} vs previous"),
        border=True,
        chart_data=_daily(cur, start, now)["value"].tolist(),
        chart_type="area",
    )
    cols[1].metric(
        "Median latency",
        f"{c['p50']:.1f} s",
        _delta(c["p50"], p and p["p50"], "{:+.1f} s"),
        delta_color="inverse",
        border=True,
        chart_data=ok.apply(lambda s: percentile(s.tolist(), 50) / 1000).tolist(),
        chart_type="line",
        help="Answered requests, end to end: guardrails, retrieval, model and tool calls.",
    )
    cols[2].metric(
        "p95 latency",
        f"{c['p95']:.1f} s",
        _delta(c["p95"], p and p["p95"], "{:+.1f} s"),
        delta_color="inverse",
        border=True,
        chart_data=ok.apply(lambda s: percentile(s.tolist(), 95) / 1000).tolist(),
        chart_type="line",
        help="95% of answered requests were faster than this.",
    )
    cols[3].metric(
        "Error rate",
        f"{c['errors']:.1f}%",
        _delta(c["errors"], p and p["errors"], "{:+.1f} pts"),
        delta_color="inverse",
        border=True,
        chart_data=trend(days["status"].apply(lambda s: (s == "error").mean() * 100)),
        chart_type="bar",
        help="Requests that failed (model timeout, provider error). Users saw a retry message with a reference.",
    )
    cols[4].metric(
        "Guardrail actions",
        f"{c['guarded']:,}",
        _delta(c["guarded"], p and p["guarded"], "{:+,.0f} vs previous"),
        delta_color="off",
        border=True,
        chart_data=trend(days["guardrails"].apply(lambda s: (s.fillna("") != "").sum())),
        chart_type="bar",
        help="Requests where a guardrail blocked, redacted, escalated or flagged something.",
    )


def _performance(cur: pd.DataFrame, start: datetime, now: datetime) -> None:
    ok = cur[cur["status"] == "ok"]
    a, b = st.columns(2, gap="medium")
    with a, card("latency"):
        card_title("Latency by day", "Answered requests, in seconds: median and 95th percentile.")
        lat = (
            ok.groupby("day")["latency_ms"]
            .agg(p50=lambda s: percentile(s.tolist(), 50) / 1000, p95=lambda s: percentile(s.tolist(), 95) / 1000)
            .reset_index()
            .melt("day", var_name="series", value_name="seconds")
        )
        lat["series"] = lat["series"].map({"p50": "Median", "p95": "p95"})
        charts.show(charts.multi_line(lat, "day", "seconds", "series", ["Median", "p95"], "s"))
    with b, card("volume"):
        card_title("Requests by day", "Every question sent to the assistant, including blocked ones.")
        charts.show(charts.daily_trend(_daily(cur, start, now), "day", "value", "Requests"))

    a, b, c = st.columns(3, gap="medium")
    with a, card("steps"):
        card_title("Where the time goes", "Average milliseconds per answered request.")
        other = (ok["latency_ms"] - ok["llm_ms"] - ok["tool_ms"] - ok["retrieval_ms"]).clip(lower=0)
        steps = pd.DataFrame(
            {
                "Step": ["Model calls", "Tool calls", "Policy retrieval", "Guardrails & app"],
                "ms": [ok["llm_ms"].mean(), ok["tool_ms"].mean(), ok["retrieval_ms"].mean(), other.mean()],
            }
        ).fillna(0)
        charts.show(charts.ranked_bars(steps, "Step", "ms", "Avg ms"))
    with b, card("tools"):
        card_title("Tool calls", "How often the assistant used each tool.")
        tools = cur["tools"].fillna("").str.split(",").explode()
        tools = tools[tools != ""].value_counts().rename_axis("Tool").reset_index(name="Calls")
        if tools.empty:
            st.caption("No tool calls in this period.")
        else:
            charts.show(charts.ranked_bars(tools.head(8), "Tool", "Calls", "Calls"))
    with c, card("outcomes"):
        card_title("Outcomes", "What happened to each request.")
        out = cur["status"].map(STATUS_LABEL).value_counts().rename_axis("Outcome").reset_index(name="Requests")
        out["Outcome"] = out["Outcome"].str[2:]  # the chart has no room for the status icons
        charts.show(charts.ranked_bars(out, "Outcome", "Requests", "Requests"))

    with card("tokens"):
        card_title(
            "Token usage",
            "Input includes the system prompt and the retrieved policy excerpts. Chart: tokens per day, in thousands.",
        )
        t1, t2, t3, chart = st.columns([1, 1, 1, 3.2], vertical_alignment="center")
        model_calls = cur[cur["llm_calls"].fillna(0) > 0]
        t1.metric("Input / request", f"{model_calls['input_tokens'].mean():,.0f}" if len(model_calls) else "—")
        t2.metric("Output / request", f"{model_calls['output_tokens'].mean():,.0f}" if len(model_calls) else "—")
        total = int(cur["input_tokens"].fillna(0).sum() + cur["output_tokens"].fillna(0).sum())
        t3.metric("Total tokens", f"{total / 1e6:.2f} M" if total >= 1e6 else f"{total / 1e3:,.0f} k")
        with chart:
            tok = _daily(cur, start, now, (cur["input_tokens"].fillna(0) + cur["output_tokens"].fillna(0)) / 1000)
            charts.show(charts.daily_trend(tok, "day", "value", "Tokens (thousands)", height=170))


def _traces(cur: pd.DataFrame) -> None:
    names = {k: v["name"] for k, v in employees().items()}
    f1, f2, f3 = st.columns([1.6, 1, 1.4])
    statuses = f1.multiselect(
        "Status", list(STATUS_LABEL), format_func=STATUS_LABEL.get, placeholder="All outcomes", key="tr-status"
    )
    role = f2.selectbox("Assistant", ["All", "Employee assistant", "HR Copilot"], key="tr-role")
    needle = f3.text_input("Trace ID", placeholder="Search by trace ID", key="tr-id")
    df = cur.sort_values("created_at", ascending=False)
    if statuses:
        df = df[df["status"].isin(statuses)]
    if role != "All":
        df = df[df["role"] == ("hr_admin" if role == "HR Copilot" else "employee")]
    if needle.strip():
        df = df[df["trace_id"].str.startswith(needle.strip().lower())]
    df = df.head(300)
    table = pd.DataFrame(
        {
            "Time": df["created_at"],
            "Trace": df["trace_id"].str[:8],
            "User": df["employee_id"].map(lambda e: names.get(e, e)),
            "Assistant": df["role"].map({"employee": "Employee", "hr_admin": "HR Copilot"}),
            "Outcome": df["status"].map(STATUS_LABEL),
            "Latency (s)": df["latency_ms"] / 1000,
            "Tokens": (df["input_tokens"].fillna(0) + df["output_tokens"].fillna(0)).astype(int),
            "Tools": df["tools"].fillna("").str.replace(",", ", "),
            "Guardrails": df["guardrails"]
            .fillna("")
            .map(lambda g: ", ".join(guardrails.RULE_LABELS.get(r, r) for r in g.split(",") if r)),
        }
    )
    st.caption(f"{len(table):,} requests · newest first · select a row to see its steps")
    event = st.dataframe(
        table,
        hide_index=True,
        width="stretch",
        height=300,
        on_select="rerun",
        selection_mode="single-row",
        key="trace-table",
        column_config={
            "Time": st.column_config.DatetimeColumn(format="DD MMM, HH:mm", width=105),
            "Trace": st.column_config.TextColumn(width=72),
            "User": st.column_config.TextColumn(width=115),
            "Assistant": st.column_config.TextColumn(width=88),
            "Outcome": st.column_config.TextColumn(width=108),
            "Latency (s)": st.column_config.NumberColumn(format="%.2f", width=80),
            "Tokens": st.column_config.NumberColumn(format="localized", width=62),
            "Tools": st.column_config.TextColumn(width=150),
            "Guardrails": st.column_config.TextColumn(width=145),
        },
    )
    if df.empty:
        return
    rows = event.selection.rows
    if rows:
        trace_id = df.iloc[rows[0]]["trace_id"]
    else:  # show a recent answered request that used a tool, so the waterfall has something to show
        with_tools = df[(df["status"] == "ok") & (df["tools"].fillna("").str.contains(","))]
        trace_id = (with_tools if not with_tools.empty else df).iloc[0]["trace_id"]
    _trace_detail(store.get_trace(trace_id), names, selected=bool(rows))


def _trace_detail(t: dict | None, names: dict, selected: bool) -> None:
    if not t:
        return
    spans = json.loads(t["spans"] or "[]")
    a, b = st.columns([1, 1.7], gap="medium")
    with a, card("trace-meta"):
        card_title("Trace details", "" if selected else "Showing a recent request. Select a row to inspect another.")
        rules = [r for r in (t["guardrails"] or "").split(",") if r]
        lines = [
            f"**Trace** `{t['trace_id']}`",
            f"**When** {fmt_dt(t['created_at'])}",
            (
                f"**User** {names.get(t['employee_id'], t['employee_id'])} ({t['employee_id']}) · "
                f"{'HR Copilot' if t['role'] == 'hr_admin' else 'Employee assistant'}"
            ),
            f"**Outcome** {STATUS_LABEL.get(t['status'], t['status'])} in {t['latency_ms'] / 1000:.2f} s",
            f"**Model** `{t['model'] or '—'}` · {t['llm_calls'] or 0} call(s)",
            f"**Tokens** {t['input_tokens'] or 0:,} in · {t['output_tokens'] or 0:,} out",
            f"**Tools** {', '.join(t['tools'].split(',')) if t['tools'] else 'none'}",
            "**Guardrails** " + (", ".join(guardrails.RULE_LABELS.get(r, r) for r in rules) or "nothing triggered"),
        ]
        if t["error"]:
            lines.append(f"**Error** `{t['error']}`")
        st.markdown("  \n".join(lines))
        st.markdown("**Question** (as stored, personal data removed)")
        st.caption(t["question"] or "—")
    with b, card("trace-spans"):
        card_title("Steps", "Each bar is one step of the request, from the moment the question arrived.")
        if not spans:
            st.caption("No steps recorded.")
            return
        rows, seen = [], {}
        for s in spans:
            label = s["name"] if s["kind"] != "tool" else f"Tool · {s['name']}"
            seen[label] = seen.get(label, 0) + 1
            if seen[label] > 1:
                label = f"{label} ({seen[label]})"
            attrs = s.get("attrs", {})
            detail = []
            if "input_tokens" in attrs:
                detail.append(f"{attrs['input_tokens']:,} in / {attrs.get('output_tokens', 0):,} out tokens")
            if attrs.get("tool_calls"):
                detail.append("asked for " + ", ".join(attrs["tool_calls"]))
            if "chunks" in attrs:
                detail.append(f"{attrs['chunks']} policy excerpts")
            if attrs.get("findings"):
                detail.append(", ".join(guardrails.RULE_LABELS.get(r, r) for r in attrs["findings"]))
            if s.get("status") == "error":
                detail.append(f"failed: {attrs.get('error', '')}")
            rows.append(
                {
                    "label": label,
                    "kind": KIND_LABEL.get(s["kind"], "Guardrails & retrieval"),
                    "start": s["start_ms"],
                    "end": s["end_ms"],
                    "duration": s["end_ms"] - s["start_ms"],
                    "detail": "; ".join(detail) or "—",
                }
            )
        charts.show(charts.waterfall(pd.DataFrame(rows)))


def _guardrails(ev: pd.DataFrame, start: datetime, now: datetime) -> None:
    counts = ev["rule"].value_counts() if not ev.empty else pd.Series(dtype=int)
    action = ev["action"].value_counts() if not ev.empty else pd.Series(dtype=int)
    c = st.columns(4)
    c[0].metric("Prompt injections blocked", int(counts.get("prompt_injection", 0)), border=True)
    c[1].metric(
        "Personal data redacted",
        int(action.get("redact", 0)),
        border=True,
        help="Identifiers removed from questions before the model saw them, or from answers.",
    )
    c[2].metric("Escalated to support", int(action.get("escalate", 0)), border=True)
    c[3].metric("Flagged for review", int(ev["rule"].str.startswith("quality.").sum()) if not ev.empty else 0,
                border=True, help="Uncited answers, or figures not found in the sources.")  # fmt: skip

    a, b = st.columns(2, gap="medium")
    with a, card("g-rules"):
        card_title("Interventions by guardrail", "Events in this period.")
        if ev.empty:
            st.caption("No guardrail events in this period.")
        else:
            by_rule = ev["rule"].map(lambda r: guardrails.RULE_LABELS.get(r, r)).value_counts()
            charts.show(charts.ranked_bars(by_rule.rename_axis("Guardrail").reset_index(name="Events"), "Guardrail",
                                           "Events", "Events"))  # fmt: skip
    with b, card("g-daily"):
        card_title("Interventions per day", "All guardrail events: blocks, redactions, escalations and flags.")
        charts.show(charts.daily_trend(_daily(ev, start, now), "day", "value", "Events"))

    with card("g-events"):
        names = {k: v["name"] for k, v in employees().items()}
        card_title("Recent guardrail events", "Details never include the personal data that was found.")
        if not ev.empty:
            recent = ev.sort_values("created_at", ascending=False).head(200)
            st.dataframe(
                pd.DataFrame(
                    {
                        "Time": recent["created_at"],
                        "User": recent["employee_id"].map(lambda e: names.get(e, e)),
                        "Stage": recent["stage"].str.title(),
                        "Guardrail": recent["rule"].map(lambda r: guardrails.RULE_LABELS.get(r, r)),
                        "Action": recent["action"].map(ACTION_LABEL),
                        "Detail": recent["detail"],
                        "Trace": recent["trace_id"].fillna("").str[:8],
                    }
                ),
                hide_index=True,
                width="stretch",
                height=280,
                column_config={
                    "Time": st.column_config.DatetimeColumn(format="DD MMM, HH:mm", width=110),
                    "User": st.column_config.TextColumn(width=130),
                    "Stage": st.column_config.TextColumn(width=70),
                    "Guardrail": st.column_config.TextColumn(width=210),
                    "Action": st.column_config.TextColumn(width=110),
                    "Detail": st.column_config.TextColumn(width=330),
                    "Trace": st.column_config.TextColumn(width=80),
                },
            )

    with card("g-policies"):
        card_title("Active guardrail policies", "Applied to every request, in this order.")
        st.markdown(
            "| Guardrail | Stage | Action | What it does |\n|---|---|---|---|\n"
            + "\n".join(
                f"| `{rule}` | {stage} | {ACTION_LABEL[action].replace(' ', '\u00a0')} | {what} |"
                for rule, stage, action, what in guardrails.RULES
            )
        )


def _health() -> None:
    from src.agent import HR_TOOLS, MCP_SERVER
    from src.ingest import index_size

    ready, label = llm_status()
    chunks = index_size()
    db_mb = sum(p.stat().st_size for p in store.config.DB_PATH.parent.glob(store.config.DB_PATH.name + "*")) / 1e6
    counts = store.table_counts()
    integrity = store.verify_audit_chain()
    endpoint = otel_endpoint()
    rows = [
        ("ok" if ready else "warn", "AI model", label if ready else "Not ready: " + label),
        ("ok" if chunks else "warn", "Policy index", f"{chunks:,} chunks in Chroma ({CHROMA_DIR.name}/)"),
        ("ok" if MCP_SERVER.exists() else "warn", "HR tool server (MCP)",
         f"{len(HR_TOOLS)} HR tools · starts with the first question"),
        ("ok", "Database", (f"SQLite, WAL mode · {db_mb:.1f} MB · {counts['traces']:,} traces, "
         f"{counts['audit_log']:,} audit entries")),
        ("ok" if integrity["ok"] else "warn", "Audit log integrity",
         f"{integrity['checked']:,} entries verified" if integrity["ok"] else f"Broken at entry #{integrity['broken_at']}"),
        ("ok" if endpoint else "off", "OpenTelemetry export", endpoint or "Set OTEL_EXPORTER_OTLP_ENDPOINT to export traces"),
        ("ok", "Structured logs", f"JSON on stderr · level {os.getenv('LOG_LEVEL', 'INFO').upper()} · no personal data"),
    ]  # fmt: skip
    a, b = st.columns([1.4, 1], gap="medium")
    with a, card("health"):
        card_title("Components", "Checked when this page loads.")
        st.markdown(
            "| Status | Component | Detail |\n|---|---|---|\n"
            + "\n".join(f"| {HEALTH_BADGE[s]} | **{n}** | {d} |" for s, n, d in rows)
        )
    with b, card("settings"):
        card_title("Configuration", "From .env. Secrets are never shown.")
        key_set = bool(os.getenv("ANTHROPIC_API_KEY", "").strip())
        settings = [
            ("LLM provider", llm_provider()),
            ("Model", model_name()),
            ("Anthropic API key", "set" if key_set else "not set"),
            ("Rate limit", f"{RATE_LIMIT_REQUESTS} questions / {RATE_LIMIT_WINDOW_MINUTES} min per user"),
            ("Max question length", f"{guardrails.MAX_INPUT_CHARS:,} characters"),
            ("Retention", f"{store.RETENTION_DAYS} days (audit log {store.AUDIT_RETENTION_DAYS})"),
            ("Telemetry service name", os.getenv("OTEL_SERVICE_NAME", "brightpath-people-hub")),
        ]
        st.markdown("| Setting | Value |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in settings))

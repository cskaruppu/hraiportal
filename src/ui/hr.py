"""HR administration pages (HR Admin role only). Each page checks its permission before reading data."""

import os
import re
from datetime import date, datetime, timedelta
from statistics import median

import pandas as pd
import streamlit as st

from src import auth, guardrails, store
from src.config import POLICY_DIR
from src.hr_data import ENTITLEMENTS, employees, probation_end, tenure_label
from src.ui import charts, nav
from src.ui.exports import export_csv
from src.ui.session import require
from src.ui.theme import (
    PRIORITY_BADGE,
    SLA_BADGE,
    STATUS_BADGE,
    card,
    card_title,
    flash,
    fmt_dt,
    meter,
    page_header,
)

MAX_UPLOAD_MB = 20
QUARANTINE_DIR = POLICY_DIR.parent / "quarantine"  # flagged uploads: kept for review, never indexed
CASE_COLUMNS = [
    "Case",
    "Subject",
    "Employee",
    "Priority",
    "Status",
    "SLA",
    "Assignee",
    "Due",
]


def _employee_frame() -> pd.DataFrame:
    rows = []
    for emp_id, r in employees().items():
        rows.append(
            {
                "ID": emp_id,
                "Name": r["name"],
                "Title": r["title"],
                "Department": r["department"],
                "Location": r["location"],
                "Joined": date.fromisoformat(r["joined"]),
                "Probation": r["on_probation"],
                "Annual left": r["leave_balance"]["annual"],
                "Sick left": r["leave_balance"]["sick"],
                "Casual left": r["leave_balance"]["casual"],
                "Annual taken": r.get("leave_taken_ytd", {}).get("annual", 0),
                "Email": r["email"],
            }
        )
    return pd.DataFrame(rows)


def _ticket_frame(tickets: list[dict]) -> pd.DataFrame:
    emps = employees()
    rows = [
        {
            "Case": t["ticket_id"],
            "Subject": t["subject"],
            "Employee": emps.get(t["employee_id"], {}).get("name", "?"),
            "Priority": t["priority"],
            "Status": t["status"],
            "SLA": store.sla_state(t),
            "Assignee": t["assignee"] or "Unassigned",
            "Due": datetime.fromisoformat(t["due_at"]),
        }
        for t in tickets
    ]
    return pd.DataFrame(rows, columns=CASE_COLUMNS)


def _pct(n: float, d: float) -> str:
    return f"{n / d:.0%}" if d else "—"


def _sla_style(v: str) -> str:
    return {
        "Overdue": "background-color:#fde8e8",
        "Breached": "background-color:#fff1e6",
        "Due soon": "background-color:#fff7e0",
    }.get(v, "")


# ---------- HR command center ----------


def overview(user: auth.User) -> None:
    require(user, "hr.dashboard")
    now = datetime.now()
    emps = _employee_frame()
    tickets = store.list_tickets()
    open_t = [t for t in tickets if t["status"] != "Resolved"]
    overdue = [t for t in open_t if store.sla_state(t) == "Overdue"]
    resolved_30 = [
        t for t in tickets if t["resolved_at"] and datetime.fromisoformat(t["resolved_at"]) > now - timedelta(days=30)
    ]
    events = pd.DataFrame(store.chat_events(since=now - timedelta(days=30)))
    joined_90 = int((emps["Joined"] > (now - timedelta(days=90)).date()).sum())
    probation = emps[emps["Probation"]]
    ending_soon = [(r, probation_end(employees()[r.ID])) for r in probation.itertuples()]
    ending_soon = sorted([x for x in ending_soon if x[1] <= (now + timedelta(days=30)).date()], key=lambda x: x[1])

    page_header(
        "HR command center",
        "Workforce, HR service levels and the AI assistant at a glance.",
        eyebrow="HR administration",
        aside=f"Live data · {now:%d %b %Y, %H:%M}",
    )

    daily = pd.DataFrame(columns=["day", "questions", "answered"])
    if not events.empty:
        events["day"] = pd.to_datetime(events["created_at"]).dt.normalize()
        daily = events.groupby("day").agg(questions=("id", "size"), answered=("answered", "sum")).reset_index()
    rated = events.dropna(subset=["rating"]) if not events.empty else events
    c = st.columns(6)
    met = sum(store.sla_state(t) == "Met" for t in resolved_30)
    c[0].metric("Headcount", len(emps), f"+{joined_90} new", border=True)
    c[1].metric(
        "On probation",
        len(probation),
        f"{len(ending_soon)} ending",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    c[2].metric(
        "Open cases", len(open_t), f"{len(overdue)} overdue" if overdue else None, delta_color="inverse", border=True
    )
    c[3].metric(
        "SLA met",
        _pct(met, len(resolved_30)),
        f"{len(resolved_30)} resolved",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    c[4].metric(
        "AI answer rate",
        _pct(events["answered"].sum(), len(events)) if len(events) else "—",
        f"{len(events)} asked",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    c[5].metric(
        "Satisfaction",
        _pct(rated["rating"].sum(), len(rated)) if len(rated) else "—",
        f"{len(rated)} ratings",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    st.caption(
        f"New joiners: last 90 days. Probation: ending within 30 days. SLA, AI and satisfaction: last 30 days. "
        f"SLA: HR replies within {store.SLA_WORKING_DAYS} working days. AI answer rate: questions answered from "
        "the policies. Satisfaction: thumbs-up share of rated answers."
    )

    a, b = st.columns([1.5, 1], gap="medium")
    with a, card("ov-trend"):
        card_title("Assistant questions per day", f"Last 30 days · {len(events)} questions in total")
        if not daily.empty:
            charts.show(charts.daily_trend(daily, "day", "questions", "Questions"))
    with b, card("ov-cases"):
        card_title("Open cases by category", f"{len(open_t)} open · {len(overdue)} overdue")
        if open_t:
            df = (
                pd.Series([t["category"] for t in open_t])
                .value_counts()
                .rename_axis("Category")
                .reset_index(name="Cases")
            )
            charts.show(charts.ranked_bars(df, "Category", "Cases", "Open cases"))
        else:
            st.caption("No open cases. 🎉")

    a, b = st.columns(2, gap="medium")
    with a, card("ov-dept"):
        card_title("Headcount by department", f"{len(emps)} employees across {emps['Department'].nunique()} teams")
        df = emps["Department"].value_counts().rename_axis("Department").reset_index(name="People")
        charts.show(charts.ranked_bars(df, "Department", "People", "Employees"))
    with b, card("ov-leave"):
        card_title(
            "Annual leave balance by department",
            "Days not yet taken. Above 10 per person lapses on 31 Dec (Handbook 3.1).",
        )
        df = emps.groupby("Department").agg(Days=("Annual left", "sum"), People=("ID", "size")).reset_index()
        df["Per person"] = (df["Days"] / df["People"]).round(1)
        charts.show(
            charts.ranked_bars(
                df, "Department", "Days", "Days of annual leave", fmt=",.1f", extra_tooltip=["Per person:Q"]
            )
        )

    a, b = st.columns([1.5, 1], gap="medium")
    with a, card("ov-attn"):
        card_title("Needs attention", "Open cases past or near their SLA, oldest first.")
        urgent = sorted([t for t in open_t if store.sla_state(t) in ("Overdue", "Due soon")], key=lambda t: t["due_at"])
        if not urgent:
            st.caption("Every open case is on track.")
        names = employees()
        for t in urgent[:5]:
            l, r = st.columns([3, 1.3])
            l.markdown(
                f"**{t['subject']}** · {names.get(t['employee_id'], {}).get('name', '?')}  \n"
                f"{SLA_BADGE[store.sla_state(t)]} {PRIORITY_BADGE[t['priority']]} "
                f"<span class='fine'>{t['ticket_id']} · due {fmt_dt(t['due_at'])}</span>",
                unsafe_allow_html=True,
            )
            r.caption(t["assignee"] or "Unassigned")
        if st.button("Open case management", icon=":material/support_agent:"):
            st.switch_page(nav.PAGES["cases"])
    with b, card("ov-prob"):
        card_title("Probation ending in the next 30 days")
        if not ending_soon:
            st.caption("Nobody's probation ends in the next 30 days.")
        for r, end in ending_soon:
            st.markdown(
                f"**{r.Name}** · {r.Title}, {r.Department}  \n<span class='fine'>Ends {end:%d %b %Y} · "
                f"confirm with the manager</span>",
                unsafe_allow_html=True,
            )
        gaps = events[events["answered"] == 0] if not events.empty else events
        st.divider()
        card_title("Top knowledge gaps", "Questions the policies couldn't answer (30 days).")
        if len(gaps):
            for q, n in gaps["question"].value_counts().head(3).items():
                st.markdown(f"- {q} <span class='fine'>· asked {n}×</span>", unsafe_allow_html=True)
        if st.button("See AI insights", icon=":material/insights:"):
            st.switch_page(nav.PAGES["insights"])


# ---------- Employee directory ----------


def directory(user: auth.User) -> None:
    require(user, "employees.read_all")
    page_header(
        "Employee directory",
        "Every employee's record, leave and HR cases. Views are audited.",
        eyebrow="HR administration",
    )
    df = _employee_frame()
    f1, f2, f3, f4 = st.columns([2, 1.4, 1.4, 1])
    q = f1.text_input("Search", placeholder="Name, title or ID", label_visibility="collapsed")
    depts = f2.multiselect(
        "Department", sorted(df["Department"].unique()), placeholder="All departments", label_visibility="collapsed"
    )
    locs = f3.multiselect(
        "Location", sorted(df["Location"].unique()), placeholder="All locations", label_visibility="collapsed"
    )
    prob = f4.toggle("On probation")
    if q.strip():
        needle = q.strip().lower()
        df = df[df.apply(lambda r: needle in f"{r.ID} {r.Name} {r.Title}".lower(), axis=1)]
    if depts:
        df = df[df["Department"].isin(depts)]
    if locs:
        df = df[df["Location"].isin(locs)]
    if prob:
        df = df[df["Probation"]]

    st.caption(f"{len(df)} of {len(employees())} employees · select a row to open the full record")
    event = st.dataframe(
        df.drop(columns=["Email", "Annual taken"]),
        hide_index=True,
        width="stretch",
        height=380,
        on_select="rerun",
        selection_mode="single-row",
        key="dir-table",
        column_config={
            "ID": st.column_config.TextColumn(width=60),
            "Joined": st.column_config.DateColumn(format="DD MMM YYYY", width=100),
            "Probation": st.column_config.CheckboxColumn(width=80),
            "Annual left": st.column_config.ProgressColumn(format="%.1f d", min_value=0, max_value=28, width=110),
            "Sick left": st.column_config.ProgressColumn(format="%d d", min_value=0, max_value=12, width=100),
            "Casual left": st.column_config.ProgressColumn(format="%d d", min_value=0, max_value=6, width=100),
        },
    )
    a, _ = st.columns([1, 4])
    with a:
        export_csv(user, df, label="Export CSV", filename="employees.csv", action="employees.export", key="dir-export")

    if not event.selection.rows:
        return
    emp_id = df.iloc[event.selection.rows[0]]["ID"]
    rec = employees()[emp_id]
    if st.session_state.get("dir-audited") != emp_id:  # one audit entry per record opened
        store.audit(user.username, user.role, "employee.view", target=emp_id)
        st.session_state["dir-audited"] = emp_id
    manager = employees().get(rec["manager_id"] or "", {}).get("name", "—")
    tickets = store.list_tickets(emp_id)

    st.write("")
    with card("emp-detail"):
        head, side = st.columns([3, 1])
        head.markdown(f"### {rec['name']}")
        head.caption(f"{emp_id} · {rec['title']} · {rec['department']} · {rec['location']}")
        if rec["on_probation"]:
            side.markdown(f":orange-badge[:material/hourglass_top: Probation until {probation_end(rec):%d %b}]")
        a, b, c = st.columns([1.2, 1.2, 1.6], gap="large")
        with a:
            st.markdown(
                f"**Manager** · {manager}  \n**Joined** · {date.fromisoformat(rec['joined']):%d %b %Y} "
                f"({tenure_label(rec)})  \n**Type** · {rec['employment_type']}  \n**Email** · {rec['email']}"
            )
        with b:
            bal, taken = rec["leave_balance"], rec.get("leave_taken_ytd", {})
            meter(
                "Annual",
                bal["annual"],
                bal["annual"] + taken.get("annual", 0) or 1,
                note=f"{taken.get('annual', 0):g} taken",
            )
            meter("Sick", bal["sick"], ENTITLEMENTS["sick"], note=f"{taken.get('sick', 0)} taken")
            meter("Casual", bal["casual"], ENTITLEMENTS["casual"], note=f"{taken.get('casual', 0)} taken")
        with c:
            st.markdown(f"**HR cases** ({len(tickets)})")
            for t in tickets[:4]:
                st.markdown(
                    f"{STATUS_BADGE[t['status']]} {t['subject']}  \n<span class='fine'>{t['ticket_id']} · "
                    f"{fmt_dt(t['created_at'], False)}</span>",
                    unsafe_allow_html=True,
                )
            if not tickets:
                st.caption("No cases.")


# ---------- Case management ----------


def cases(user: auth.User) -> None:
    require(user, "cases.manage")
    page_header(
        "Case management",
        "Every HR request from the portal and the assistant, with SLA tracking.",
        eyebrow="HR administration",
        aside=f"SLA: reply within {store.SLA_WORKING_DAYS} working days",
    )
    tickets = store.list_tickets()
    now = datetime.now()
    open_t = [t for t in tickets if t["status"] != "Resolved"]
    res_30 = [
        t for t in tickets if t["resolved_at"] and datetime.fromisoformat(t["resolved_at"]) > now - timedelta(days=30)
    ]
    hours = [
        (datetime.fromisoformat(t["resolved_at"]) - datetime.fromisoformat(t["created_at"])).total_seconds() / 3600
        for t in res_30
    ]
    c = st.columns(5)
    c[0].metric("Open", sum(t["status"] == "Open" for t in tickets), border=True)
    c[1].metric("In progress", sum(t["status"] == "In Progress" for t in tickets), border=True)
    c[2].metric("Overdue", sum(store.sla_state(t) == "Overdue" for t in open_t), border=True)
    c[3].metric("Resolved", len(res_30), "last 30 days", delta_color="off", delta_arrow="off", border=True)
    c[4].metric(
        "Time to resolve",
        f"{median(hours):.0f} h" if hours else "—",
        "median · 30 d",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )

    df = _ticket_frame(tickets)
    f1, f2, f3, f4 = st.columns([2, 1.5, 1.3, 1.3])
    q = f1.text_input("Search cases", placeholder="Subject, employee or case ID", label_visibility="collapsed")
    status = f2.multiselect(
        "Status",
        store.STATUSES,
        default=["Open", "In Progress"],
        placeholder="Any status",
        label_visibility="collapsed",
    )
    cat = f3.multiselect("Category", store.CATEGORIES, placeholder="Any category", label_visibility="collapsed")
    sla = f4.multiselect("SLA", list(SLA_BADGE), placeholder="Any SLA state", label_visibility="collapsed")
    if q.strip():
        needle = q.strip().lower()
        df = df[df.apply(lambda r: needle in f"{r.Case} {r.Subject} {r.Employee}".lower(), axis=1)]
    for col, chosen in (("Status", status), ("Category", cat), ("SLA", sla)):
        if chosen:
            df = df[df[col].isin(chosen)]
    df = df.sort_values("Due") if status and "Resolved" not in status else df

    st.caption(f"{len(df)} cases · select one to update it")
    event = st.dataframe(
        df.style.map(_sla_style, subset=["SLA"]),
        hide_index=True,
        width="stretch",
        height=min(36 * (len(df) + 1) + 3, 400),
        on_select="rerun",
        selection_mode="single-row",
        key="case-table",
        column_config={
            "Case": st.column_config.TextColumn(width=135),
            "Subject": st.column_config.TextColumn(width=175),
            "Employee": st.column_config.TextColumn(width=115),
            "Priority": st.column_config.TextColumn(width=70),
            "Status": st.column_config.TextColumn(width=90),
            "SLA": st.column_config.TextColumn(width=80),
            "Assignee": st.column_config.TextColumn(width=110),
            "Due": st.column_config.DatetimeColumn(format="DD MMM HH:mm", width=95),
        },
    )
    if not event.selection.rows:
        return
    t = store.get_ticket(df.iloc[event.selection.rows[0]]["Case"])
    emp = employees().get(t["employee_id"], {})
    hr_team = [r["name"] for r in employees().values() if r["department"] == "People"]
    with card("case-detail"):
        l, r = st.columns([1.4, 1], gap="large")
        with l:
            st.markdown(f"### {t['subject']}")
            st.markdown(f"{STATUS_BADGE[t['status']]} {SLA_BADGE[store.sla_state(t)]} {PRIORITY_BADGE[t['priority']]}")
            st.caption(
                f"{t['ticket_id']} · {t['category']} · via {t['channel']} · {emp.get('name', '?')} "
                f"({t['employee_id']}, {emp.get('department', '?')})"
            )
            st.markdown(f"> {t['question']}")
            st.caption(
                f"Raised {fmt_dt(t['created_at'])} · due {fmt_dt(t['due_at'])} · last update {fmt_dt(t['updated_at'])}"
            )
            if t["resolution"]:
                st.success(f"**Resolution:** {t['resolution']}", icon=":material/task_alt:")
        with r, st.form(f"case-{t['ticket_id']}", border=False):
            new_status = st.selectbox("Status", store.STATUSES, index=store.STATUSES.index(t["status"]))
            options = ["Unassigned", *hr_team]
            new_assignee = st.selectbox(
                "Assignee", options, index=options.index(t["assignee"]) if t["assignee"] in options else 0
            )
            new_priority = st.selectbox("Priority", store.PRIORITIES, index=store.PRIORITIES.index(t["priority"]))
            note = st.text_area(
                "Resolution note (visible to the employee)", value=t["resolution"] or "", max_chars=2000
            )
            if st.form_submit_button("Save changes", type="primary", width="stretch"):
                if new_status == "Resolved" and not note.strip():
                    st.error("Add a resolution note before resolving the case.")
                else:
                    store.update_ticket(
                        t["ticket_id"],
                        actor=user.username,
                        role=user.role,
                        status=new_status,
                        assignee=None if new_assignee == "Unassigned" else new_assignee,
                        priority=new_priority,
                        resolution=note.strip() or None,
                    )
                    flash(f"{t['ticket_id']} updated.")
                    st.rerun()


# ---------- AI insights ----------


def insights(user: auth.User) -> None:
    require(user, "analytics.ai")
    from src.evals import eval_retrieval, load_cases

    page_header(
        "AI insights",
        "How employees use the assistant, what it can't answer, and answer quality.",
        eyebrow="HR administration",
        aside="Last 30 days",
    )
    now = datetime.now()
    ev = pd.DataFrame(store.chat_events(since=now - timedelta(days=30)))
    if ev.empty:
        st.info("No assistant questions in the last 30 days yet.")
        return
    ev["day"] = pd.to_datetime(ev["created_at"]).dt.normalize()
    rated = ev.dropna(subset=["rating"])
    via_assistant = sum(
        1
        for t in store.list_tickets()
        if t["channel"] == "Assistant" and datetime.fromisoformat(t["created_at"]) > now - timedelta(days=30)
    )
    c = st.columns(5)
    c[0].metric(
        "Questions",
        f"{len(ev):,}",
        f"from {ev['employee_id'].nunique()} people",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    c[1].metric(
        "Answered",
        _pct(ev["answered"].sum(), len(ev)),
        "from the policies",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )
    c[2].metric(
        "Self-service",
        _pct(len(ev) - via_assistant, len(ev)),
        f"{via_assistant} became cases",
        delta_color="off",
        delta_arrow="off",
        border=True,
        help="Questions resolved without opening an HR case.",
    )
    c[3].metric(
        "Response time", f"{ev['seconds'].median():.1f} s", "median", delta_color="off", delta_arrow="off", border=True
    )
    c[4].metric(
        "Satisfaction",
        _pct(rated["rating"].sum(), len(rated)) if len(rated) else "—",
        f"{len(rated)} ratings",
        delta_color="off",
        delta_arrow="off",
        border=True,
    )

    a, b = st.columns([1.6, 1], gap="medium")
    with a, card("ai-daily"):
        card_title("Questions per day, by outcome", "Orange: the policies didn't cover the question.")
        order = ["Answered from policy", "Not covered by policy"]
        daily = (
            ev.assign(outcome=ev["answered"].map({1: order[0], 0: order[1]}), n=1)
            .groupby(["day", "outcome"], as_index=False)["n"]
            .sum()
        )
        charts.show(charts.stacked_daily(daily, "day", "n", "outcome", order))
    with b, card("ai-topics"):
        card_title("What people ask about", "Questions by topic")
        df = ev["topic"].value_counts().rename_axis("Topic").reset_index(name="Questions")
        charts.show(charts.ranked_bars(df, "Topic", "Questions", "Questions"))

    a, b = st.columns([1.6, 1], gap="medium")
    with a, card("ai-gaps"):
        card_title(
            "Knowledge gaps",
            "Questions the policies couldn't answer: candidates for a new or updated "
            "policy. Shown without employee names.",
        )
        gaps = ev[ev["answered"] == 0]
        if gaps.empty:
            st.caption("No gaps in the last 30 days.")
        else:
            table = (
                gaps.groupby("question")
                .agg(Asked=("id", "size"), Topic=("topic", "first"), Last=("created_at", "max"))
                .reset_index()
                .rename(columns={"question": "Question"})
                .sort_values("Asked", ascending=False)
            )
            table["Last"] = pd.to_datetime(table["Last"])
            st.dataframe(
                table,
                hide_index=True,
                width="stretch",
                column_config={
                    "Question": st.column_config.TextColumn(width=330),
                    "Asked": st.column_config.ProgressColumn(
                        format="%d×", min_value=0, max_value=int(table["Asked"].max()), width=130
                    ),
                    "Topic": st.column_config.TextColumn(width=115),
                    "Last": st.column_config.DatetimeColumn("Last asked", format="DD MMM", width=90),
                },
            )
    with b, card("ai-quality"):
        card_title("Retrieval quality", "Golden set of HR questions with known answers (no AI model needed).")
        if st.button("Run retrieval check", icon=":material/fact_check:"):
            with st.spinner("Scoring retrieval on the golden set..."):
                st.session_state["retrieval"] = eval_retrieval(load_cases())
        if r := st.session_state.get("retrieval"):
            k = r["k"]
            m1, m2, m3 = st.columns(3)
            m1.metric("Hit@1", f"{r['hit_at_1']:.0%}")
            m2.metric(f"Hit@{k}", f"{r[f'hit_at_{k}']:.0%}")
            m3.metric("MRR", f"{r['mrr']:.2f}")
            st.caption(
                f"{r['cases']} questions. "
                + ("No misses." if not r["misses"] else "Misses: " + ", ".join(m["id"] for m in r["misses"]))
            )
        low = rated[rated["rating"] == 0]
        st.divider()
        card_title("Thumbs-down answers", f"{len(low)} in the last 30 days")
        for q, n in low["question"].value_counts().head(4).items():
            st.markdown(f"- {q} <span class='fine'>· {n}×</span>", unsafe_allow_html=True)


# ---------- Policy management ----------


def _safe_pdf_name(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", name.rsplit(".", 1)[0]).strip("_")[:80] or "policy"
    return f"{stem}.pdf"


def policy_admin(user: auth.User) -> None:
    require(user, "policies.manage")
    from pypdf import PdfReader

    from src.ingest import build_index, index_size
    from src.ui.employee import policy_sections

    page_header(
        "Policy management",
        "The documents the assistant answers from. Changes apply after re-indexing.",
        eyebrow="HR administration",
    )
    pdfs = sorted(POLICY_DIR.glob("*.pdf"))
    pages = {p.name: len(PdfReader(str(p)).pages) for p in pdfs}
    last = next(
        (e for e in store.audit_events(1000) if e["action"] in ("policy.reindex", "policy.upload", "policy.remove")),
        None,
    )
    c = st.columns(4)
    c[0].metric("Documents", len(pdfs), border=True)
    c[1].metric("Pages", sum(pages.values()), border=True)
    c[2].metric("Indexed chunks", index_size(), border=True)
    c[3].metric("Last change", fmt_dt(last["created_at"], False) if last else "—", border=True)

    sections = policy_sections()
    rows = [
        {
            "Document": p.name,
            "Pages": pages[p.name],
            "Sections": len(sections.get(p.name, [])),
            "Size (KB)": round(p.stat().st_size / 1024),
            "Updated": datetime.fromtimestamp(p.stat().st_mtime),
        }
        for p in pdfs
    ]
    with card("docs"):
        card_title("Indexed documents")
        st.dataframe(
            pd.DataFrame(rows),
            hide_index=True,
            width="stretch",
            column_config={"Updated": st.column_config.DatetimeColumn(format="DD MMM YYYY, HH:mm")},
        )
        if st.button("Re-index all documents", icon=":material/sync:"):
            with st.spinner("Re-indexing..."):
                n = build_index()
            policy_sections.clear()
            store.audit(user.username, user.role, "policy.reindex", detail=f"{n} chunks")
            st.toast(f"Indexed {n} chunks", icon=":material/check_circle:")

    a, b = st.columns(2, gap="medium")
    with a, card("upload"):
        card_title(
            "Add policy documents",
            f"PDF only, up to {MAX_UPLOAD_MB} MB each. Numbered headings "
            "(e.g. '3.2 Sick Leave') become citable sections.",
        )
        files = st.file_uploader("Upload PDFs", type=["pdf"], accept_multiple_files=True, label_visibility="collapsed")
        st.caption(
            ":material/verified_user: Every file is scanned before indexing: file type, size, active content "
            "(JavaScript, embedded files), hidden instructions aimed at the AI, and personal data."
        )
        if files and st.button("Scan, upload and index", type="primary", icon=":material/upload:"):
            saved = []
            for f in files:
                data = f.getvalue()
                name = _safe_pdf_name(f.name)
                verdict, findings = guardrails.scan_document(data, MAX_UPLOAD_MB * 1024 * 1024)
                reasons = "; ".join(x.detail for x in findings)
                store.log_guardrail_events(None, user.employee_id, user.role, findings)
                if verdict == "reject":
                    st.error(f"**{f.name}** was rejected: {reasons}.", icon=":material/block:")
                    store.audit(user.username, user.role, "policy.rejected", target=name, detail=reasons)
                    continue
                if verdict == "quarantine":
                    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
                    (QUARANTINE_DIR / name).write_bytes(data)
                    st.error(
                        f"**{f.name}** was quarantined and not indexed: {reasons}. "
                        "Ask the document owner for a clean copy.",
                        icon=":material/gpp_bad:",
                    )
                    store.audit(user.username, user.role, "policy.quarantined", target=name, detail=reasons)
                    continue
                (POLICY_DIR / name).write_bytes(data)
                saved.append(name)
                store.audit(
                    user.username, user.role, "policy.upload", target=name, detail=f"{len(data)} bytes, scan clean"
                )
            if saved:
                with st.spinner("Indexing..."):
                    n = build_index()
                policy_sections.clear()
                st.success(f"Added {', '.join(saved)} · index now has {n} chunks.")
    with b, card("remove"):
        card_title("Remove a document", "The assistant stops citing it after re-indexing.")
        target = st.selectbox("Document", [p.name for p in pdfs], label_visibility="collapsed")
        sure = st.checkbox("I understand this deletes the file from the server")
        if st.button(
            "Remove document",
            icon=":material/delete:",
            disabled=not sure or len(pdfs) < 2,
            help="At least one document must remain." if len(pdfs) < 2 else None,
        ):
            (POLICY_DIR / target).unlink()
            n = build_index()
            policy_sections.clear()
            store.audit(user.username, user.role, "policy.remove", target=target, detail=f"index now {n} chunks")
            flash(f"Removed {target}. The index now has {n} chunks.")
            st.rerun()


# ---------- Security & audit ----------


def _controls(integrity: dict) -> list[tuple[str, str, str]]:
    """(status, control, how) for the security posture card. status: ok | warn | info."""
    from src.ai_gateway import RATE_LIMIT_REQUESTS, RATE_LIMIT_WINDOW_MINUTES
    from src.observability import otel_endpoint

    n_roles, n_perms = len(auth.ROLES), len(auth.PERMISSIONS)
    keyed = bool(os.getenv("AUDIT_SIGNING_KEY", "").strip())
    return [
        ("ok", "Password storage", f"PBKDF2-SHA256, {auth.PBKDF2_ITERATIONS:,} iterations, unique salt per user"),
        (
            "ok",
            "Brute-force protection",
            f"Locks after {auth.MAX_FAILED_LOGINS} failures for {auth.LOCKOUT_MINUTES} min; one error for all failures",
        ),
        ("ok", "Sessions", f"Server-side; signed out after {auth.SESSION_TIMEOUT_MINUTES} min idle; XSRF protection on"),
        ("ok", "Role-based access", f"{n_roles} roles, {n_perms} permissions, checked by every page and AI tool"),
        ("ok", "AI tool scoping", "An employee's assistant can only read that employee's records"),
        (
            "ok",
            "AI guardrails",
            (f"Injection blocking, personal-data redaction, output checks, {RATE_LIMIT_REQUESTS} questions / "
            f"{RATE_LIMIT_WINDOW_MINUTES} min"),
        ),
        (
            "ok" if integrity["ok"] else "warn",
            "Audit log integrity",
            f"HMAC-SHA256 hash chain · {integrity['checked']:,} entries verified"
            if integrity["ok"]
            else f"Chain broken at entry #{integrity['broken_at']}: {integrity['reason']}",
        ),
        ("ok" if keyed else "info", "Audit signing key", "From AUDIT_SIGNING_KEY" if keyed else
         "Local key file; use AUDIT_SIGNING_KEY from a secrets manager in production"),
        (
            "ok",
            "Data retention",
            (f"Questions, traces, guardrail events: {store.RETENTION_DAYS} days · audit log: "
            f"{store.AUDIT_RETENTION_DAYS} days"),
        ),
        ("ok", "Upload scanning", "Type, size, active content, hidden AI instructions and personal data"),
        ("ok", "Data exports", "Business reason required and audited; spreadsheet formulas neutralised"),
        ("ok" if otel_endpoint() else "info", "Telemetry export", f"OpenTelemetry → {otel_endpoint()}" if
         otel_endpoint() else "Local only; set OTEL_EXPORTER_OTLP_ENDPOINT to send traces to your platform"),
        ("info", "Single sign-on", "Demo accounts; connect an OpenID Connect provider (Entra ID, Okta) in production"),
    ]  # fmt: skip


CONTROL_BADGE = {
    "ok": ":green-badge[:material/check_circle: Active]",
    "warn": ":red-badge[:material/error: Action needed]",
    "info": ":gray-badge[:material/info: Demo setting]",
}


def security(user: auth.User) -> None:
    require(user, "audit.read")
    page_header(
        "Security & audit",
        "Security controls, who can do what, who signed in, and every sensitive action.",
        eyebrow="Trust & governance",
    )
    events = store.audit_events(5000)
    day_ago = (datetime.now() - timedelta(days=1)).isoformat()
    recent = [e for e in events if e["created_at"] > day_ago]
    c = st.columns(5)
    c[0].metric("Sign-ins · 24 h", sum(e["action"] == "login.success" for e in recent), border=True)
    c[1].metric(
        "Failed sign-ins · 24 h", sum(e["action"] in ("login.failed", "login.locked") for e in recent), border=True
    )
    c[2].metric("Access denied · 24 h", sum(e["action"] == "access.denied" for e in recent), border=True)
    c[3].metric("AI attacks · 24 h", sum(e["action"] == "guardrail.block" for e in recent), border=True)
    c[4].metric("Record views · 24 h", sum(e["action"] == "employee.view" for e in recent), border=True)

    integrity = store.verify_audit_chain()
    with card("controls"):
        card_title("Security controls", "What protects the portal and its data, and how it is configured.")
        rows = "\n".join(f"| {CONTROL_BADGE[st_]} | **{name}** | {how} |" for st_, name, how in _controls(integrity))
        st.markdown("| Status | Control | How |\n|---|---|---|\n" + rows)
    a, b = st.columns([1, 1.3], gap="medium")
    with a, card("integrity"):
        card_title("Audit log integrity", "Each entry is signed and chained to the one before it.")
        if integrity["ok"]:
            st.success(
                f"**Verified.** All {integrity['checked']:,} entries match their signatures; nothing was "
                "edited or removed.",
                icon=":material/verified:",
            )
        else:
            st.error(
                f"**Tampering detected** at entry #{integrity['broken_at']}: {integrity['reason']}. "
                "Investigate before relying on this log.",
                icon=":material/gpp_bad:",
            )
        st.caption(f"Checked just now · retention {store.AUDIT_RETENTION_DAYS} days")
    with b, card("accounts"):
        card_title("Accounts", "Demo accounts. In production, connect your identity provider (SSO).")
        last = store.last_logins()
        rows = [
            {
                "User": u,
                "Name": r["name"],
                "Role": auth.ROLES[r["role"]]["label"],
                "Last sign-in": datetime.fromisoformat(last[u]) if u in last else pd.NaT,
            }
            for u, r in auth.load_accounts().items()
        ]
        st.dataframe(
            pd.DataFrame(rows),
            hide_index=True,
            width="stretch",
            column_config={"Last sign-in": st.column_config.DatetimeColumn(format="DD MMM, HH:mm")},
        )

    with card("matrix"):
        card_title("Role permissions", "Enforced on every page and in the AI assistant's tools.")
        matrix = pd.DataFrame(
            [
                {"Permission": desc, **{r["label"]: perm in r["permissions"] for r in auth.ROLES.values()}}
                for perm, desc in auth.PERMISSIONS.items()
            ]
        )
        st.dataframe(
            matrix,
            hide_index=True,
            width="stretch",
            height=36 * (len(matrix) + 1) + 3,
            column_config={
                "Permission": st.column_config.TextColumn(width=480),
                **{r["label"]: st.column_config.CheckboxColumn(width=110) for r in auth.ROLES.values()},
            },
        )

    with card("audit"):
        card_title("Audit log", f"Most recent {len(events):,} events")
        df = pd.DataFrame(events)
        if df.empty:
            st.caption("No events yet.")
        else:
            f1, f2, f3 = st.columns([1.2, 1.6, 0.7])
            actions = f1.multiselect(
                "Action", sorted(df["action"].unique()), placeholder="All actions", label_visibility="collapsed"
            )
            who = f2.text_input("Actor", placeholder="Filter by user", label_visibility="collapsed")
            if actions:
                df = df[df["action"].isin(actions)]
            if who.strip():
                df = df[df["actor"].str.contains(who.strip(), case=False, regex=False)]
            df["created_at"] = pd.to_datetime(df["created_at"])
            view = (
                df.drop(columns=["prev_hash"])
                .fillna({"role": "", "target": "", "detail": ""})
                .rename(
                    columns={
                        "id": "#",
                        "created_at": "Time",
                        "actor": "Actor",
                        "role": "Role",
                        "action": "Action",
                        "target": "Target",
                        "detail": "Detail",
                        "hash": "Signature",
                    }
                )
            )
            view["Signature"] = view["Signature"].str[:12]
            with f3:
                export_csv(user, view, label="Export", filename="audit_log.csv", action="audit.export", key="audit-x")
            st.dataframe(
                view,
                hide_index=True,
                width="stretch",
                height=380,
                column_config={
                    "#": st.column_config.NumberColumn(width=60),
                    "Time": st.column_config.DatetimeColumn(format="DD MMM YYYY, HH:mm:ss", width=170),
                    "Signature": st.column_config.TextColumn(width=110, help="First characters of the HMAC"),
                },
            )

    if auth.can(user, "demo.reset"):
        with card("reset"):
            card_title(
                "Reset demo data",
                "Restores the sample cases, assistant history and traces, and starts a new audit log.",
            )
            sure = st.checkbox("I want to wipe and re-seed the demo data")
            if st.button("Reset demo data", icon=":material/restart_alt:", disabled=not sure):
                require(user, "demo.reset")
                store.reset_demo_data(user.username, user.role)
                flash("Demo data reset: sample cases, assistant history and traces restored, audit log restarted.")
                st.rerun()

"""Employee self-service pages. Everything here is scoped to the signed-in employee's own records."""

from datetime import date, datetime

import streamlit as st

from src import auth, store
from src.config import POLICY_DIR
from src.hr_data import ENTITLEMENTS, employee, employees, probation_end, recommendations, tenure_label
from src.ui import nav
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


def employee_title(emp_id: str) -> str:
    rec = employee(emp_id) or {}
    return " · ".join(x for x in (rec.get("title"), rec.get("department")) if x)


def _greeting() -> str:
    h = datetime.now().hour
    return "Good morning" if h < 12 else "Good afternoon" if h < 17 else "Good evening"


def home(user: auth.User) -> None:
    require(user, "self.view")
    rec = employee(user.employee_id)
    if rec is None:
        st.error("We couldn't find your employee record. Please contact HR.")
        return
    tickets = store.list_tickets(user.employee_id)
    open_tickets = [t for t in tickets if t["status"] != "Resolved"]
    overdue = sum(store.sla_state(t) == "Overdue" for t in open_tickets)
    manager = employees().get(rec["manager_id"] or "", {}).get("name", "—")

    page_header(
        f"{_greeting()}, {rec['name'].split()[0]}",
        f"{rec['title']} · {rec['department']} · {rec['location']} · Employee ID {user.employee_id}",
        eyebrow="My dashboard",
        aside=f"{date.today():%A, %d %B %Y}",
    )
    if rec["on_probation"]:
        st.markdown(f":orange-badge[:material/hourglass_top: On probation until {probation_end(rec):%d %b %Y}]")

    bal, taken = rec["leave_balance"], rec.get("leave_taken_ytd", {})
    c = st.columns(4)
    c[0].metric(
        "Annual leave left",
        f"{bal['annual']:g} days",
        border=True,
        help="Accrues at 1.5 days per month; up to 10 days carry forward (Handbook 3.1).",
    )
    c[1].metric(
        "Sick leave left",
        f"{bal['sick']} of {ENTITLEMENTS['sick']}",
        border=True,
        help="12 days a year; doesn't carry forward (Handbook 3.2).",
    )
    c[2].metric(
        "Casual leave left",
        f"{bal['casual']} of {ENTITLEMENTS['casual']}",
        border=True,
        help="6 days a year for personal matters (Handbook 3.3).",
    )
    c[3].metric(
        "Open HR requests",
        len(open_tickets),
        border=True,
        delta=f"{overdue} overdue" if overdue else None,
        delta_color="inverse",
    )

    left, right = st.columns([1.65, 1], gap="medium")
    with left, card("recs"):
        card_title("Recommended for you", "Based on your profile and the company policies that apply to you.")
        recs = recommendations(rec)
        for i, r in enumerate(recs):
            ic, body = st.columns([0.07, 0.93])
            ic.markdown(f"### {r['icon']}")
            with body:
                st.markdown(f"**{r['title']}**  \n{r['body']}")
                a, b = st.columns([1, 1], vertical_alignment="center")
                a.html(f'<span class="rec-cite">{r["cite"]}</span>')
                if b.button("Ask the assistant", key=f"rec-{i}", icon=":material/arrow_forward:", type="tertiary"):
                    nav.ask_assistant(r["ask"])
            if i < len(recs) - 1:
                st.html('<hr class="soft">')
    with right:
        with card("leave"):
            card_title("Leave this year", "Days left, and days already taken this year.")
            annual_total = bal["annual"] + taken.get("annual", 0)
            meter(
                "Annual",
                bal["annual"],
                annual_total or 1,
                note=f"{taken.get('annual', 0):g} taken"
                + (" · max 3 days during probation" if rec["on_probation"] else ""),
            )
            meter("Sick", bal["sick"], ENTITLEMENTS["sick"], note=f"{taken.get('sick', 0)} taken")
            meter("Casual", bal["casual"], ENTITLEMENTS["casual"], note=f"{taken.get('casual', 0)} taken")
        with card("myreq"):
            card_title("My HR requests", f"{len(open_tickets)} open · {len(tickets)} in total")
            if not tickets:
                st.caption("You haven't raised any requests yet.")
            for t in tickets[:3]:
                st.markdown(f"**{t['subject']}**  \n{STATUS_BADGE[t['status']]} {SLA_BADGE[store.sla_state(t)]}")
                st.caption(f"{t['ticket_id']} · {t['category']} · raised {fmt_dt(t['created_at'], False)}")
            if st.button("View all requests", icon=":material/list_alt:", width="stretch"):
                st.switch_page(nav.PAGES["requests"])
        with card("profile"):
            card_title("My profile")
            st.markdown(
                f"**Manager** · {manager}  \n**Joined** · {date.fromisoformat(rec['joined']):%d %b %Y} "
                f"({tenure_label(rec)})  \n**Type** · {rec['employment_type']}  \n**Email** · {rec['email']}"
            )
    st.caption(":material/lock: You're seeing your own records only. Anything else about colleagues stays with HR.")


def requests(user: auth.User) -> None:
    require(user, "requests.own")
    page_header(
        "My HR requests",
        "Raise a question with the People team and track it to resolution.",
        eyebrow="My workspace",
        aside=f"HR responds within {store.SLA_WORKING_DAYS} working days",
    )
    tickets = store.list_tickets(user.employee_id)
    c = st.columns(3)
    for col, status in zip(c, store.STATUSES, strict=True):
        col.metric(status, sum(t["status"] == status for t in tickets), border=True)

    with (
        st.expander("Raise a new request", icon=":material/add_circle:", expanded=not tickets),
        st.form("new-request", clear_on_submit=True, border=False),
    ):
        a, b = st.columns(2)
        category = a.selectbox("Category", store.CATEGORIES)
        priority = b.selectbox("Priority", ["Normal", "High", "Urgent"])
        subject = st.text_input("Subject", max_chars=80, placeholder="e.g. Add my spouse to medical insurance")
        details = st.text_area("Details", max_chars=2000, placeholder="What do you need help with?")
        if st.form_submit_button("Submit request", type="primary"):
            if not subject.strip() or not details.strip():
                st.error("Please add a subject and some details.")
            else:
                t = store.create_ticket(user.employee_id, category, details, subject=subject, priority=priority)
                store.audit(user.username, user.role, "case.create", target=t["ticket_id"], detail=category)
                flash(f"Request {t['ticket_id']} submitted. HR will reply by {fmt_dt(t['due_at'])}.")
                st.rerun()

    if not tickets:
        st.caption("No requests yet.")
    for t in tickets:
        with card(f"t-{t['ticket_id']}"):
            top, side = st.columns([3, 1.2])
            top.markdown(
                f"**{t['subject']}**  \n{STATUS_BADGE[t['status']]} {SLA_BADGE[store.sla_state(t)]} "
                f"{PRIORITY_BADGE[t['priority']]}"
            )
            side.caption(f"{t['ticket_id']}  \n{t['category']} · via {t['channel']}")
            st.markdown(f"> {t['question']}")
            meta = f"Raised {fmt_dt(t['created_at'])} · reply due {fmt_dt(t['due_at'])}" + (
                f" · handled by {t['assignee']}" if t["assignee"] else " · awaiting assignment"
            )
            st.caption(meta)
            if t["resolution"]:
                st.success(
                    f"**Resolution** ({fmt_dt(t['resolved_at'])}): {t['resolution']}", icon=":material/task_alt:"
                )


@st.cache_data(ttl=300, show_spinner=False)
def policy_sections() -> dict[str, list[tuple[str, int]]]:
    from src.ingest import get_vectorstore

    data = get_vectorstore().get(include=["metadatas"])
    out: dict[str, dict[str, int]] = {}
    for md in data["metadatas"]:
        out.setdefault(md["source"], {}).setdefault(md["section"], md["page"])
    return {
        doc: sorted(
            secs.items(), key=lambda kv: [int(x) if x.isdigit() else 0 for x in kv[0].split()[0].rstrip(".").split(".")]
        )
        for doc, secs in out.items()
    }


def policies(user: auth.User) -> None:
    require(user, "policies.read")
    from src.rag import retrieve

    page_header(
        "Policy library", "Search every HR policy in plain language, or browse the documents.", eyebrow="My workspace"
    )
    with card("search"):
        card_title("Search the policies", "Finds the most relevant sections. Works even without the AI model.")
        query = st.text_input(
            "Search", placeholder="e.g. medical certificate for sick leave", label_visibility="collapsed"
        )
        if query.strip():
            for i, h in enumerate(retrieve(query, k=4)):
                st.markdown(
                    f"**{h['section']}** · {h['source'].replace('_', ' ').removesuffix('.pdf')} · page {h['page']}"
                )
                st.caption(h["text"].split("\n", 1)[-1][:600])
                if st.button(
                    "Ask the assistant about this", key=f"ask-sec-{i}", type="tertiary", icon=":material/forum:"
                ):
                    nav.ask_assistant(query)

    st.write("")
    sections = policy_sections()
    pdfs = sorted(POLICY_DIR.glob("*.pdf"))
    cols = st.columns(max(1, min(len(pdfs), 3)))
    for i, pdf in enumerate(pdfs):
        with cols[i % len(cols)], card(f"doc-{i}"):
            card_title(
                pdf.stem.replace("_", " "),
                f"{pdf.stat().st_size / 1024:.0f} KB · updated {datetime.fromtimestamp(pdf.stat().st_mtime):%d %b %Y}",
            )
            for section, page in sections.get(pdf.name, []):
                st.markdown(f"<span class='fine'>p.{page}</span> &nbsp;{section}", unsafe_allow_html=True)
            st.download_button(
                "Download PDF",
                pdf.read_bytes(),
                file_name=pdf.name,
                mime="application/pdf",
                icon=":material/download:",
                key=f"dl-{i}",
                width="stretch",
            )

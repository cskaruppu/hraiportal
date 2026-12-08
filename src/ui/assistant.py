"""Chat page shared by the employee assistant and the HR copilot.

The role passed to the agent always comes from the signed-in session. Every question goes through the
AI gateway (src/ai_gateway.py): guardrails, tracing and logging happen there. This page shows what the
guardrails did (redactions, escalations, grounding check) next to each answer; users can rate answers.
"""

import html

import streamlit as st

from src import ai_gateway, auth, store
from src.config import COMPANY_NAME, llm_status
from src.guardrails import RULE_LABELS
from src.hr_data import employee, recommendations
from src.ui import nav
from src.ui.theme import page_header

MODES = {
    "employee": {
        "page": "assistant",
        "permission": "assistant.self",
        "eyebrow": "My workspace",
        "title": "Ask HR",
        "subtitle": f"Answers come from the {COMPANY_NAME} HR policies, with document, section and page citations.",
        "scope": (
            "Your assistant can read the policy documents and **your own** leave balance and HR "
            "requests. It can't see anyone else's records."
        ),
        "placeholder": "Ask about leave, insurance, expenses, remote work...",
    },
    "hr_admin": {
        "page": "copilot",
        "permission": "assistant.hr",
        "eyebrow": "HR administration",
        "title": "HR Copilot",
        "subtitle": "Policy answers plus live HR data: any employee's record, all cases and workforce figures.",
        "scope": (
            "Full HR access: the copilot can look up **any employee** and all cases. Use it only for "
            "HR work. Every copilot question is recorded in the audit log."
        ),
        "placeholder": "Ask about policies, employees, cases or the workforce...",
    },
}
HR_SUGGESTIONS = [
    "Who is currently on probation, and when does it end?",
    "Which HR cases are still open or overdue?",
    "What is Vikram Shah's leave balance, and will any of it lapse this year?",
    "Give me headcount by department.",
]
DEFAULT_SUGGESTIONS = [
    "How many sick days do I get, and when do I need a medical certificate?",
    "How much annual leave do I have left?",
    "What is the meal limit when travelling for work?",
    "Can I add my parents to my medical insurance?",
]


@st.cache_resource(show_spinner="Starting the HR agent and MCP tools...")
def get_runner(llm_label: str):  # one agent per model; switching LLM_PROVIDER in .env builds a new one
    from src.agent import HRAgentRunner

    return HRAgentRunner()


def _suggestions(user: auth.User, mode: str) -> list[str]:
    if mode == "hr_admin":
        return HR_SUGGESTIONS
    rec = employee(user.employee_id)
    personal = [r["ask"] for r in recommendations(rec, limit=3)] if rec else []
    return list(dict.fromkeys(personal + DEFAULT_SUGGESTIONS))[:4]


def _render_extras(msg: dict) -> None:
    if msg.get("sources"):
        with st.expander(f"Sources ({len(msg['sources'])})", icon=":material/menu_book:"):
            for s in msg["sources"]:
                st.markdown(f"**{s['source']}** · {s['section']} · page {s['page']}")
                st.caption(s["text"])
    badges = []
    if rule := msg.get("blocked_rule"):
        badges.append(f":red-badge[:material/block: Blocked by guardrail · {RULE_LABELS.get(rule, rule)}]")
    if removed := msg.get("output_redactions"):
        badges.append(f":violet-badge[:material/visibility_off: Hidden in answer: {', '.join(removed)}]")
    if (g := msg.get("grounding")) and g["checked"]:
        if g["unsupported"]:
            figs = ", ".join(g["unsupported"])
            badges.append(f":orange-badge[:material/error: Check figure{'s' * (len(g['unsupported']) > 1)}: {figs}]")
        else:
            badges.append(f":green-badge[:material/verified: {g['checked']} figures match sources]")
    if "quality.uncited" in msg.get("flags", []):
        badges.append(":orange-badge[:material/format_quote: No citation]")
    if badges:
        st.markdown(" ".join(badges), help=(
            "Guardrails check every answer: personal data is hidden, and figures are compared with the cited "
            "policy text and HR records. 'Check figure' means a number wasn't found there verbatim (it may be "
            "calculated), so verify it before acting on it."
        ))  # fmt: skip
    if msg.get("trace_id"):
        tools = ", ".join(dict.fromkeys(msg.get("tools_used") or [])) or "none"
        st.caption(
            f":material/build: Tools: {tools} · :material/timer: {msg['seconds']}s · "
            f":material/fingerprint: Trace `{msg['trace_id'][:8]}`"
        )
    if event_id := msg.get("event_id"):
        st.feedback("thumbs", key=f"fb-{event_id}", on_change=_rate, args=(event_id,))


def _render_user(msg: dict) -> None:
    st.markdown(msg["content"])
    if removed := msg.get("redactions"):
        st.caption(f":material/shield_lock: Removed before sending to the AI: {', '.join(removed)}")


def _rate(event_id: int) -> None:
    value = st.session_state.get(f"fb-{event_id}")
    if value is not None:
        store.rate_chat(event_id, int(value))


def render(user: auth.User, mode: str) -> None:
    cfg = MODES[mode]
    from src.ui.session import require

    require(user, cfg["permission"])
    llm_ready, llm_label = llm_status()
    page_header(
        cfg["title"],
        cfg["subtitle"],
        eyebrow=cfg["eyebrow"],
        aside=f"Model · {html.escape(llm_label)}" if llm_ready else "",
    )
    st.info(cfg["scope"], icon=":material/shield_person:" if mode == "employee" else ":material/admin_panel_settings:")

    key = f"chat-{mode}"
    messages: list[dict] = st.session_state.setdefault(key, [])
    pending = st.session_state.pop(nav.PENDING_KEY, None)
    prompt = pending[1] if pending and pending[0] == cfg["page"] else None

    if not llm_ready:
        st.warning(llm_label, icon=":material/warning:")
        st.caption("Until the model is set up, you can still search the policies on the Policy library page.")
        return

    if messages and st.button("New conversation", icon=":material/add_comment:"):
        st.session_state[key] = []
        st.rerun()

    for msg in messages:
        with st.chat_message(msg["role"]):
            if msg["role"] == "user":
                _render_user(msg)
                continue
            for notice in msg.get("notices", []):
                st.info(notice, icon=":material/support:")
            st.markdown(msg["content"])
            _render_extras(msg)

    if not messages and not prompt:
        st.markdown("**Suggested questions**")
        cols = st.columns(2)
        for i, ex in enumerate(_suggestions(user, mode)):
            if cols[i % 2].button(ex, key=f"sugg-{mode}-{i}", width="stretch"):
                st.session_state[nav.PENDING_KEY] = (cfg["page"], ex)
                st.rerun()

    prompt = st.chat_input(cfg["placeholder"]) or prompt
    if prompt:
        messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            with st.spinner("Checking the policy documents and HR records..."):
                history = [{"role": m["role"], "content": m["content"]} for m in messages]
                reply = ai_gateway.ask(lambda: get_runner(llm_label), user, history, mode)
            st.markdown(reply["content"])
        if reply["input_redactions"]:  # show the user what was actually sent
            messages[-1] = {"role": "user", "content": reply["sent_question"], "redactions": reply["input_redactions"]}
        messages.append(reply)
        st.rerun()

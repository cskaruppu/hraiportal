"""Chat page shared by the employee assistant and the HR copilot.

The role passed to the agent always comes from the signed-in session. Each answer is logged
(question, topic, answered or not, tools, time) for the HR AI insights page; employees can rate it.
"""

import html

import anthropic
import streamlit as st

from src import auth, store
from src.config import llm_status
from src.hr_data import employee, recommendations
from src.insights import looks_declined, topic_for
from src.ui import nav
from src.ui.theme import page_header

MODES = {
    "employee": {
        "page": "assistant",
        "permission": "assistant.self",
        "eyebrow": "My workspace",
        "title": "Ask HR",
        "subtitle": "Answers come from the company's HR policies, with document, section and page citations.",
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
    if msg.get("tools_used") is not None:
        tools = ", ".join(dict.fromkeys(msg["tools_used"])) or "none"
        st.caption(f":material/build: Tools: {tools} · :material/timer: {msg['seconds']}s")
    if event_id := msg.get("event_id"):
        st.feedback("thumbs", key=f"fb-{event_id}", on_change=_rate, args=(event_id,))


def _rate(event_id: int) -> None:
    value = st.session_state.get(f"fb-{event_id}")
    if value is not None:
        store.rate_chat(event_id, int(value))


def _answer(user: auth.User, mode: str, history: list[dict], llm_label: str) -> dict:
    try:
        result = get_runner(llm_label).ask(history, user.employee_id, role=mode)
    except anthropic.AuthenticationError:
        return {"role": "assistant", "content": "⚠️ The Anthropic API key in `.env` was rejected. Check it and restart."}
    except Exception as exc:  # surface setup/network problems in the chat
        return {"role": "assistant", "content": f"⚠️ Something went wrong: `{type(exc).__name__}: {exc}`"}

    question = history[-1]["content"]
    answered = bool(result["answer"]) and not looks_declined(result["answer"])
    top = result["sources"][0] if result["sources"] and answered else {}
    topic = topic_for(top.get("section", ""), top.get("source", ""), question) if answered else topic_for(question)
    event_id = store.log_chat(
        user.employee_id, user.role, question, topic, answered, result["tools_used"], result["seconds"]
    )
    if mode == "hr_admin":
        store.audit(
            user.username,
            user.role,
            "copilot.query",
            detail=question[:200],
            target=",".join(dict.fromkeys(result["tools_used"])) or None,
        )
    return {"role": "assistant", "content": result["answer"], **result, "event_id": event_id}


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
                reply = _answer(user, mode, history, llm_label)
            st.markdown(reply["content"])
        messages.append(reply)
        st.rerun()

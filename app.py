"""HR Onboarding & Policy Q&A Assistant (Level 1). Run:  uv run streamlit run app.py"""

import json

import anthropic
import streamlit as st

from src.config import MOCK_DIR, POLICY_DIR, llm_status
from src.ingest import build_index, index_size

st.set_page_config(page_title="HR Policy Assistant", page_icon="🧭", layout="wide")


@st.cache_resource(show_spinner="Starting the HR agent and MCP tools...")
def get_runner(llm_label: str):  # one agent per model; switching LLM_PROVIDER in .env builds a new one
    from src.agent import HRAgentRunner

    return HRAgentRunner()


employees = json.loads((MOCK_DIR / "employees.json").read_text(encoding="utf-8"))

# ---------- Sidebar ----------
with st.sidebar:
    st.header("Signed in as")
    emp_id = st.selectbox(
        "Employee (mock)",
        list(employees),
        format_func=lambda e: f"{e} – {employees[e]['name']} ({employees[e]['department']})",
    )
    if st.button("New conversation", use_container_width=True):
        st.session_state.messages = []

    st.divider()
    st.header("Policy index")
    if index_size() == 0:
        with st.spinner("Indexing policy PDFs..."):
            build_index()
    st.caption(f"{index_size()} chunks from {len(list(POLICY_DIR.glob('*.pdf')))} PDFs")
    for pdf in sorted(POLICY_DIR.glob("*.pdf")):
        st.caption(f"📄 {pdf.name}")
    if st.button("Rebuild index", use_container_width=True):
        with st.spinner("Re-indexing..."):
            n = build_index()
        st.success(f"Indexed {n} chunks")

    st.divider()
    st.header("HR inquiries logged")
    inquiries_file = MOCK_DIR / "hr_inquiries.json"
    tickets = json.loads(inquiries_file.read_text(encoding="utf-8")) if inquiries_file.exists() else []
    mine = [t for t in tickets if t["employee_id"] == emp_id]
    if mine:
        for t in mine[-5:][::-1]:
            st.caption(f"🎫 {t['ticket_id']} · {t['category']} · {t['status']}")
    else:
        st.caption("None yet")

# ---------- Main chat ----------
st.title("🧭 HR Onboarding & Policy Assistant")
st.caption("Answers are grounded in company HR policy PDFs, with document, section and page citations.")

llm_ready, llm_label = llm_status()
if not llm_ready:
    st.warning(llm_label)
    st.stop()
st.caption(f"🤖 Model: {llm_label}  ·  switch with `LLM_PROVIDER` in `.env`")

if "messages" not in st.session_state:
    st.session_state.messages = []


def render_extras(msg: dict):
    if msg.get("sources"):
        with st.expander(f"📚 Sources ({len(msg['sources'])})"):
            for s in msg["sources"]:
                st.markdown(f"**{s['source']}** · {s['section']} · page {s['page']}")
                st.caption(s["text"])
    if msg.get("tools_used") is not None:
        tools = ", ".join(dict.fromkeys(msg["tools_used"])) or "none"
        st.caption(f"⚙️ Tools: {tools} · ⏱️ {msg['seconds']}s")


for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        render_extras(msg)

if not st.session_state.messages:
    st.markdown("**Try asking:**")
    examples = [
        "How many sick days do I get, and when do I need a medical certificate?",
        "How much annual leave do I have left, and can I take it during probation?",
        "What is the meal limit when travelling for work?",
        "Can I add my parents to my medical insurance?",
    ]
    cols = st.columns(2)
    for i, ex in enumerate(examples):
        if cols[i % 2].button(ex, use_container_width=True):
            st.session_state.pending = ex
            st.rerun()

prompt = st.chat_input("Ask about leave, insurance, expenses, remote work...") or st.session_state.pop("pending", None)
if prompt:
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Checking the policy documents..."):
            history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
            try:
                result = get_runner(llm_label).ask(history, emp_id)
                reply = {"role": "assistant", "content": result["answer"], **result}
            except anthropic.AuthenticationError:
                reply = {
                    "role": "assistant",
                    "content": "⚠️ The Anthropic API key in `.env` was rejected. Check it and restart.",
                }
            except Exception as exc:  # surface setup/network problems in the chat
                reply = {"role": "assistant", "content": f"⚠️ Something went wrong: `{type(exc).__name__}: {exc}`"}
        st.markdown(reply["content"])
        render_extras(reply)
    st.session_state.messages.append(reply)
    st.rerun()

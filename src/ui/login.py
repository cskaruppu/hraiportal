"""Sign-in page: credentials form plus one-click demo accounts (which use the same checks)."""

import html

import streamlit as st

from src import auth
from src.config import APP_NAME, COMPANY_NAME
from src.ui import session
from src.ui.theme import LOGO_IMG, card

DEMO_ACCOUNTS = [
    ("asha.rao", "Asha Rao", "Employee · Engineering", "New joiner on probation"),
    ("vikram.shah", "Vikram Shah", "Employee · Sales", "Leave about to lapse, travel expenses"),
    ("priya.nair", "Priya Nair", "HR Admin · People team", "Full access: dashboards, cases, audit"),
    ("farah.sharma", "Farah Sharma", "Auditor · Operations", "Read-only: AI observability and audit log"),
]

FEATURES = [
    ("🧭", "Answers grounded in your policies", "Every answer cites the document, section and page."),
    ("🔐", "Role-based access", "Employees see only their own records. HR sees the whole picture."),
    ("🛡️", "Guardrails on every answer", "Prompt-injection blocking, personal-data redaction, fact checks."),
    ("📊", "Observable and auditable", "Traces, latency and token use for every answer; a tamper-evident audit log."),
]


def _finish(user: auth.User | None, message: str) -> None:
    if user:
        session.sign_in(user)
        st.rerun()
    else:
        st.error(message, icon=":material/error:")


def render() -> None:
    left, right = st.columns([1.15, 1], gap="large")
    with left:
        feats = "".join(
            f'<div class="feat"><div class="ic">{ic}</div><div><b>{t}</b><span>{d}</span></div></div>'
            for ic, t, d in FEATURES
        )
        st.html(
            f'<div class="hero">{LOGO_IMG}'
            "<h1>Your HR, answered in seconds.</h1>"
            f"<p>{html.escape(APP_NAME)} is the AI-powered HR portal for {html.escape(COMPANY_NAME)} employees and the "
            "People team: policy answers, leave, requests and HR operations in one place.</p>"
            f"{feats}"
            '<p class="fine" style="color:#9fb3d1;margin-top:2rem">Demo environment: the policies, people and '
            "activity shown here are fictional sample data.</p>"
            "</div>"
        )

    with right:
        st.write("")
        with card("signin"):
            st.markdown("### Sign in")
            if notice := st.session_state.pop(session.NOTICE_KEY, None):
                st.info(notice, icon=":material/schedule:")
            with st.form("signin", border=False):
                ident = st.text_input("Username or work email", placeholder="firstname.lastname")
                pw = st.text_input("Password", type="password")
                submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
            if submitted:
                _finish(*auth.authenticate(ident, pw))
            st.caption(
                f"Accounts lock for {auth.LOCKOUT_MINUTES} minutes after {auth.MAX_FAILED_LOGINS} failed attempts. "
                f"Sessions end after {auth.SESSION_TIMEOUT_MINUTES} minutes of inactivity."
            )

        st.write("")
        with card("demo"):
            st.markdown("**Demo accounts**")
            st.caption(f"Password for every demo account: `{auth.DEMO_PASSWORD}`. Or sign in with one click:")
            for username, name, role, note in DEMO_ACCOUNTS:
                c1, c2 = st.columns([3, 1.3], vertical_alignment="center")
                c1.markdown(f"**{name}**  \n<span class='fine'>{role} · {note}</span>", unsafe_allow_html=True)
                if c2.button("Sign in", key=f"demo-{username}", width="stretch"):
                    _finish(*auth.authenticate(username, auth.DEMO_PASSWORD))

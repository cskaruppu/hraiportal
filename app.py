"""Brightpath People Hub: AI HR assistant with employee self-service and an HR admin console.

Run:  uv run streamlit run app.py   then open http://localhost:8501

Sign in with a demo account (password Demo@123): asha.rao or vikram.shah (Employee), priya.nair (HR Admin).
Employees only get the "My workspace" pages; HR Admins also get "HR administration".
"""

import html

import streamlit as st

from src import auth, store
from src.config import llm_status
from src.ingest import build_index, index_size
from src.ui import assistant, employee, hr, login, nav, session
from src.ui.theme import LOGO_PATH, inject_css, role_pill

st.set_page_config(
    page_title="Brightpath People Hub",
    page_icon=":material/diversity_3:",
    layout="wide",
    initial_sidebar_state="expanded",
)
inject_css()


@st.cache_resource(show_spinner="Preparing the HR portal...")
def startup() -> bool:
    store.init_db()  # creates the database and demo history on first run
    if index_size() == 0:
        build_index()
    return True


startup()
user = session.current_user()

if user is None:
    st.navigation(
        [st.Page(login.render, title="Sign in", icon=":material/login:", url_path="signin")], position="hidden"
    ).run()
    st.stop()


def page(fn, title: str, icon: str, url: str, **kw) -> st.Page:
    p = st.Page(lambda: fn(user), title=title, icon=icon, url_path=url, **kw)
    nav.PAGES[url] = p
    return p


pages = {
    "My workspace": [
        page(employee.home, "My dashboard", ":material/dashboard:", "home", default=True),
        page(lambda u: assistant.render(u, "employee"), "Ask HR", ":material/forum:", "assistant"),
        page(employee.requests, "My requests", ":material/confirmation_number:", "requests"),
        page(employee.policies, "Policy library", ":material/menu_book:", "policies"),
    ],
}
if auth.can(user, "hr.dashboard"):
    pages["HR administration"] = [
        page(hr.overview, "HR command center", ":material/monitoring:", "hr"),
        page(hr.directory, "Employee directory", ":material/badge:", "directory"),
        page(hr.cases, "Case management", ":material/support_agent:", "cases"),
        page(hr.insights, "AI insights", ":material/insights:", "insights"),
        page(lambda u: assistant.render(u, "hr_admin"), "HR Copilot", ":material/smart_toy:", "copilot"),
        page(hr.policy_admin, "Policy management", ":material/library_books:", "policy-admin"),
        page(hr.security, "Security & audit", ":material/shield_lock:", "security"),
    ]

st.logo(str(LOGO_PATH), size="large")
with st.sidebar:
    rec_title = employee.employee_title(user.employee_id)
    st.html(
        f'<div class="who"><div class="av">{html.escape(user.initials)}</div><div>'
        f'<div class="nm">{html.escape(user.name)}</div><div class="tt">{html.escape(rec_title)}</div>'
        f"{role_pill(user.role, user.role_label)}</div></div>"
    )
    if st.button("Sign out", icon=":material/logout:", width="stretch"):
        session.sign_out(user)
        st.rerun()
    ready, label = llm_status()
    st.caption(
        f"{':material/check_circle:' if ready else ':material/warning:'} AI model: "
        f"{label if ready else 'not set up'}  \n:material/lock_clock: Signs out after "
        f"{auth.SESSION_TIMEOUT_MINUTES} min idle"
    )

st.navigation(pages).run()

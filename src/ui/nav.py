"""Page registry, filled by app.py on every run, so pages can link to each other with st.switch_page."""

import streamlit as st

PAGES: dict[str, st.Page] = {}
PENDING_KEY = "pending_question"


def ask_assistant(question: str, page: str = "assistant") -> None:
    """Open an assistant page with this question already sent."""
    st.session_state[PENDING_KEY] = (page, question)
    st.switch_page(PAGES[page])

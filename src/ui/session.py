"""Signed-in session for the Streamlit app: who is signed in, idle timeout and permission checks.

Streamlit keeps st.session_state on the server, per browser tab, so the role can't be changed from
the browser. Pages call require() before reading any data, as well as being hidden from navigation.
"""

import time
from dataclasses import asdict

import streamlit as st

from src import auth, store

USER_KEY = "auth_user"
ACTIVE_KEY = "auth_last_active"
NOTICE_KEY = "auth_notice"


def current_user() -> auth.User | None:
    data = st.session_state.get(USER_KEY)
    if not data:
        return None
    user = auth.User(**data)
    now = time.time()
    if now - st.session_state.get(ACTIVE_KEY, now) > auth.SESSION_TIMEOUT_MINUTES * 60:
        sign_out(user, reason="timeout")
        st.session_state[NOTICE_KEY] = "You were signed out after 30 minutes of inactivity. Please sign in again."
        return None
    st.session_state[ACTIVE_KEY] = now
    return user


def sign_in(user: auth.User) -> None:
    st.session_state.clear()  # start a fresh session: nothing carries over from before sign-in
    st.session_state[USER_KEY] = asdict(user)
    st.session_state[ACTIVE_KEY] = time.time()


def sign_out(user: auth.User, reason: str = "user") -> None:
    store.audit(user.username, user.role, "logout", detail="Session timed out" if reason == "timeout" else None)
    st.session_state.clear()


def require(user: auth.User, permission: str) -> None:
    """Stop rendering the page unless the user has the permission; refusals are audited."""
    if auth.can(user, permission):
        return
    store.audit(user.username, user.role, "access.denied", target=permission)
    st.error("You don't have access to this page. If you need it, contact the HR team.", icon=":material/lock:")
    st.stop()

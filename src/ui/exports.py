"""Audited CSV exports: the user must give a business reason, and the export is written to the audit log.

Cells that start with = + - @ are prefixed with ' so a spreadsheet can't run them as formulas
(CSV / formula injection, OWASP).
"""

import pandas as pd
import streamlit as st

from src import auth, store

MIN_REASON = 10


def csv_safe(df: pd.DataFrame) -> pd.DataFrame:
    def clean(v):
        return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    return df.map(clean)


def _audit(user: auth.User, action: str, rows: int, filename: str, key: str) -> None:
    reason = st.session_state.get(f"{key}-reason", "").strip()
    store.audit(user.username, user.role, action, target=filename, detail=f"{rows} rows · reason: {reason[:200]}")


def export_csv(user: auth.User, df: pd.DataFrame, *, label: str, filename: str, action: str, key: str) -> None:
    """A popover with a required business reason and a download button."""
    with st.popover(label, icon=":material/download:"):
        st.caption("Exports are recorded in the audit log. Say why you need this data.")
        reason = st.text_input(
            "Business reason", key=f"{key}-reason", placeholder="e.g. Quarterly headcount review with Finance"
        )
        ok = len(reason.strip()) >= MIN_REASON
        st.download_button(
            f"Download {len(df):,} rows",
            csv_safe(df).to_csv(index=False).encode(),
            filename,
            "text/csv",
            type="primary",
            icon=":material/download:",
            disabled=not ok,
            key=f"{key}-download",
            on_click=_audit,
            args=(user, action, len(df), filename, key),
        )
        if reason.strip() and not ok:
            st.caption(f"Please give a little more detail ({MIN_REASON}+ characters).")

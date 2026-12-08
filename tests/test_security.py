"""Security controls: tamper-evident audit log, data retention, the auditor role and safe CSV exports.
Each test uses its own database, so tampering here can't affect other tests."""

import sqlite3
from datetime import datetime, timedelta

import pandas as pd
import pytest

from src import auth, config, store
from src.ui.exports import csv_safe


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "audit.db")
    store.init_db(seed=False)
    for i in range(5):
        store.audit("priya.nair", "hr_admin", "employee.view", target=f"E10{10 + i}")
    return tmp_path / "audit.db"


def _sql(path, query: str, *args) -> None:
    conn = sqlite3.connect(path)
    with conn:
        conn.execute(query, args)
    conn.close()


def test_audit_chain_verifies(fresh_db):
    result = store.verify_audit_chain()
    assert result == {"ok": True, "checked": 5, "broken_at": None, "reason": ""}
    rows = store.audit_events()
    assert all(len(r["hash"]) == 64 for r in rows)
    assert rows[-1]["prev_hash"] == store.GENESIS_HASH  # audit_events is newest first


def test_editing_an_entry_is_detected(fresh_db):
    _sql(fresh_db, "UPDATE audit_log SET target = 'E9999' WHERE id = 3")
    result = store.verify_audit_chain()
    assert not result["ok"] and result["broken_at"] == 3 and "changed" in result["reason"]


def test_deleting_an_entry_is_detected(fresh_db):
    _sql(fresh_db, "DELETE FROM audit_log WHERE id = 2")
    result = store.verify_audit_chain()
    assert not result["ok"] and result["broken_at"] == 3 and "removed" in result["reason"]


def test_rewriting_without_the_key_is_detected(fresh_db, monkeypatch):
    """An attacker who recomputes the chain with a different key still fails verification."""
    monkeypatch.setenv("AUDIT_SIGNING_KEY", "attacker-key")
    assert not store.verify_audit_chain()["ok"]


def test_legacy_logs_are_signed_once(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        "CREATE TABLE audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT NOT NULL, actor TEXT NOT NULL,"
        " role TEXT, action TEXT NOT NULL, target TEXT, detail TEXT);"
        "INSERT INTO audit_log (created_at, actor, action) VALUES ('2026-01-01T09:00:00', 'priya.nair', 'login.success');"
    )
    conn.close()
    monkeypatch.setattr(config, "DB_PATH", path)
    store.init_db(seed=False)
    assert store.verify_audit_chain() == {"ok": True, "checked": 1, "broken_at": None, "reason": ""}
    # Once signed, an unsigned row is tampering, not something to sign.
    _sql(path, "INSERT INTO audit_log (created_at, actor, action) VALUES ('2026-01-02T09:00:00', 'x', 'forged')")
    store.init_db(seed=False)
    assert not store.verify_audit_chain()["ok"]


def test_retention_purges_old_records_and_is_audited(fresh_db):
    now = datetime.now().replace(microsecond=0)
    old, recent = now - timedelta(days=store.RETENTION_DAYS + 5), now - timedelta(days=1)
    for when in (old, recent):
        store.log_chat("E1002", "employee", "q", "Leave", True, [], 1.0, created_at=when)
        store.save_trace(
            {"trace_id": when.isoformat(), "created_at": when.isoformat(), "employee_id": "E1002", "role": "employee",
             "status": "ok", "latency_ms": 10}
        )  # fmt: skip
    removed = store.purge_expired(now)
    assert removed["chat_events"] == 1 and removed["traces"] == 1
    assert len(store.chat_events()) == 1 and len(store.traces()) == 1
    assert store.audit_events(1)[0]["action"] == "retention.purge"
    assert store.verify_audit_chain()["ok"]  # the chain survives the purge


def test_auditor_is_read_only_oversight():
    auditor = auth.get_user("farah.sharma")
    assert auditor and auditor.role == "auditor" and auditor.employee_id == "E1045"
    assert auth.can(auditor, "audit.read") and auth.can(auditor, "observability.read")
    assert auth.can(auditor, "assistant.self")
    for perm in ("employees.read_all", "cases.manage", "assistant.hr", "policies.manage", "demo.reset"):
        assert not auth.can(auditor, perm), perm
    employee = auth.get_user("asha.rao")
    assert not auth.can(employee, "observability.read") and not auth.can(employee, "audit.read")


def test_csv_exports_neutralise_formulas():
    df = pd.DataFrame({"name": ['=HYPERLINK("http://x")', "+1-555", "@SUM(A1)", "Asha"], "n": [1, 2, 3, 4]})
    out = csv_safe(df)
    assert list(out["name"]) == ['\'=HYPERLINK("http://x")', "'+1-555", "'@SUM(A1)", "Asha"]
    assert list(out["n"]) == [1, 2, 3, 4]

"""Offline tests for the portal's data layer: cases and SLAs, analytics, audit and recommendations."""

from datetime import date, datetime

import pytest

from src import store
from src.hr_data import employee, employees, probation_end, recommendations
from src.insights import looks_declined, topic_for


@pytest.fixture(scope="module", autouse=True)
def db():
    store.init_db()


def test_demo_directory_keeps_eval_employees():
    emps = employees()
    assert len(emps) >= 40
    assert emps["E1002"]["name"] == "Vikram Shah" and emps["E1002"]["leave_balance"]["annual"] == 11.5
    assert emps["E1001"]["on_probation"] and emps["E1001"]["leave_balance"]["annual"] == 3.0
    for emp_id, rec in emps.items():
        assert rec["manager_id"] is None or rec["manager_id"] in emps, emp_id
        assert 0 <= rec["leave_balance"]["sick"] <= 12 and 0 <= rec["leave_balance"]["casual"] <= 6


def test_seeded_history_exists():
    assert len(store.list_tickets()) > 30
    assert len(store.chat_events()) > 100
    assert store.list_tickets("E1001") and store.list_tickets("E1002")


def test_working_days_skip_weekends():
    friday = datetime(2026, 12, 4, 15, 0)
    assert store.add_working_days(friday, 2) == datetime(2026, 12, 8, 15, 0)  # Tue


def test_sla_states():
    t = {"status": "Open", "due_at": "2026-12-08T15:00:00", "resolved_at": None}
    assert store.sla_state(t, now=datetime(2026, 12, 7, 9, 0)) == "On track"
    assert store.sla_state(t, now=datetime(2026, 12, 8, 9, 0)) == "Due soon"
    assert store.sla_state(t, now=datetime(2026, 12, 8, 16, 0)) == "Overdue"
    done = {**t, "status": "Resolved"}
    assert store.sla_state({**done, "resolved_at": "2026-12-08T14:00:00"}) == "Met"
    assert store.sla_state({**done, "resolved_at": "2026-12-09T10:00:00"}) == "Breached"


def test_case_lifecycle_is_audited():
    t = store.create_ticket("E1003", "Insurance", "Please add my newborn to the policy.", subject="Add newborn")
    assert t["status"] == "Open" and t["ticket_id"].startswith("HR-")
    updated = store.update_ticket(
        t["ticket_id"],
        actor="priya.nair",
        role="hr_admin",
        status="Resolved",
        assignee="Priya Nair",
        resolution="Added under the life-event rule (Benefits 1.2).",
    )
    assert updated["status"] == "Resolved" and updated["resolved_at"] and updated["assignee"] == "Priya Nair"
    entry = next(e for e in store.audit_events() if e["target"] == t["ticket_id"])
    assert entry["action"] == "case.update" and "Open -> Resolved" in entry["detail"]
    with pytest.raises(ValueError):
        store.update_ticket(t["ticket_id"], actor="x", role="hr_admin", status="Deleted")


def test_unknown_category_falls_back_to_other():
    assert store.create_ticket("E1002", "Snacks", "Is there free coffee?")["category"] == "Other"


def test_chat_events_and_ratings():
    event_id = store.log_chat("E1002", "employee", "How many sick days?", "Leave", True, ["search_hr_policy"], 2.5)
    store.rate_chat(event_id, 1)
    row = next(e for e in store.chat_events() if e["id"] == event_id)
    assert row["rating"] == 1 and row["answered"] == 1 and row["tools"] == "search_hr_policy"


@pytest.mark.parametrize(
    "texts, topic",
    [
        (("3.2 Sick Leave",), "Leave"),
        (("1.3 Cashless Hospitalisation and Claims",), "Insurance"),
        (("2.4 Approval Workflow", "Benefits_and_Expense_Policy.pdf"), "Expenses"),
        (("2.2 Hybrid and Remote Work Eligibility",), "Remote Work"),
        (("What is the vesting schedule for employee stock options?",), "Pay & Contracts"),
        (("Can I bring my dog to the office?",), "General"),
    ],
)
def test_topics(texts, topic):
    assert topic_for(*texts) == topic


def test_declined_answers_are_detected():
    assert looks_declined("I couldn’t find that in the policy documents.")
    assert not looks_declined("You get 12 days of sick leave (Employee Handbook, 3.2, p. 3).")


def test_recommendations_are_personal():
    asha = recommendations(employee("E1001"), today=date(2026, 12, 8))
    assert asha[0]["title"].startswith("On probation until 05 Jan 2027")
    vikram = [r["title"] for r in recommendations(employee("E1002"), today=date(2026, 12, 8))]
    assert any("1.5 days of annual leave will lapse" in t for t in vikram)
    assert any("Claim within 30 days" in t for t in vikram)
    for r in asha:
        assert r["cite"] and r["ask"].endswith("?")
    assert probation_end(employee("E1001")) == date(2027, 1, 5)


def test_logo_follows_app_name():
    from src.ui.theme import logo_svg

    svg = logo_svg("TCS AI Intelligence")
    assert ">T</text>" in svg and ">TCS</text>" in svg and ">AI INTELLIGENCE</text>" in svg
    assert "&lt;b&gt;" in logo_svg("<b> Portal")  # names are escaped
    assert "letter-spacing" not in logo_svg("Acme")  # one-word name: no second line


def test_service_name_is_app_name_slug(monkeypatch):
    from src import observability

    monkeypatch.delenv("OTEL_SERVICE_NAME", raising=False)
    monkeypatch.setattr(observability, "APP_NAME", "TCS AI Intelligence")
    assert observability.service_name() == "tcs-ai-intelligence"
    monkeypatch.setenv("OTEL_SERVICE_NAME", "hr-portal-prod")
    assert observability.service_name() == "hr-portal-prod"

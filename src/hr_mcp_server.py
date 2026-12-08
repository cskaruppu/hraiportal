"""MCP server exposing the mock HR system: leave balances, employee directory and HR cases.

The agent starts this as a subprocess over stdio. To explore it by hand:
    uv run mcp dev src/hr_mcp_server.py

Access control is enforced by the agent, not here: an employee's assistant only gets wrappers of
get_leave_balance / log_hr_inquiry / list_hr_inquiries that are pinned to the signed-in employee
(see src/agent.py). The directory and workforce tools are given to the HR copilot only.
"""

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # so "src" imports work when run as a script

from mcp.server.fastmcp import FastMCP

from src import store

MOCK_DIR = Path(__file__).resolve().parents[1] / "data" / "mock"
EMPLOYEES = MOCK_DIR / "employees.json"
CASE_FIELDS = (
    "ticket_id",
    "employee_id",
    "category",
    "subject",
    "status",
    "priority",
    "assignee",
    "created_at",
    "due_at",
    "resolution",
)

mcp = FastMCP("hr-tools")


def _employees() -> dict:
    return json.loads(EMPLOYEES.read_text(encoding="utf-8"))


def _summary(emp_id: str, rec: dict) -> dict:
    return {
        "employee_id": emp_id,
        "name": rec["name"],
        "title": rec["title"],
        "department": rec["department"],
        "location": rec["location"],
        "on_probation": rec["on_probation"],
    }


@mcp.tool()
def get_leave_balance(employee_id: str) -> dict:
    """Get an employee's remaining leave balance (annual, sick, casual days) and probation status."""
    emp = _employees().get(employee_id.strip().upper())
    if not emp:
        return {"error": f"Employee {employee_id} not found"}
    return {
        "employee_id": employee_id.upper(),
        "name": emp["name"],
        "on_probation": emp["on_probation"],
        "joined": emp["joined"],
        "leave_balance_days": emp["leave_balance"],
        "leave_taken_this_year_days": emp.get("leave_taken_ytd"),
    }


@mcp.tool()
def log_hr_inquiry(employee_id: str, category: str, question: str) -> dict:
    """Log an HR inquiry ticket for the HR team to follow up, e.g. when the policy documents
    don't answer the question or the employee asks to speak to HR.
    category: one of Leave, Insurance, Expenses, Remote Work, Onboarding, Payroll, Other."""
    if employee_id.strip().upper() not in _employees():
        return {"error": f"Employee {employee_id} not found"}
    ticket = store.create_ticket(employee_id, category, question, channel="Assistant")
    return {
        **{k: ticket[k] for k in CASE_FIELDS if k != "resolution"},
        "sla": f"HR responds within {store.SLA_WORKING_DAYS} working days",
    }


@mcp.tool()
def list_hr_inquiries(employee_id: str = "", status: str = "") -> list[dict]:
    """List HR inquiry tickets, newest first (max 25). Filter by employee_id and/or
    status (Open, In Progress, Resolved); leave a filter empty to include everything."""
    tickets = store.list_tickets(employee_id or None, status or None)[:25]
    return [{k: t[k] for k in CASE_FIELDS} | {"sla": store.sla_state(t)} for t in tickets]


@mcp.tool()
def get_employee_profile(employee_id: str) -> dict:
    """HR only: an employee's directory record (role, department, manager, joining date,
    probation, leave balance and leave taken this year)."""
    emps = _employees()
    emp = emps.get(employee_id.strip().upper())
    if not emp:
        return {"error": f"Employee {employee_id} not found"}
    manager = emps.get(emp["manager_id"] or "", {}).get("name")
    return {"employee_id": employee_id.upper(), **emp, "manager_name": manager}


@mcp.tool()
def search_employees(query: str = "", department: str = "", on_probation: bool | None = None) -> list[dict]:
    """HR only: find employees by name, title or ID, optionally filtered by department and
    probation status. Returns at most 25 matches."""
    q, dept = query.strip().lower(), department.strip().lower()
    out = []
    for emp_id, rec in _employees().items():
        if q and q not in f"{emp_id} {rec['name']} {rec['title']}".lower():
            continue
        if dept and dept != rec["department"].lower():
            continue
        if on_probation is not None and rec["on_probation"] != on_probation:
            continue
        out.append(_summary(emp_id, rec))
    return out[:25]


@mcp.tool()
def workforce_summary() -> dict:
    """HR only: headcount by department, people on probation, average remaining annual leave
    and open HR cases by category."""
    emps = _employees()
    open_cases = [t for t in store.list_tickets() if t["status"] != "Resolved"]
    return {
        "headcount": len(emps),
        "headcount_by_department": dict(Counter(r["department"] for r in emps.values()).most_common()),
        "on_probation": [_summary(k, r) for k, r in emps.items() if r["on_probation"]],
        "average_annual_leave_left_days": round(
            sum(r["leave_balance"]["annual"] for r in emps.values()) / max(1, len(emps)), 1
        ),
        "open_cases_by_category": dict(Counter(t["category"] for t in open_cases).most_common()),
        "overdue_cases": sum(store.sla_state(t) == "Overdue" for t in open_cases),
    }


if __name__ == "__main__":
    store.init_db()
    mcp.run()

"""MCP server exposing mock HR system tools (leave balances, HR inquiry tickets).

The agent starts this as a subprocess over stdio. To explore it by hand:
    uv run mcp dev src/hr_mcp_server.py
"""

import json
import uuid
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP

MOCK_DIR = Path(__file__).resolve().parents[1] / "data" / "mock"
EMPLOYEES = MOCK_DIR / "employees.json"
INQUIRIES = MOCK_DIR / "hr_inquiries.json"

mcp = FastMCP("hr-tools")


def _employees() -> dict:
    return json.loads(EMPLOYEES.read_text(encoding="utf-8"))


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
        "leave_balance_days": emp["leave_balance"],
    }


@mcp.tool()
def log_hr_inquiry(employee_id: str, category: str, question: str) -> dict:
    """Log an HR inquiry ticket for the HR team to follow up, e.g. when the policy documents
    don't answer the question or the employee asks to speak to HR.
    category: one of Leave, Insurance, Expenses, Remote Work, Onboarding, Other."""
    tickets = json.loads(INQUIRIES.read_text(encoding="utf-8")) if INQUIRIES.exists() else []
    ticket = {
        "ticket_id": f"HR-{datetime.now():%Y%m%d}-{uuid.uuid4().hex[:4].upper()}",
        "employee_id": employee_id.upper(),
        "category": category,
        "question": question,
        "status": "Open",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "sla": "HR responds within 2 working days",
    }
    tickets.append(ticket)
    INQUIRIES.write_text(json.dumps(tickets, indent=2), encoding="utf-8")
    return ticket


if __name__ == "__main__":
    mcp.run()

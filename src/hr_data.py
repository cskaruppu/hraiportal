"""Read-only access to the mock HRIS (data/mock/employees.json) and the employee recommendations.

Recommendations are rule-based and cite the policy section they come from, so an employee sees
what applies to them (probation, new joiner, leave about to lapse...) without reading every PDF.
"""

import json
from datetime import date, timedelta
from functools import lru_cache

from src.config import MOCK_DIR

ENTITLEMENTS = {"annual": 18, "sick": 12, "casual": 6}  # days per calendar year (Employee Handbook 3.1-3.3)
CARRY_FORWARD_LIMIT = 10  # Employee Handbook 3.1
PROBATION_MONTHS = 3  # Employee Handbook 3.6


EMPLOYEES_FILE = MOCK_DIR / "employees.json"


@lru_cache(maxsize=4)
def _load(mtime_ns: int) -> dict[str, dict]:
    return json.loads(EMPLOYEES_FILE.read_text(encoding="utf-8"))


def employees() -> dict[str, dict]:
    """The directory, re-read only when the file changes. Treat the result as read-only."""
    return _load(EMPLOYEES_FILE.stat().st_mtime_ns)


def employee(emp_id: str) -> dict | None:
    return employees().get(emp_id.strip().upper())


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue
    raise ValueError(d)


def probation_end(rec: dict) -> date:
    return add_months(date.fromisoformat(rec["joined"]), PROBATION_MONTHS)


def tenure_label(rec: dict, today: date | None = None) -> str:
    today = today or date.today()
    days = (today - date.fromisoformat(rec["joined"])).days
    if days < 60:
        return f"{max(days, 0)} days"
    months = days // 30
    return f"{months} months" if months < 24 else f"{days / 365.25:.1f} years"


def recommendations(rec: dict, today: date | None = None, limit: int = 4) -> list[dict]:
    """Personal, policy-backed suggestions for one employee, most relevant first."""
    today = today or date.today()
    joined = date.fromisoformat(rec["joined"])
    days_in = (today - joined).days
    bal = rec["leave_balance"]
    out: list[dict] = []

    def add(icon, title, body, cite, ask):
        out.append({"icon": icon, "title": title, "body": body, "cite": cite, "ask": ask})

    if rec["on_probation"]:
        add(
            ":material/hourglass_top:",
            f"On probation until {probation_end(rec):%d %b %Y}",
            "You can take at most 3 days of annual leave during probation, and you're expected in the "
            "office at least 4 days a week. Sick leave is available from day one.",
            "Employee Handbook 3.6 · 2.2",
            "How many days of annual leave can I take while on probation?",
        )
    if days_in <= 30:
        add(
            ":material/family_restroom:",
            f"Add insurance dependents by {joined + timedelta(days=30):%d %b}",
            "New joiners have 30 days to add a spouse and children to the group medical cover. After that "
            "you'll have to wait for the April renewal.",
            "Benefits Policy 1.2",
            "How long do I have to add dependents to my insurance after joining?",
        )
    if days_in <= 45:
        add(
            ":material/checklist:",
            "Finish your first-week checklist",
            "Collect your laptop and ID card, complete the security and code of conduct training, and set "
            "up your bank details in the HR portal.",
            "Benefits Policy 3.1",
            "What should I complete in my first week as a new joiner?",
        )
    if bal["annual"] > CARRY_FORWARD_LIMIT and today.month >= 10:
        lapse = bal["annual"] - CARRY_FORWARD_LIMIT
        add(
            ":material/event_busy:",
            f"{lapse:g} days of annual leave will lapse on 31 Dec",
            f"You have {bal['annual']:g} days left and only {CARRY_FORWARD_LIMIT} carry forward to next year. "
            "Plan time off now; planned leave needs 3 working days' notice.",
            "Employee Handbook 3.1 · 3.5",
            "How much unused annual leave can I carry forward to next year?",
        )
    if rec["department"] in ("Sales", "Customer Success"):
        add(
            ":material/receipt_long:",
            "Travelling for work? Claim within 30 days",
            "Submit expense claims within 30 days with itemised receipts above Rs. 500. Hotel limit is "
            "Rs. 6,000 a night in metro cities; meals up to Rs. 1,500 a day.",
            "Benefits Policy 2.2 · 2.3",
            "Within how many days must I submit an expense claim?",
        )
    if bal["casual"] <= 2:
        add(
            ":material/event_note:",
            f"Only {bal['casual']} casual day{'s' if bal['casual'] != 1 else ''} left",
            "Casual leave doesn't carry forward and can't be combined with annual leave for more than "
            "5 consecutive days.",
            "Employee Handbook 3.3",
            "How many casual leave days do employees receive?",
        )
    if bal["sick"] <= 4:
        add(
            ":material/medical_services:",
            f"{bal['sick']} sick days left this year",
            "A medical certificate is needed for more than two consecutive sick days.",
            "Employee Handbook 3.2",
            "When do I need a medical certificate for sick leave?",
        )
    if not rec["on_probation"]:
        add(
            ":material/home_work:",
            "Hybrid work: up to 3 remote days a week",
            "After probation you can work remotely up to three days a week with your manager's approval, "
            "and claim up to Rs. 1,000 a month for internet.",
            "Employee Handbook 2.2 · 2.3",
            "How many remote days per week are allowed after probation?",
        )
    # General tips fill the list for people with nothing specific coming up.
    add(
        ":material/schedule:",
        "Apply for planned leave 3 working days ahead",
        "Planned leave needs manager approval in the HR portal. If you're off sick, tell your manager "
        "before 10:00 that day.",
        "Employee Handbook 3.5",
        "How far in advance must I apply for planned leave?",
    )
    add(
        ":material/health_and_safety:",
        "Your medical cover: Rs. 5,00,000 family floater",
        "Covers you, your spouse and up to two children from your joining date. Parents can be added as "
        "a top-up at your cost.",
        "Benefits Policy 1.1",
        "Can my parents be added to medical insurance?",
    )
    return out[:limit]

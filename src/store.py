"""SQLite store for HR cases, assistant analytics and the audit log (data/hr_portal.db).

The Streamlit app and the MCP tool server (a separate process) share this database. On first use it
is filled with demo history dated relative to today, so the dashboards look alive in a demo.
HR can wipe and re-seed it from the Security & audit page.
"""

import json
import random
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

from src import config
from src.config import MOCK_DIR

CATEGORIES = ["Leave", "Insurance", "Expenses", "Remote Work", "Onboarding", "Payroll", "Other"]
STATUSES = ["Open", "In Progress", "Resolved"]
PRIORITIES = ["Low", "Normal", "High", "Urgent"]
SLA_WORKING_DAYS = 2  # Employee Handbook 1.2: "HR aims to respond within two working days"

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    ticket_id   TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    category    TEXT NOT NULL,
    subject     TEXT NOT NULL,
    question    TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'Open',
    priority    TEXT NOT NULL DEFAULT 'Normal',
    channel     TEXT NOT NULL DEFAULT 'Portal',
    assignee    TEXT,
    created_at  TEXT NOT NULL,
    due_at      TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    resolved_at TEXT,
    resolution  TEXT
);
CREATE INDEX IF NOT EXISTS tickets_employee ON tickets(employee_id);
CREATE TABLE IF NOT EXISTS chat_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    role        TEXT NOT NULL,
    question    TEXT NOT NULL,
    topic       TEXT NOT NULL,
    answered    INTEGER NOT NULL,
    tools       TEXT NOT NULL DEFAULT '',
    seconds     REAL,
    rating      INTEGER
);
CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at  TEXT NOT NULL,
    actor       TEXT NOT NULL,
    role        TEXT,
    action      TEXT NOT NULL,
    target      TEXT,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS audit_actor ON audit_log(actor, action, created_at);
"""


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        with conn:  # commit on success, roll back on error
            yield conn
    finally:
        conn.close()


def init_db(seed: bool = True) -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        empty = conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0
    if seed and empty:
        seed_demo_data()


def add_working_days(start: datetime, days: int) -> datetime:
    d = start
    while days > 0:
        d += timedelta(days=1)
        if d.weekday() < 5:
            days -= 1
    return d


def _employees() -> dict:
    return json.loads((MOCK_DIR / "employees.json").read_text(encoding="utf-8"))


# ---------- tickets (HR cases) ----------


def create_ticket(
    employee_id: str,
    category: str,
    question: str,
    *,
    subject: str | None = None,
    channel: str = "Portal",
    priority: str = "Normal",
    created_at: datetime | None = None,
) -> dict:
    created = created_at or _now()
    category = category if category in CATEGORIES else "Other"
    ticket = {
        "ticket_id": f"HR-{created:%Y%m%d}-{uuid.uuid4().hex[:4].upper()}",
        "employee_id": employee_id.strip().upper(),
        "category": category,
        "subject": (subject or question).strip()[:80],
        "question": question.strip(),
        "status": "Open",
        "priority": priority if priority in PRIORITIES else "Normal",
        "channel": channel,
        "assignee": None,
        "created_at": _iso(created),
        "due_at": _iso(add_working_days(created, SLA_WORKING_DAYS)),
        "updated_at": _iso(created),
        "resolved_at": None,
        "resolution": None,
    }
    with connect() as conn:
        conn.execute(
            f"INSERT INTO tickets ({', '.join(ticket)}) VALUES ({', '.join('?' * len(ticket))})", list(ticket.values())
        )
    return ticket


def list_tickets(employee_id: str | None = None, status: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM tickets WHERE 1=1", []
    if employee_id:
        sql += " AND employee_id = ?"
        args.append(employee_id.strip().upper())
    if status:
        sql += " AND status = ?"
        args.append(status)
    with connect() as conn:
        rows = conn.execute(sql + " ORDER BY created_at DESC", args).fetchall()
    return [dict(r) for r in rows]


def get_ticket(ticket_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
    return dict(row) if row else None


def update_ticket(
    ticket_id: str,
    *,
    actor: str,
    role: str,
    status: str | None = None,
    assignee: str | None = None,
    priority: str | None = None,
    resolution: str | None = None,
) -> dict:
    """Update a case and write what changed to the audit log."""
    before = get_ticket(ticket_id)
    if before is None:
        raise KeyError(ticket_id)
    changes = {
        k: v
        for k, v in {"status": status, "assignee": assignee, "priority": priority, "resolution": resolution}.items()
        if v is not None and v != before[k]
    }
    if status and status not in STATUSES:
        raise ValueError(f"Unknown status {status!r}")
    if not changes:
        return before
    now = _iso(_now())
    changes["updated_at"] = now
    if "status" in changes:
        changes["resolved_at"] = now if status == "Resolved" else None
    with connect() as conn:
        conn.execute(
            f"UPDATE tickets SET {', '.join(f'{k} = ?' for k in changes)} WHERE ticket_id = ?",
            [*changes.values(), ticket_id],
        )
    summary = ", ".join(
        f"{k}: {before[k]} -> {v}" for k, v in changes.items() if k not in ("updated_at", "resolved_at", "resolution")
    )
    if "resolution" in changes:
        summary = (summary + ", " if summary else "") + "resolution note updated"
    audit(actor, role, "case.update", target=ticket_id, detail=summary)
    return get_ticket(ticket_id)


def sla_state(ticket: dict, now: datetime | None = None) -> str:
    """'Met', 'Breached' (resolved late), 'Overdue' (still open past due), 'Due soon' or 'On track'."""
    now = now or _now()
    due = datetime.fromisoformat(ticket["due_at"])
    if ticket["status"] == "Resolved":
        return "Met" if datetime.fromisoformat(ticket["resolved_at"]) <= due else "Breached"
    if now > due:
        return "Overdue"
    return "Due soon" if due - now < timedelta(hours=24) else "On track"


# ---------- assistant analytics ----------


def log_chat(
    employee_id: str,
    role: str,
    question: str,
    topic: str,
    answered: bool,
    tools: list[str],
    seconds: float | None,
    created_at: datetime | None = None,
) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO chat_events (created_at, employee_id, role, question, topic, answered, tools, seconds)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                _iso(created_at or _now()),
                employee_id,
                role,
                question.strip()[:500],
                topic,
                int(answered),
                ",".join(dict.fromkeys(tools)),
                seconds,
            ),
        )
        return cur.lastrowid


def rate_chat(event_id: int, rating: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE chat_events SET rating = ? WHERE id = ?", (rating, event_id))


def chat_events(since: datetime | None = None) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM chat_events WHERE created_at >= ? ORDER BY created_at",
            (_iso(since or datetime(1970, 1, 1)),),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- audit log ----------


def audit(
    actor: str,
    role: str | None,
    action: str,
    *,
    target: str | None = None,
    detail: str | None = None,
    created_at: datetime | None = None,
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log (created_at, actor, role, action, target, detail) VALUES (?, ?, ?, ?, ?, ?)",
            (_iso(created_at or _now()), actor, role, action, target, detail),
        )


def audit_events(limit: int = 500) -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def failed_logins_since(username: str, since: datetime) -> int:
    """Failed sign-ins for this account after `since` and after its last successful sign-in."""
    with connect() as conn:
        last_ok = conn.execute(
            "SELECT MAX(created_at) FROM audit_log WHERE actor = ? AND action = 'login.success'", (username,)
        ).fetchone()[0]
        start = max(_iso(since), last_ok or "")
        return conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE actor = ? AND action = 'login.failed' AND created_at > ?",
            (username, start),
        ).fetchone()[0]


def last_logins() -> dict[str, str]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT actor, MAX(created_at) FROM audit_log WHERE action = 'login.success' GROUP BY actor"
        ).fetchall()
    return {r[0]: r[1] for r in rows}


# ---------- demo data ----------

TICKET_TEMPLATES = {
    "Leave": [
        (
            "Leave balance looks low",
            "My annual leave balance looks 1.5 days lower than I expected. Can HR check my accrual?",
        ),
        (
            "Carry-forward above 10 days",
            "I have 14 days of annual leave left. Will the extra 4 days lapse on 31 December?",
        ),
        (
            "Where to upload sick certificate",
            "I was off sick for 3 days last week. Where do I upload the medical certificate?",
        ),
        (
            "Split paternity leave",
            "My child is due in March. Can I split my 4 weeks of paternity leave into two blocks?",
        ),
    ],
    "Insurance": [
        ("Add spouse after marriage", "I got married last month. How do I add my spouse to the medical insurance?"),
        ("Parents top-up premium", "What is the monthly premium for adding my parents as an insurance top-up?"),
        ("Non-network claim status", "I filed a claim for a non-network hospital three weeks ago. What's the status?"),
        ("Insurance e-card missing", "I haven't received my insurance e-card yet."),
    ],
    "Expenses": [
        (
            "Expense claim after 30 days",
            "I missed the 30-day deadline for a client dinner claim. Can it still be approved?",
        ),
        (
            "Hotel above metro limit",
            "The only hotel available in Mumbai was Rs. 7,200 a night. Is the difference reimbursed?",
        ),
        ("Approved claim not paid", "My approved expense claim wasn't paid with this month's salary."),
    ],
    "Remote Work": [
        ("Fully remote request", "I'm relocating to Kochi. What's the process to request a fully remote arrangement?"),
        (
            "Home office allowance timing",
            "Can I claim the home office allowance for a monitor I bought before my remote approval?",
        ),
        ("Internet reimbursement missing", "My internet reimbursement for last month hasn't come through."),
    ],
    "Onboarding": [
        ("Laptop not issued yet", "I joined on Monday but haven't received my laptop yet."),
        ("Change salary bank account", "I need to change the bank account my salary is paid into."),
        ("Can't open security training", "I can't access the mandatory security training module."),
    ],
    "Payroll": [
        ("Unexpected payslip deduction", "My November payslip shows a deduction I don't recognise."),
        ("Investment proof deadline", "When is the deadline for submitting tax investment proofs?"),
    ],
    "Other": [
        ("Employment verification letter", "I need an employment verification letter for a visa application."),
        ("Ethics helpline contact", "How do I reach the confidential ethics helpline?"),
    ],
}
RESOLUTIONS = {
    "Leave": "Checked the leave ledger with payroll and corrected the balance; confirmed with the employee.",
    "Insurance": "Shared the steps in the HR portal and raised it with the insurer; employee confirmed it's sorted.",
    "Expenses": "Reviewed with Finance against the expense policy and updated the claim; next salary cycle.",
    "Remote Work": "Explained the policy and routed the request to the department head for approval.",
    "Onboarding": "Coordinated with IT/Payroll; the item is now complete.",
    "Payroll": "Payroll explained the line item and shared the supporting document.",
    "Other": "Shared the document/contact the employee needed.",
}
# Questions employees ask that the sample policies don't answer: they show up as knowledge gaps.
GAP_QUESTIONS = [
    "How many days of bereavement leave do we get?",
    "Is there a sabbatical policy for long-serving employees?",
    "Can I work from another country for a month?",
    "What is the notice period if I resign?",
    "Do we get a gym membership reimbursement?",
    "What is the vesting schedule for employee stock options?",
    "Is there a referral bonus for recommending candidates?",
    "Can I bring my dog to the office?",
]


def _office_hours(created: datetime, when: datetime, rng: random.Random) -> datetime:
    """HR works 09:00-19:00: pull a demo timestamp into office hours, never before `created`."""
    if when.hour >= 19:
        when = when.replace(hour=18, minute=rng.randint(0, 45))
    elif when.hour < 9:
        when = when.replace(hour=rng.randint(9, 10), minute=rng.randint(0, 59))
    return max(when, created + timedelta(minutes=20))


def _seed_tickets(rng: random.Random, employees: dict, hr_team: list[str], now: datetime) -> list[dict]:
    # Demo sign-in accounts (E1001-E1005) get the curated history below, not random cases.
    staff = [e for e, r in employees.items() if r["department"] != "People" and int(e[1:]) > 1005]
    # A few fixed cases so the demo employees have history to show.
    plan = [
        ("E1001", "Onboarding", 0, 58, "Resolved"),
        ("E1001", "Insurance", 3, 3, "In Progress"),
        ("E1002", "Expenses", 1, 1, "Open"),
        ("E1002", "Expenses", 0, 21, "Resolved"),
        ("E1003", "Leave", 1, 6, "Resolved"),
    ]
    for _ in range(58):
        cat = rng.choices(CATEGORIES, weights=[26, 18, 20, 10, 8, 10, 8])[0]
        plan.append((rng.choice(staff), cat, rng.randrange(len(TICKET_TEMPLATES[cat])), rng.uniform(0, 75), None))

    tickets = []
    for emp, cat, idx, age_days, status in plan:
        subject, question = TICKET_TEMPLATES[cat][idx]
        created = now - timedelta(days=age_days, hours=rng.randint(0, 6), minutes=rng.randint(0, 59))
        if created.weekday() >= 5:
            created -= timedelta(days=created.weekday() - 4)
        created = created.replace(hour=rng.randint(9, 18), microsecond=0)
        if created > now:
            created = now - timedelta(hours=2)
        created = max(created, datetime.fromisoformat(employees[emp]["joined"]) + timedelta(days=1, hours=10))
        due = add_working_days(created, SLA_WORKING_DAYS)
        if status is None:
            if age_days > 12:
                status = "Resolved"
            elif age_days > 3:
                status = rng.choices(STATUSES, weights=[5, 15, 80])[0]
            else:
                status = rng.choices(STATUSES, weights=[45, 35, 20])[0]
        resolved_at = None
        if status == "Resolved":
            # Most cases close inside the 2-working-day SLA; some run late.
            hours = rng.choice([rng.uniform(2, 40)] * 4 + [rng.uniform(50, 120)])
            resolved_at = min(
                _office_hours(created, created + timedelta(hours=hours), rng), now - timedelta(minutes=30)
            )
        assignee = None if status == "Open" and rng.random() < 0.5 else rng.choice(hr_team)
        if status == "Open":
            updated = created
        else:
            updated = resolved_at or min(_office_hours(created, created + timedelta(hours=rng.randint(1, 8)), rng), now)
        tickets.append(
            {
                "ticket_id": f"HR-{created:%Y%m%d}-{rng.getrandbits(16):04X}",
                "employee_id": emp,
                "category": cat,
                "subject": subject,
                "question": question,
                "status": status,
                "priority": rng.choices(PRIORITIES, weights=[10, 65, 20, 5])[0],
                "channel": rng.choice(["Assistant", "Assistant", "Portal"]),
                "assignee": assignee,
                "created_at": _iso(created),
                "due_at": _iso(due),
                "updated_at": _iso(updated),
                "resolved_at": _iso(resolved_at) if resolved_at else None,
                "resolution": RESOLUTIONS[cat] if status == "Resolved" else None,
            }
        )
    return tickets


def _seed_chats(rng: random.Random, employees: dict, now: datetime) -> list[tuple]:
    from src.insights import topic_for

    golden = json.loads((config.BASE_DIR / "data" / "eval" / "golden_set.json").read_text(encoding="utf-8"))
    answerable = [c for c in golden["cases"] if c["category"] != "out_of_scope"]
    staff = list(employees)
    rows = []
    for day in range(45, -1, -1):
        date = now - timedelta(days=day)
        weekday = date.weekday() < 5
        for _ in range(rng.randint(14, 24) if weekday else rng.randint(1, 4)):
            created = date.replace(hour=rng.randint(9, 19), minute=rng.randint(0, 59), second=0, microsecond=0)
            if created > now:
                continue
            emp = rng.choice(staff)
            if rng.random() < 0.13:
                question = rng.choice(GAP_QUESTIONS)
                topic, answered, tools = topic_for(question), 0, ""
                rating = rng.choices([1, 0, None], weights=[2, 5, 6])[0]
            else:
                case = rng.choice(answerable)
                question = case["question"]
                section = case.get("expected", {}).get("section", "")
                topic, answered = topic_for(section, case.get("expected", {}).get("doc", ""), question), 1
                tools = "search_hr_policy" + (",get_leave_balance" if case["category"] == "personal" else "")
                rating = rng.choices([1, 0, None], weights=[9, 1, 10])[0]
            role = "hr_admin" if employees[emp]["department"] == "People" else "employee"
            rows.append(
                (_iso(created), emp, role, question, topic, answered, tools, round(rng.uniform(2.5, 9.0), 1), rating)
            )
    return rows


def seed_demo_data(now: datetime | None = None) -> None:
    now = now or _now()
    rng = random.Random(42)
    employees = _employees()
    hr_team = [
        r["name"] for r in employees.values() if r["department"] == "People" and r["title"].startswith("HR")
    ] or ["HR Team"]
    tickets = _seed_tickets(rng, employees, hr_team, now)
    chats = _seed_chats(rng, employees, now)
    with connect() as conn:
        cols = list(tickets[0])
        conn.executemany(
            f"INSERT OR REPLACE INTO tickets ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [list(t.values()) for t in tickets],
        )
        conn.executemany(
            "INSERT INTO chat_events (created_at, employee_id, role, question, topic, answered, tools, seconds, rating)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            chats,
        )
    audit("system", None, "demo.seed", detail=f"{len(tickets)} cases, {len(chats)} assistant questions")


def reset_demo_data(actor: str, role: str) -> None:
    """Delete all cases, assistant analytics and the audit log, then re-seed the demo history."""
    with connect() as conn:
        conn.executescript("DELETE FROM tickets; DELETE FROM chat_events; DELETE FROM audit_log;")
    seed_demo_data()
    audit(actor, role, "demo.reset", detail="Demo data reset and re-seeded")

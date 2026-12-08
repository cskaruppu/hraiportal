"""Generate the demo HR directory and sign-in accounts for the fictional Brightpath Technologies.

Run:  uv run python scripts/make_demo_data.py [--as-of 2026-12-08]

Writes:
  data/mock/employees.json  48 employees (mock HRIS snapshot). E1001-E1003 keep the exact values the
                            tests and the golden evaluation set rely on.
  data/mock/users.json      demo sign-in accounts with PBKDF2-hashed passwords (no plain text).

All people are fictional. The generator is deterministic apart from password salts.
"""

import argparse
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.auth import DEMO_PASSWORD, hash_password

MOCK_DIR = Path(__file__).resolve().parents[1] / "data" / "mock"
DOMAIN = "brightpath.example"

# (department, headcount, head title, other titles)
DEPARTMENTS = [
    ("Engineering", 12, "Engineering Manager",
     ["Software Engineer", "Senior Software Engineer", "QA Engineer", "DevOps Engineer"]),
    ("Product", 4, "Head of Product", ["Product Manager", "Product Designer"]),
    ("Sales", 8, "Regional Sales Manager", ["Account Executive", "Sales Development Rep"]),
    ("Customer Success", 6, "Customer Success Lead", ["Customer Success Manager", "Support Specialist"]),
    ("Marketing", 5, "Marketing Manager", ["Marketing Specialist", "Content Strategist"]),
    ("Finance", 5, "Finance Manager", ["Financial Analyst", "Accountant"]),
    ("People", 4, "Head of People", ["HR Business Partner", "HR Operations Specialist", "Talent Acquisition Partner"]),
    ("Operations", 4, "Operations Lead", ["IT Administrator", "Office Manager"]),
]
LOCATIONS = ["Bengaluru", "Bengaluru", "Bengaluru", "Pune", "Hyderabad", "Chennai"]

FIRST = ["Aarav", "Diya", "Kabir", "Ananya", "Rohan", "Ishita", "Arjun", "Kavya", "Nikhil", "Sneha", "Aditya",
         "Pooja", "Siddharth", "Neha", "Karthik", "Riya", "Varun", "Tanvi", "Harsh", "Lakshmi", "Manish", "Divya",
         "Rajesh", "Swati", "Amit", "Nandini", "Suresh", "Farah", "Imran", "Gayatri", "Deepak", "Shreya", "Naveen",
         "Anjali", "Tarun", "Bhavna", "Pranav", "Zoya", "Gaurav", "Sanya", "Vivek", "Mitali", "Joseph", "Leela"]
LAST = ["Sharma", "Patel", "Reddy", "Nair", "Gupta", "Kulkarni", "Menon", "Das", "Joshi", "Pillai", "Bose",
        "Chatterjee", "Verma", "Kapoor", "Rao", "Mehta", "Banerjee", "Krishnan", "Singh", "Desai", "Fernandes",
        "Hegde", "Agarwal", "Thomas", "Mishra", "Saxena", "Khan", "Srinivasan"]

# Fixed records. E1001-E1003 are used by tests and data/eval/golden_set.json: keep their values.
FIXED = {
    "E1001": {"name": "Asha Rao", "department": "Engineering", "title": "Software Engineer", "location": "Bengaluru",
              "joined": "2026-10-05", "on_probation": True,
              "leave_balance": {"annual": 3.0, "sick": 12, "casual": 6},
              "leave_taken_ytd": {"annual": 0.0, "sick": 0, "casual": 0}},
    "E1002": {"name": "Vikram Shah", "department": "Sales", "title": "Account Executive", "location": "Pune",
              "joined": "2025-03-17", "on_probation": False,
              "leave_balance": {"annual": 11.5, "sick": 8, "casual": 2},
              "leave_taken_ytd": {"annual": 9.0, "sick": 4, "casual": 4}},
    "E1003": {"name": "Meera Iyer", "department": "Finance", "title": "Financial Analyst", "location": "Bengaluru",
              "joined": "2024-07-01", "on_probation": False,
              "leave_balance": {"annual": 16.0, "sick": 10, "casual": 4},
              "leave_taken_ytd": {"annual": 8.0, "sick": 2, "casual": 2}},
    "E1004": {"name": "Priya Nair", "department": "People", "title": "HR Business Partner", "location": "Bengaluru",
              "joined": "2022-01-10", "on_probation": False,
              "leave_balance": {"annual": 12.0, "sick": 11, "casual": 3},
              "leave_taken_ytd": {"annual": 14.0, "sick": 1, "casual": 3}},
    "E1005": {"name": "Rahul Menon", "department": "People", "title": "HR Operations Specialist",
              "location": "Bengaluru", "joined": "2023-06-05", "on_probation": False,
              "leave_balance": {"annual": 9.5, "sick": 9, "casual": 1},
              "leave_taken_ytd": {"annual": 15.5, "sick": 3, "casual": 5}},
}

# Demo sign-in accounts: username -> (employee_id, role)
ACCOUNTS = {
    "asha.rao": ("E1001", "employee"),
    "vikram.shah": ("E1002", "employee"),
    "meera.iyer": ("E1003", "employee"),
    "priya.nair": ("E1004", "hr_admin"),
    "rahul.menon": ("E1005", "hr_admin"),
    "farah.sharma": ("E1045", "auditor"),
}


def months_between(start: date, end: date) -> int:
    return max(0, (end.year - start.year) * 12 + end.month - start.month - (end.day < start.day))


def leave_for(rng: random.Random, joined: date, as_of: date, on_probation: bool) -> tuple[dict, dict]:
    if joined.year == as_of.year:
        accrued = 1.5 * months_between(joined, as_of)
        cap = min(accrued, 3.0) if on_probation else accrued
        annual_taken = rng.choice([x / 2 for x in range(int(cap * 2) + 1)])
        annual = accrued - annual_taken
    else:
        annual_taken = rng.choice([x / 2 for x in range(4, 33)])
        carry = rng.choice([0, 2, 4, 5, 6, 8, 10])
        annual = max(0.0, carry + 18 - annual_taken)
    sick_taken, casual_taken = rng.randint(0, 9), rng.randint(0, 6)
    return (
        {"annual": round(annual, 1), "sick": 12 - sick_taken, "casual": 6 - casual_taken},
        {"annual": round(annual_taken, 1), "sick": sick_taken, "casual": casual_taken},
    )


def build_employees(as_of: date) -> dict:
    rng = random.Random(2026)
    used_names = {v["name"] for v in FIXED.values()}
    slots: list[tuple[str, str]] = []  # (department, title) for every generated person, head first
    for dept, count, head, titles in DEPARTMENTS:
        fixed_here = [v for v in FIXED.values() if v["department"] == dept]
        slots.append((dept, head))
        slots += [(dept, rng.choice(titles)) for _ in range(count - 1 - len(fixed_here))]

    employees: dict[str, dict] = {}
    heads: dict[str, str] = {}
    next_id = 1006
    for dept, title in slots:
        emp_id = f"E{next_id}"
        next_id += 1
        while (name := f"{rng.choice(FIRST)} {rng.choice(LAST)}") in used_names:
            pass
        used_names.add(name)
        is_head = dept not in heads
        if is_head:
            heads[dept] = emp_id
            joined = date(2019, 1, 7) + timedelta(days=rng.randint(0, 3 * 365))
        elif rng.random() < 0.12:  # a few recent joiners, so probation and onboarding show up
            joined = as_of - timedelta(days=rng.randint(10, 85))
        else:
            joined = date(2019, 6, 1) + timedelta(days=rng.randint(0, (as_of - date(2019, 6, 1)).days - 100))
        on_probation = joined + timedelta(days=91) > as_of
        balance, taken = leave_for(rng, joined, as_of, on_probation)
        employees[emp_id] = {
            "name": name, "department": dept, "title": title, "location": rng.choice(LOCATIONS),
            "joined": joined.isoformat(), "on_probation": on_probation,
            "leave_balance": balance, "leave_taken_ytd": taken,
        }

    for emp_id, rec in FIXED.items():
        employees[emp_id] = dict(rec)
    for emp_id, rec in employees.items():
        first, last = rec["name"].lower().split(" ", 1)
        rec["email"] = f"{first}.{last.replace(' ', '')}@{DOMAIN}"
        rec["employment_type"] = "Full-time"
        head = heads[rec["department"]]
        rec["manager_id"] = None if head == emp_id else head
    # Stable key order: E1001, E1002, ...
    order = ["name", "email", "title", "department", "location", "manager_id", "employment_type", "joined",
             "on_probation", "leave_balance", "leave_taken_ytd"]
    return {k: {f: employees[k][f] for f in order} for k in sorted(employees, key=lambda e: int(e[1:]))}


def build_users(employees: dict) -> dict:
    return {
        username: {
            "employee_id": emp_id,
            "name": employees[emp_id]["name"],
            "email": employees[emp_id]["email"],
            "role": role,
            "password_hash": hash_password(DEMO_PASSWORD),
        }
        for username, (emp_id, role) in ACCOUNTS.items()
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 8),
                    help="snapshot date used for tenure, probation and leave accrual")
    args = ap.parse_args()
    employees = build_employees(args.as_of)
    MOCK_DIR.mkdir(parents=True, exist_ok=True)
    (MOCK_DIR / "employees.json").write_text(json.dumps(employees, indent=2) + "\n", encoding="utf-8")
    (MOCK_DIR / "users.json").write_text(json.dumps(build_users(employees), indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {len(employees)} employees and {len(ACCOUNTS)} demo accounts to {MOCK_DIR}")


if __name__ == "__main__":
    main()

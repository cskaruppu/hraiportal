"""Sign-in and role-based access control (RBAC) for the HR portal.

- Passwords are stored only as salted PBKDF2-SHA256 hashes (data/mock/users.json).
- Every sign-in attempt is written to the audit log; 5 failures in 15 minutes lock the account.
- Roles map to permissions; pages, data queries and AI tools all check permissions, not role names.

For production, replace the demo accounts with your identity provider (Streamlit's st.login supports
OpenID Connect, e.g. Microsoft Entra ID, Okta or Google) and map its groups to the roles below.
"""

import base64
import hashlib
import hmac
import json
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from src.config import MOCK_DIR

USERS_FILE = MOCK_DIR / "users.json"
DEMO_PASSWORD = "Demo@123"  # noqa: S105 - shared by every demo account and shown on the sign-in page
PBKDF2_ITERATIONS = 600_000  # OWASP 2023+ recommendation for PBKDF2-SHA256
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15
SESSION_TIMEOUT_MINUTES = 30

PERMISSIONS: dict[str, str] = {
    "self.view": "View own profile, leave balances and recommendations",
    "assistant.self": "Ask the HR assistant about policies and own leave and requests",
    "requests.own": "Raise and track own HR requests",
    "policies.read": "Read and search policy documents",
    "hr.dashboard": "View workforce and HR service dashboards",
    "employees.read_all": "View any employee's record and leave",
    "cases.manage": "View, assign and resolve all HR cases",
    "assistant.hr": "HR copilot: look up any employee, all cases and workforce figures",
    "analytics.ai": "View assistant usage, knowledge gaps and answer quality",
    "policies.manage": "Upload, remove and re-index policy documents",
    "audit.read": "View the audit log, accounts and access matrix",
    "observability.read": "View AI traces, latency, token usage and guardrail events",
    "demo.reset": "Reset the demo data",
}

SELF_SERVICE = {"self.view", "assistant.self", "requests.own", "policies.read"}
ROLES: dict[str, dict] = {
    "employee": {"label": "Employee", "permissions": SELF_SERVICE},
    "hr_admin": {"label": "HR Admin", "permissions": set(PERMISSIONS)},
    # Read-only oversight (security / compliance / internal audit): no employee records, cases or copilot.
    "auditor": {"label": "Auditor", "permissions": SELF_SERVICE | {"audit.read", "observability.read"}},
}


@dataclass(frozen=True)
class User:
    username: str
    name: str
    email: str
    role: str
    employee_id: str

    @property
    def role_label(self) -> str:
        return ROLES[self.role]["label"]

    @property
    def initials(self) -> str:
        return "".join(p[0] for p in self.name.split()[:2]).upper()


def can(user: User | None, permission: str) -> bool:
    if permission not in PERMISSIONS:
        raise KeyError(f"Unknown permission {permission!r}")
    return user is not None and permission in ROLES.get(user.role, {}).get("permissions", set())


# ---------- passwords ----------


def hash_password(password: str, *, salt: bytes | None = None, iterations: int = PBKDF2_ITERATIONS) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, iterations, salt_b64, hash_b64 = stored.split("$")
    except ValueError:
        return False
    if algo != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt_b64), int(iterations))
    return hmac.compare_digest(digest, base64.b64decode(hash_b64))


@lru_cache(maxsize=1)
def _dummy_hash() -> str:
    """Verified when the username doesn't exist, so a wrong username takes as long as a wrong password."""
    return hash_password("not-a-real-password", salt=b"\0" * 16)


# ---------- accounts ----------


def load_accounts() -> dict[str, dict]:
    return json.loads(USERS_FILE.read_text(encoding="utf-8"))


def _to_user(username: str, rec: dict) -> User:
    return User(
        username=username, name=rec["name"], email=rec["email"], role=rec["role"], employee_id=rec["employee_id"]
    )


def find_account(identifier: str) -> tuple[str, dict] | None:
    """Look up by username or email, case-insensitively."""
    ident = identifier.strip().lower()
    for username, rec in load_accounts().items():
        if ident in (username, rec["email"].lower()):
            return username, rec
    return None


def get_user(username: str) -> User | None:
    rec = load_accounts().get(username)
    return _to_user(username, rec) if rec else None


def authenticate(identifier: str, password: str, *, now: datetime | None = None) -> tuple[User | None, str]:
    """Check credentials. Returns (user, "") on success, or (None, message safe to show) on failure."""
    from src import store

    now = now or datetime.now()
    found = find_account(identifier) if identifier.strip() else None
    actor = found[0] if found else (identifier.strip().lower()[:64] or "anonymous")

    if found and store.failed_logins_since(actor, now - timedelta(minutes=LOCKOUT_MINUTES)) >= MAX_FAILED_LOGINS:
        store.audit(actor, None, "login.locked", detail="Sign-in refused: account temporarily locked")
        return None, f"Too many failed attempts. This account is locked for {LOCKOUT_MINUTES} minutes."

    ok = verify_password(password, found[1]["password_hash"] if found else _dummy_hash()) and found is not None
    if not ok:
        store.audit(actor, None, "login.failed", detail="Incorrect username or password")
        return None, "Incorrect username or password."

    user = _to_user(*found)
    store.audit(user.username, user.role, "login.success")
    return user, ""

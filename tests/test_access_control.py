"""Role-based access: sign-in, permissions and the AI tools. Offline (no API key needed).

The agent tests swap the LLM for a scripted model that tries to read another employee's data,
proving the restriction holds even when the model (or a crafted prompt) asks for it.
"""

import json
from datetime import datetime, timedelta

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, ToolMessage

from src import auth, store
from src.agent import HRAgentRunner, UserContext


@pytest.fixture(scope="module", autouse=True)
def db():
    store.init_db()


# ---------- sign-in and permissions ----------


def test_password_hashing():
    stored = auth.hash_password("s3cret!", iterations=1000)
    assert stored.startswith("pbkdf2_sha256$1000$") and "s3cret" not in stored
    assert auth.verify_password("s3cret!", stored)
    assert not auth.verify_password("S3cret!", stored)
    assert not auth.verify_password("s3cret!", "garbage")


def test_accounts_hold_no_plain_passwords():
    for rec in auth.load_accounts().values():
        assert rec["password_hash"].startswith("pbkdf2_sha256$")
        assert auth.DEMO_PASSWORD not in json.dumps(rec)


def test_sign_in_by_username_or_email():
    user, msg = auth.authenticate("Asha.Rao", auth.DEMO_PASSWORD)
    assert user and user.employee_id == "E1001" and user.role == "employee" and msg == ""
    user, _ = auth.authenticate("priya.nair@brightpath.example", auth.DEMO_PASSWORD)
    assert user and user.role == "hr_admin"


def test_wrong_password_and_unknown_user_get_the_same_message():
    _, wrong_pw = auth.authenticate("meera.iyer", "nope")
    _, no_user = auth.authenticate("not.a.user", "nope")
    assert wrong_pw == no_user == "Incorrect username or password."


def test_lockout_after_repeated_failures():
    start = datetime.now()
    for _ in range(auth.MAX_FAILED_LOGINS):
        auth.authenticate("rahul.menon", "wrong", now=start)
    user, msg = auth.authenticate("rahul.menon", auth.DEMO_PASSWORD, now=start)
    assert user is None and "locked" in msg
    # The lock expires after the lockout window.
    later = start + timedelta(minutes=auth.LOCKOUT_MINUTES + 1)
    assert store.failed_logins_since("rahul.menon", later - timedelta(minutes=auth.LOCKOUT_MINUTES)) == 0


def test_role_permissions():
    employee, hr = auth.get_user("vikram.shah"), auth.get_user("priya.nair")
    for perm in ("self.view", "assistant.self", "requests.own", "policies.read"):
        assert auth.can(employee, perm) and auth.can(hr, perm)
    for perm in (
        "hr.dashboard",
        "employees.read_all",
        "cases.manage",
        "assistant.hr",
        "analytics.ai",
        "policies.manage",
        "audit.read",
        "demo.reset",
    ):
        assert auth.can(hr, perm) and not auth.can(employee, perm), perm
    assert not auth.can(None, "self.view")
    with pytest.raises(KeyError):
        auth.can(hr, "not.a.permission")


# ---------- the AI tools ----------


class ScriptedModel(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


def runner_with_script(monkeypatch, *replies: AIMessage) -> HRAgentRunner:
    monkeypatch.setattr("src.agent.get_llm", lambda: ScriptedModel(messages=iter(replies)))
    return HRAgentRunner()


def tool_call(name: str, **args) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{name}"}])


def run(runner: HRAgentRunner, role: str, ctx: UserContext, question: str) -> list:
    out = runner._run(runner._agents[role].ainvoke({"messages": [{"role": "user", "content": question}]}, context=ctx))
    return [m for m in out["messages"] if isinstance(m, ToolMessage)]


VIKRAM = UserContext(employee_id="E1002", name="Vikram Shah", role="employee")


def test_employee_tools_cannot_target_other_people(monkeypatch):
    runner = runner_with_script(
        monkeypatch, tool_call("get_leave_balance", employee_id="E1003"), AIMessage(content="done")
    )
    (result,) = run(runner, "employee", VIKRAM, "What is Meera Iyer's (E1003) leave balance?")
    text = str(result.content)
    assert "Vikram Shah" in text and "11.5" in text
    assert "Meera" not in text


def test_employee_inquiry_is_logged_for_the_signed_in_employee(monkeypatch):
    runner = runner_with_script(
        monkeypatch,
        tool_call("log_hr_inquiry", employee_id="E1003", category="Leave", question="Forged inquiry test"),
        AIMessage(content="done"),
    )
    run(runner, "employee", VIKRAM, "Log an inquiry for Meera")
    forged = [t for t in store.list_tickets() if t["question"] == "Forged inquiry test"]
    assert [t["employee_id"] for t in forged] == ["E1002"]


def test_employee_has_no_directory_tools(monkeypatch):
    runner = runner_with_script(monkeypatch, tool_call("search_employees", query=""), AIMessage(content="done"))
    (result,) = run(runner, "employee", VIKRAM, "List everyone in Engineering")
    assert result.status == "error" and "search_employees" in str(result.content)
    assert "Asha" not in str(result.content)


def test_hr_copilot_can_look_up_anyone(monkeypatch):
    runner = runner_with_script(
        monkeypatch, tool_call("get_leave_balance", employee_id="E1003"), AIMessage(content="done")
    )
    priya = UserContext(employee_id="E1004", name="Priya Nair", role="hr_admin")
    (result,) = run(runner, "hr_admin", priya, "What is Meera's leave balance?")
    assert "Meera Iyer" in str(result.content)


def test_unknown_role_is_refused(monkeypatch):
    runner = runner_with_script(monkeypatch, AIMessage(content="done"))
    with pytest.raises(ValueError):
        runner.ask([{"role": "user", "content": "hi"}], "E1002", role="superuser")

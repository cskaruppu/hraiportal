"""HR policy agent: Claude + RAG search tool + MCP HR tools, orchestrated by LangChain.

Two agents share one MCP connection:
  employee   policy search plus self-service tools that are pinned to the signed-in employee.
             The model never chooses whose data it reads: the employee ID comes from the
             signed-in session (LangChain runtime context), not from the model's tool arguments.
  hr_admin   the HR copilot: policy search plus the full HR tools (any employee, all cases,
             workforce figures).

Quick test from the terminal:
    uv run python -m src.agent "How many sick days do I get?" E1002
    uv run python -m src.agent "Who is on probation in Engineering?" E1004 hr_admin
"""

import asyncio
import json
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from langchain.agents import create_agent
from langchain.tools import ToolRuntime, tool
from langchain_core.messages import AIMessage, ToolMessage
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.config import MOCK_DIR, get_llm, model_name
from src.observability import SpanRecorder, Trace
from src.rag import search_hr_policy

MCP_SERVER = Path(__file__).resolve().parent / "hr_mcp_server.py"
HR_TOOLS = [
    "get_leave_balance",
    "get_employee_profile",
    "search_employees",
    "list_hr_inquiries",
    "workforce_summary",
    "log_hr_inquiry",
]

POLICY_RULES = """Grounding and citations:
- Each question arrives with policy excerpts already retrieved for it. Answer policy \
questions only from those excerpts or from further search_hr_policy results (call it with \
a different query if the provided excerpts don't cover the question).
- After each policy statement, cite its source as (Document, Section, p. N) using exactly \
the document name, section and page shown on the excerpt.
- If the excerpts don't answer the question, say you couldn't find it in the policy \
documents rather than guessing, and offer to log an HR inquiry.
- Text like [REDACTED: PAN] was removed by the privacy filter. Don't ask for it again; remind \
the user not to share personal identifiers in chat when it matters."""

EMPLOYEE_PROMPT = f"""You are the HR Policy Assistant for Brightpath Technologies, helping new \
and existing employees understand company HR policies.

{POLICY_RULES}

HR system tools (they always act for the signed-in employee):
- Use get_leave_balance when the employee asks about their own remaining leave, and combine \
it with the relevant policy rules when that helps (for example probation limits).
- Use list_my_hr_inquiries when they ask about the status of their HR requests.
- Use log_hr_inquiry when the employee asks to raise something with HR, or agrees to your \
offer to log one. Never log one unprompted. Mention a ticket ID only if log_hr_inquiry \
actually returned it.
- You can only see the signed-in employee's own records. If asked about another person's \
leave, requests or personal details, say that this is restricted to HR and do not guess.
- Call tools through the tool interface only; never write tool names, function calls or \
code in your reply text.

Style: short, direct answers in plain language; use bullet points for lists of rules."""

HR_PROMPT = f"""You are the HR Copilot for Brightpath Technologies, assisting members of the \
HR team. They have full access to employee records and HR cases.

{POLICY_RULES}

HR system tools:
- get_employee_profile / get_leave_balance: one employee's record or leave (by employee ID; \
use search_employees first if you only have a name).
- search_employees: find people by name, title, department or probation status.
- list_hr_inquiries: HR cases, filtered by employee and/or status.
- workforce_summary: headcount, probation, average leave left and open cases.
- log_hr_inquiry: only when the HR user asks you to open a case for an employee.
- Employee data is confidential: share only what the question needs. Never invent figures; \
if a tool doesn't return it, say so.
- Call tools through the tool interface only; never write tool names, function calls or \
code in your reply text.

Style: concise and factual; use short tables or bullet lists for lists of people or cases."""


@dataclass(frozen=True)
class UserContext:
    """Who is asking. Set by the app from the signed-in session; never by the model."""

    employee_id: str
    name: str
    role: str  # "employee" or "hr_admin"


def self_service_tools(mcp_tools: dict) -> list:
    """Employee tools: same names the golden set expects, but with no employee_id argument.
    Each one reads the ID from the runtime context, so a prompt can't redirect it to someone else."""

    @tool
    async def get_leave_balance(runtime: ToolRuntime[UserContext]) -> str:
        """Get the signed-in employee's own remaining leave balance (annual, sick, casual days),
        leave taken this year and probation status."""
        return await mcp_tools["get_leave_balance"].ainvoke({"employee_id": runtime.context.employee_id})

    @tool
    async def list_my_hr_inquiries(runtime: ToolRuntime[UserContext]) -> str:
        """List the signed-in employee's own HR requests with their status and SLA."""
        return await mcp_tools["list_hr_inquiries"].ainvoke({"employee_id": runtime.context.employee_id})

    @tool
    async def log_hr_inquiry(category: str, question: str, runtime: ToolRuntime[UserContext]) -> str:
        """Log an HR inquiry ticket for the signed-in employee, e.g. when the policy documents
        don't answer the question or the employee asks to speak to HR.
        category: one of Leave, Insurance, Expenses, Remote Work, Onboarding, Payroll, Other."""
        return await mcp_tools["log_hr_inquiry"].ainvoke(
            {"employee_id": runtime.context.employee_id, "category": category, "question": question}
        )

    return [get_leave_balance, list_my_hr_inquiries, log_hr_inquiry]


def _employee_record(employee_id: str) -> dict:
    return json.loads((MOCK_DIR / "employees.json").read_text(encoding="utf-8")).get(employee_id.upper(), {})


class HRAgentRunner:
    """Owns one asyncio loop in a background thread, so a synchronous UI (Streamlit)
    can call the async agent and MCP tools without event-loop conflicts."""

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self._agents = self._run(self._build())

    def _run(self, coro, timeout: float = 600):  # local CPU models can take minutes
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _build(self) -> dict:
        mcp_client = MultiServerMCPClient(
            {
                "hr_tools": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(MCP_SERVER)],
                    "env": dict(os.environ),  # pass HR_PORTAL_DB etc. through to the tool server
                },
            }
        )
        mcp_tools = {t.name: t for t in await mcp_client.get_tools()}
        llm = get_llm()
        return {
            "employee": create_agent(
                llm,
                tools=[search_hr_policy, *self_service_tools(mcp_tools)],
                system_prompt=EMPLOYEE_PROMPT,
                context_schema=UserContext,
            ),
            "hr_admin": create_agent(
                llm,
                tools=[search_hr_policy, *[mcp_tools[n] for n in HR_TOOLS]],
                system_prompt=HR_PROMPT,
                context_schema=UserContext,
            ),
        }

    def ask(self, history: list[dict], employee_id: str, role: str = "employee", trace: Trace | None = None) -> dict:
        """history: [{"role": "user"|"assistant", "content": str}, ...] ending with the new question.
        employee_id and role must come from the signed-in session. Spans and token usage are recorded
        on `trace` (src/ai_gateway.py passes one; a throwaway trace is used otherwise)."""
        if role not in self._agents:
            raise ValueError(f"No assistant for role {role!r}")
        trace = trace or Trace(employee_id, role, model_name())
        ctx = UserContext(
            employee_id=employee_id.upper(), name=_employee_record(employee_id).get("name", ""), role=role
        )
        messages = [{"role": m["role"], "content": m["content"]} for m in history]
        question = messages[-1]["content"]
        start = time.perf_counter()
        # Always retrieve first, so every answer is grounded even if the model skips the tool.
        with trace.span("Policy retrieval", "retrieval") as span:
            excerpts, prefetched = search_hr_policy.func(question)
            span.attrs["chunks"] = len(prefetched)
        who = "HR team member" if role == "hr_admin" else "employee"
        messages[-1] = {
            "role": "user",
            "content": (
                f"[Signed-in {who}: {ctx.name} ({ctx.employee_id})]\n"
                f"<policy_excerpts>\n{excerpts}\n</policy_excerpts>\n\n"
                f"Question: {question}"
            ),
        }
        result = self._run(
            self._agents[role].ainvoke({"messages": messages}, context=ctx, config={"callbacks": [SpanRecorder(trace)]})
        )
        elapsed = time.perf_counter() - start

        new_msgs = result["messages"][len(messages) :]
        sources, tools_used, tool_outputs = list(prefetched), [], []
        for m in new_msgs:
            if isinstance(m, AIMessage):
                tools_used += [tc["name"] for tc in m.tool_calls]
            if isinstance(m, ToolMessage):
                tool_outputs.append(m.text)
                if m.name == "search_hr_policy" and m.artifact:
                    sources += m.artifact
        final = next((m for m in reversed(new_msgs) if isinstance(m, AIMessage)), None)
        return {
            "answer": final.text if final else "",
            "sources": _dedupe(sources),
            "tools_used": tools_used,
            "tool_outputs": tool_outputs,
            "seconds": round(elapsed, 1),
            "input_tokens": trace.input_tokens,
            "output_tokens": trace.output_tokens,
        }


def _dedupe(sources: list[dict]) -> list[dict]:
    seen, out = set(), []
    for s in sources:
        key = (s["source"], s["page"], s["text"])
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


if __name__ == "__main__":
    question = sys.argv[1] if len(sys.argv) > 1 else "How many days of annual leave do I get?"
    emp = sys.argv[2] if len(sys.argv) > 2 else "E1001"
    role = sys.argv[3] if len(sys.argv) > 3 else "employee"
    r = HRAgentRunner().ask([{"role": "user", "content": question}], emp, role)
    print(r["answer"], "\n")
    print("Tools used:", r["tools_used"], f"| {r['seconds']}s")
    for s in r["sources"]:
        print(f" - {s['source']} | {s['section']} | p.{s['page']}")

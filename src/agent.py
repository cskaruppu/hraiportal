"""HR policy agent: Claude + RAG search tool + MCP HR tools, orchestrated by LangChain.

Quick test from the terminal:
    uv run python -m src.agent "How many sick days do I get?" E1002
"""

import asyncio
import sys
import threading
import time
from pathlib import Path

from langchain.agents import create_agent
from langchain_core.messages import AIMessage, ToolMessage
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.config import get_llm
from src.rag import search_hr_policy

MCP_SERVER = Path(__file__).resolve().parent / "hr_mcp_server.py"

SYSTEM_PROMPT = """You are the HR Policy Assistant for Brightpath Technologies, helping new \
and existing employees understand company HR policies.

Grounding and citations:
- Each question arrives with policy excerpts already retrieved for it. Answer policy \
questions only from those excerpts or from further search_hr_policy results (call it with \
a different query if the provided excerpts don't cover the question).
- After each policy statement, cite its source as (Document, Section, p. N) using exactly \
the document name, section and page shown on the excerpt.
- If the excerpts don't answer the question, say you couldn't find it in the policy \
documents rather than guessing, and offer to log an HR inquiry.

HR system tools:
- Use get_leave_balance when the employee asks about their own remaining leave, and combine \
it with the relevant policy rules when that helps (for example probation limits).
- Use log_hr_inquiry when the employee asks to raise something with HR, or agrees to your \
offer to log one. Never log one unprompted. Mention a ticket ID only if log_hr_inquiry \
actually returned it.
- Call tools through the tool interface only; never write tool names, function calls or \
code in your reply text.

Style: short, direct answers in plain language; use bullet points for lists of rules."""


class HRAgentRunner:
    """Owns one asyncio loop in a background thread, so a synchronous UI (Streamlit)
    can call the async agent and MCP tools without event-loop conflicts."""

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, daemon=True).start()
        self._agent = self._run(self._build())

    def _run(self, coro, timeout: float = 600):  # local CPU models can take minutes
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    async def _build(self):
        mcp_client = MultiServerMCPClient(
            {
                "hr_tools": {"transport": "stdio", "command": sys.executable, "args": [str(MCP_SERVER)]},
            }
        )
        mcp_tools = await mcp_client.get_tools()
        return create_agent(get_llm(), tools=[search_hr_policy, *mcp_tools], system_prompt=SYSTEM_PROMPT)

    def ask(self, history: list[dict], employee_id: str) -> dict:
        """history: [{"role": "user"|"assistant", "content": str}, ...] ending with the new question."""
        messages = [{"role": m["role"], "content": m["content"]} for m in history]
        question = messages[-1]["content"]
        start = time.perf_counter()
        # Always retrieve first, so every answer is grounded even if the model skips the tool.
        excerpts, prefetched = search_hr_policy.func(question)
        messages[-1] = {
            "role": "user",
            "content": (
                f"[Signed-in employee ID: {employee_id}]\n"
                f"<policy_excerpts>\n{excerpts}\n</policy_excerpts>\n\n"
                f"Question: {question}"
            ),
        }
        result = self._run(self._agent.ainvoke({"messages": messages}))
        elapsed = time.perf_counter() - start

        new_msgs = result["messages"][len(messages) :]
        sources, tools_used = list(prefetched), []
        for m in new_msgs:
            if isinstance(m, AIMessage):
                tools_used += [tc["name"] for tc in m.tool_calls]
            if isinstance(m, ToolMessage) and m.name == "search_hr_policy" and m.artifact:
                sources += m.artifact
        final = next((m for m in reversed(new_msgs) if isinstance(m, AIMessage)), None)
        return {
            "answer": final.text if final else "",
            "sources": _dedupe(sources),
            "tools_used": tools_used,
            "seconds": round(elapsed, 1),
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
    r = HRAgentRunner().ask([{"role": "user", "content": question}], emp)
    print(r["answer"], "\n")
    print("Tools used:", r["tools_used"], f"| {r['seconds']}s")
    for s in r["sources"]:
        print(f" - {s['source']} | {s['section']} | p.{s['page']}")

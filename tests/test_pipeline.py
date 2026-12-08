"""Offline tests (no API key needed):  uv run pytest -q"""

import asyncio
import json
import os
import sys

import pytest
from langchain_core.messages import HumanMessage

from src.agent import MCP_SERVER
from src.ingest import build_index, get_vectorstore
from src.rag import retrieve


@pytest.fixture(scope="module", autouse=True)
def index():
    assert build_index() > 0


def test_chunks_carry_page_and_section():
    data = get_vectorstore().get(include=["metadatas"])
    for md in data["metadatas"]:
        assert md["page"] >= 1 and md["section"] and md["source"].endswith(".pdf")


@pytest.mark.parametrize(
    "question, expected_section, expected_doc",
    [
        ("When do I need a medical certificate for sick leave?", "3.2 Sick Leave", "Handbook"),
        ("What is the daily meal limit on business travel?", "2.2 Expense Limits", "Expense"),
        ("Can my parents be added to medical insurance?", "1.1 Coverage", "Expense"),
        ("How many remote days per week are allowed?", "2.2 Hybrid and Remote Work Eligibility", "Handbook"),
    ],
)
def test_retrieval_finds_right_section(question, expected_section, expected_doc):
    top = retrieve(question, k=2)
    assert any(h["section"] == expected_section and expected_doc in h["source"] for h in top), top


def test_mcp_server_tools():
    from langchain_mcp_adapters.client import MultiServerMCPClient

    async def run():
        client = MultiServerMCPClient(
            {"hr": {"transport": "stdio", "command": sys.executable, "args": [str(MCP_SERVER)],
                    "env": dict(os.environ)}}
        )
        tools = {t.name: t for t in await client.get_tools()}
        assert {"get_leave_balance", "log_hr_inquiry", "list_hr_inquiries", "search_employees",
                "get_employee_profile", "workforce_summary"} <= set(tools)
        return await tools["get_leave_balance"].ainvoke({"employee_id": "E1002"})

    out = asyncio.run(run())
    text = out if isinstance(out, str) else json.dumps(out)
    assert "Vikram Shah" in text and "11.5" in text


def test_claude_request_settings(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    # llm_provider() re-reads .env with override, so patch it rather than the env var
    monkeypatch.setattr("src.config.llm_provider", lambda: "anthropic")
    from src.config import get_llm

    payload = get_llm()._get_request_payload([HumanMessage("hi")])
    assert payload["model"] == "claude-opus-5-5"
    assert payload["output_config"]["effort"] == "low"
    assert payload["fallbacks"] == "default"
    assert "temperature" not in payload and "thinking" not in payload

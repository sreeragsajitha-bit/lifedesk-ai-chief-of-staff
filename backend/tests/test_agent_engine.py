"""Tests for the ReAct AgentEngine loop and Ollama structured format client."""

import json
from unittest.mock import patch

import httpx
import pytest

from app.agent.engine import AgentEngine, OllamaChatClient
from app.agent.parser import AGENT_OUTPUT_SCHEMA
from app.agent.prompts import REPROMPT_MESSAGE, build_system_prompt
from app.tools.registry import build_default_registry


class ScriptedChatClient:
    """Deterministic async LLM stub returning scripted responses in sequence."""

    def __init__(self, responses: list[str]) -> None:
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def chat(self, messages, format_schema=None) -> str:
        self.calls.append({"messages": list(messages), "format_schema": format_schema})
        if not self._responses:
            raise AssertionError("ScriptedChatClient ran out of scripted responses")
        return self._responses.pop(0)


async def test_react_loop_user_to_tool_to_final_answer():
    client = ScriptedChatClient(
        [
            '{"action": "tool_call", "tool": "read_emails", "args": {"status": "unread", "limit": 5}}',
            '{"action": "final_answer", "content": "You have 1 urgent email from your landlord."}',
        ]
    )
    engine = AgentEngine(registry=build_default_registry(), chat_client=client)

    def mock_read_emails(args):
        return {
            "emails": [
                {"id": 7, "from_addr": "landlord@example.com", "subject": "Lease Renewal", "status": args.status}
            ]
        }

    result = await engine.run(
        "Check my unread emails",
        custom_handlers={"read_emails": mock_read_emails},
    )

    assert result.stopped_reason == "final_answer"
    assert result.steps == 2
    assert result.content == "You have 1 urgent email from your landlord."
    assert len(result.tool_trace) == 1
    assert result.tool_trace[0].tool == "read_emails"
    assert result.tool_trace[0].requires_approval is False
    assert result.tool_trace[0].result["emails"][0]["id"] == 7
    assert client.calls[0]["format_schema"] == AGENT_OUTPUT_SCHEMA
    assert client.calls[1]["messages"][-1]["role"] == "tool"


async def test_react_loop_rejects_unknown_tool_and_invalid_args():
    client = ScriptedChatClient(
        [
            '{"action": "tool_call", "tool": "execute_shell", "args": {"cmd": "whoami"}}',
            '{"action": "tool_call", "tool": "pay_bill", "args": {"bill_id": 1, "amount_paise": -10}}',
            '{"action": "final_answer", "content": "I could not perform those invalid actions."}',
        ]
    )
    engine = AgentEngine(registry=build_default_registry(), chat_client=client)
    result = await engine.run("Do something unsafe")

    assert result.stopped_reason == "final_answer"
    assert result.steps == 3
    assert "Unknown tool" in result.tool_trace[0].result["error"]
    assert result.tool_trace[0].requires_approval is None
    assert result.tool_trace[1].result["error"] == "Invalid arguments"


async def test_react_loop_gates_sensitive_tools_without_executing():
    executed = False

    def forbidden_handler(_args):
        nonlocal executed
        executed = True
        return {}

    client = ScriptedChatClient(
        [
            '{"action": "tool_call", "tool": "send_email", "args": {"draft_id": 12}}',
            '{"action": "final_answer", "content": "Draft #12 is queued for your approval."}',
        ]
    )
    engine = AgentEngine(registry=build_default_registry(), chat_client=client)
    result = await engine.run(
        "Send draft 12",
        custom_handlers={"send_email": forbidden_handler},
    )

    assert executed is False
    assert result.stopped_reason == "final_answer"
    assert result.tool_trace[0].requires_approval is True
    assert result.tool_trace[0].result["status"] == "pending_approval"


async def test_react_loop_reprompts_once_then_recovers():
    client = ScriptedChatClient(
        [
            "not valid json at all",
            '```json\n{"action": "final_answer", "content": "Recovered after reprompt."}\n```',
        ]
    )
    engine = AgentEngine(registry=build_default_registry(), chat_client=client)
    result = await engine.run("Hello")

    assert result.stopped_reason == "final_answer"
    assert result.steps == 2
    assert result.parse_failures_total == 1
    assert result.content == "Recovered after reprompt."
    assert client.calls[1]["messages"][-1]["content"] == REPROMPT_MESSAGE


async def test_react_loop_aborts_after_two_consecutive_parse_failures():
    client = ScriptedChatClient(
        [
            "First garbled output",
            "Second garbled output",
            '{"action": "final_answer", "content": "Should never be reached"}',
        ]
    )
    engine = AgentEngine(registry=build_default_registry(), chat_client=client)
    result = await engine.run("Hello")

    assert result.stopped_reason == "max_parse_failures"
    assert result.steps == 2
    assert result.parse_failures_total == 2
    assert result.content == "Second garbled output"
    assert len(client.calls) == 2


async def test_react_loop_stops_at_max_steps_8():
    infinite_tool_calls = [
        '{"action": "tool_call", "tool": "get_daily_briefing", "args": {}}'
        for _ in range(10)
    ]
    client = ScriptedChatClient(infinite_tool_calls)
    engine = AgentEngine(registry=build_default_registry(), chat_client=client)
    result = await engine.run("Keep looping")

    assert result.stopped_reason == "max_steps"
    assert result.steps == 8
    assert len(result.tool_trace) == 8


async def test_ollama_chat_client_sends_structured_format_payload():
    captured: dict = {}

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, json=None):
            captured["url"] = url
            captured["json"] = json
            return httpx.Response(
                200,
                json={"message": {"role": "assistant", "content": '{"action": "final_answer", "content": "ok"}'}},
                request=httpx.Request("POST", url),
            )

    with patch("app.agent.engine.AsyncClient", new=_MockClient):
        client = OllamaChatClient()
        content = await client.chat(
            messages=[{"role": "user", "content": "hi"}],
            format_schema=AGENT_OUTPUT_SCHEMA,
        )

    assert captured["url"] == "http://127.0.0.1:11434/api/chat"
    assert captured["json"]["model"] == "qwen3:8b"
    assert captured["json"]["stream"] is False
    assert captured["json"]["format"] == AGENT_OUTPUT_SCHEMA
    assert json.loads(content)["action"] == "final_answer"


def test_system_prompt_contains_allowlisted_tools_and_safety_rules():
    registry = build_default_registry()
    prompt = build_system_prompt(registry=registry, pending_count=2)
    assert "Pending approvals: 2" in prompt
    assert "read_emails" in prompt
    assert "pay_bill" in prompt
    assert "Financial payments are always simulated" in prompt

"""Tests for AgentOutput schema and strict JSON / fenced JSON LLM output parsing."""

import pytest

from app.agent.parser import AGENT_OUTPUT_SCHEMA, OutputParseError, parse_llm_output


def test_agent_output_schema_structure():
    assert AGENT_OUTPUT_SCHEMA["type"] == "object"
    assert set(AGENT_OUTPUT_SCHEMA["properties"].keys()) == {"action", "tool", "args", "content"}
    assert "action" in AGENT_OUTPUT_SCHEMA["required"]


def test_parse_valid_json_tool_call_and_final_answer():
    tool_raw = '{"action": "tool_call", "tool": "read_emails", "args": {"status": "unread"}}'
    parsed_tool = parse_llm_output(tool_raw)
    assert parsed_tool.action == "tool_call"
    assert parsed_tool.tool == "read_emails"
    assert parsed_tool.args == {"status": "unread"}

    no_args_tool = '{"action": "tool_call", "tool": "get_daily_briefing", "args": null}'
    parsed_no_args = parse_llm_output(no_args_tool)
    assert parsed_no_args.args == {}

    final_raw = '{"action": "final_answer", "content": "You have 3 unread emails."}'
    parsed_final = parse_llm_output(final_raw)
    assert parsed_final.action == "final_answer"
    assert parsed_final.content == "You have 3 unread emails."


def test_parse_fenced_json_fallback():
    fenced_json = '```json\n{"action": "tool_call", "tool": "list_bills", "args": {"status": "overdue"}}\n```'
    parsed = parse_llm_output(fenced_json)
    assert parsed.action == "tool_call"
    assert parsed.tool == "list_bills"
    assert parsed.args == {"status": "overdue"}

    fenced_plain = '```\n{"action": "final_answer", "content": "Done!"}\n```'
    parsed_plain = parse_llm_output(fenced_plain)
    assert parsed_plain.action == "final_answer"
    assert parsed_plain.content == "Done!"


@pytest.mark.parametrize(
    "malformed",
    [
        "",
        "   ",
        "Sure, let me check your emails right away.",
        '{"action": "tool_call"',
        '["not", "an", "object"]',
        '{"action": "unknown", "content": "hi"}',
        '{"action": "tool_call"}',
        '{"action": "tool_call", "tool": "   ", "args": {}}',
        '{"action": "tool_call", "tool": "read_emails", "args": "bad"}',
        '{"action": "final_answer", "content": ""}',
        '{"action": "final_answer", "content": "hi", "extra": 1}',
        '```python\n{"action": "final_answer", "content": "hi"}\n```',
    ],
)
def test_parse_malformed_outputs_raise_parse_error(malformed):
    with pytest.raises(OutputParseError):
        parse_llm_output(malformed)

"""Structured AgentOutput envelope schema and strict JSON output parser."""

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError, model_validator


class OutputParseError(ValueError):
    """Raised when an LLM response cannot be parsed into a valid AgentOutput."""

    def __init__(self, message: str, raw_text: str) -> None:
        super().__init__(message)
        self.raw_text = raw_text


class AgentOutput(BaseModel):
    """Structured JSON envelope returned by the LLM on every ReAct step."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["tool_call", "final_answer"]
    tool: str | None = None
    args: dict[str, Any] | None = None
    content: str | None = None

    @model_validator(mode="after")
    def validate_action_fields(self) -> "AgentOutput":
        if self.action == "tool_call":
            if self.tool is None or not self.tool.strip():
                raise ValueError("tool must be a non-empty string when action is 'tool_call'")
            self.tool = self.tool.strip()
            if self.args is None:
                self.args = {}
        elif self.action == "final_answer":
            if self.content is None or not self.content.strip():
                raise ValueError("content must be a non-empty string when action is 'final_answer'")
        return self


AGENT_OUTPUT_SCHEMA: dict[str, Any] = AgentOutput.model_json_schema()


def _extract_fenced_json(text: str) -> str | None:
    """Extract content from a markdown ```json ... ``` or ``` ... ``` block."""
    fence_start = text.find("```")
    if fence_start == -1:
        return None

    newline_idx = text.find("\n", fence_start)
    if newline_idx == -1:
        return None

    opening_header = text[fence_start + 3 : newline_idx].strip().lower()
    if opening_header not in ("", "json"):
        return None

    fence_end = text.find("```", newline_idx + 1)
    if fence_end == -1:
        return None

    candidate = text[newline_idx + 1 : fence_end].strip()
    return candidate or None


def parse_llm_output(raw_text: str) -> AgentOutput:
    """Parse raw LLM text into AgentOutput using strict JSON then fenced JSON fallback."""
    if not isinstance(raw_text, str) or not raw_text.strip():
        raise OutputParseError("Model output was empty", raw_text or "")

    stripped = raw_text.strip()
    payload: Any = None

    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        fenced = _extract_fenced_json(stripped)
        if fenced is None:
            raise OutputParseError("Output is not valid JSON", raw_text)
        try:
            payload = json.loads(fenced)
        except json.JSONDecodeError as exc:
            raise OutputParseError(f"Fenced block is not valid JSON: {exc}", raw_text) from exc

    if not isinstance(payload, dict):
        raise OutputParseError("Parsed JSON root must be an object", raw_text)

    try:
        return AgentOutput.model_validate(payload)
    except ValidationError as exc:
        raise OutputParseError(f"Output failed AgentOutput validation: {exc}", raw_text) from exc

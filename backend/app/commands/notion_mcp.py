from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import requests


PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
DEFAULT_NOTION_MCP_SERVER_URL = "https://mcp.notion.com/mcp"
DEFAULT_ALLOWED_TOOLS = [
    "search",
    "fetch",
    "notion-create-pages",
    "notion-update-page",
    "notion-get-async-task",
]

NOTION_MCP_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "created_page",
                "updated_page",
                "needs_clarification",
                "unsupported",
            ],
        },
        "answer": {"type": "string"},
        "title": {"type": ["string", "null"]},
        "page_url": {"type": ["string", "null"]},
        "page_id": {"type": ["string", "null"]},
        "target": {"type": ["string", "null"]},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "tool_calls": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
    "required": [
        "action",
        "answer",
        "title",
        "page_url",
        "page_id",
        "target",
        "confidence",
        "tool_calls",
    ],
}


class NotionMcpError(Exception):
    pass


class NotionMcpConfigError(NotionMcpError):
    pass


class NotionMcpApiError(NotionMcpError):
    pass


class NotionMcpParseError(NotionMcpError):
    pass


def notion_mcp_configured() -> bool:
    return bool(_optional_notion_mcp_token())


def looks_like_notion_query(text: str) -> bool:
    normalized = text.strip().lower()
    if "notion" in normalized:
        return True

    action_words = [
        "add",
        "append",
        "capture",
        "create",
        "organize",
        "save",
        "send",
        "summarize",
        "turn",
        "update",
        "write",
    ]
    destination_words = [
        "doc",
        "docs",
        "document",
        "knowledge base",
        "note",
        "notes",
        "page",
        "workspace",
    ]
    return any(word in normalized for word in action_words) and any(
        word in normalized for word in destination_words
    )


def answer_notion_mcp_query(
    text: str,
    *,
    content: str | None = None,
) -> dict[str, Any]:
    result = run_notion_mcp_task(text, content=content)
    action = result["action"]
    if action == "needs_clarification":
        intent = "notion_needs_clarification"
    elif action == "created_page":
        intent = "notion_create_page"
    elif action == "updated_page":
        intent = "notion_update_page"
    else:
        intent = "notion_unsupported"

    return {
        "ok": action != "unsupported",
        "intent": intent,
        "answer": result["answer"],
        "data": result,
    }


def run_notion_mcp_task(
    text: str,
    *,
    content: str | None = None,
) -> dict[str, Any]:
    response = requests.post(
        OPENAI_RESPONSES_URL,
        headers={
            "Authorization": f"Bearer {_openai_api_key()}",
            "Content-Type": "application/json",
        },
        json=_openai_payload(text, content=content),
        timeout=90,
    )
    if not response.ok:
        raise NotionMcpApiError(
            f"OpenAI Notion MCP request returned {response.status_code}: "
            f"{response.text}"
        )

    body = response.json()
    tool_calls = _extract_mcp_tool_calls(body)
    output_text = _extract_output_text(body)
    parsed = _parse_output_json(output_text)
    parsed["tool_calls"] = tool_calls or parsed.get("tool_calls", [])
    return parsed


def _openai_payload(text: str, *, content: str | None = None) -> dict[str, Any]:
    return {
        "model": os.getenv("OPENAI_NOTION_MODEL", os.getenv("OPENAI_MODEL", "gpt-5-mini")),
        "instructions": _notion_agent_instructions(),
        "input": _compose_user_input(text, content=content),
        "tools": [_notion_mcp_tool()],
        "max_output_tokens": 900,
        "store": False,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "notion_mcp_result",
                "strict": True,
                "schema": NOTION_MCP_RESULT_SCHEMA,
            }
        },
    }


def _notion_agent_instructions() -> str:
    today = date.today().isoformat()
    return f"""
You are the TextYourMac Notion Agent. Today is {today}.

Your job is to turn fuzzy user requests into useful Notion pages or additions
using the Notion MCP tools.

Allowed behavior:
- Create new Notion pages when the user asks to save, capture, organize, or
  turn supplied content into a Notion document.
- Update existing pages when the user asks to add, append, or update content.
- For fuzzy destinations like "backend notes" or "project docs", search Notion
  first, fetch likely matches, and write only when one target is clearly best.
- If the target is ambiguous, do not write. Return needs_clarification with one
  concise question.
- Prefer appending a dated section for updates. Do not replace a full page
  unless the user explicitly asks to rewrite or replace it.
- Convert raw text into clean Notion-friendly markdown: headings, bullets,
  checklists, and short sections. Do not dump messy raw text when a useful
  summary is better.
- Never delete, move, duplicate, create databases, change views, edit users, or
  make comments. If the user asks for those, return unsupported.
- If you cannot complete the write because of permissions, auth, or tool errors,
  return needs_clarification or unsupported and explain the next concrete fix.

Final output must be only strict JSON matching the provided schema. Include the
Notion URL when a page was created or updated and the URL is available.
""".strip()


def _compose_user_input(text: str, *, content: str | None = None) -> str:
    user_input = f"User request:\n{text.strip()}"
    if content and content.strip():
        user_input += f"\n\nSupplied content:\n{content.strip()}"
    return user_input


def _notion_mcp_tool() -> dict[str, Any]:
    return {
        "type": "mcp",
        "server_label": "notion",
        "server_description": (
            "Official Notion MCP server for searching, fetching, creating, "
            "and updating Notion pages."
        ),
        "server_url": os.getenv(
            "NOTION_MCP_SERVER_URL",
            DEFAULT_NOTION_MCP_SERVER_URL,
        ),
        "authorization": _notion_mcp_token(),
        "require_approval": os.getenv("NOTION_MCP_REQUIRE_APPROVAL", "never"),
        "allowed_tools": _allowed_tools(),
    }


def _allowed_tools() -> list[str]:
    raw = os.getenv("NOTION_MCP_ALLOWED_TOOLS")
    if not raw or not raw.strip():
        return DEFAULT_ALLOWED_TOOLS
    return [tool.strip() for tool in raw.split(",") if tool.strip()]


def _openai_api_key() -> str:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or not api_key.strip():
        raise NotionMcpConfigError("OPENAI_API_KEY is required")
    return api_key.strip()


def _notion_mcp_token() -> str:
    token = _optional_notion_mcp_token()
    if token:
        return token
    raise NotionMcpConfigError(
        "NOTION_MCP_ACCESS_TOKEN or NOTION_MCP_AUTHORIZATION is required for "
        "fuzzy Notion MCP tasks."
    )


def _optional_notion_mcp_token() -> str | None:
    raw = os.getenv("NOTION_MCP_ACCESS_TOKEN") or os.getenv("NOTION_MCP_AUTHORIZATION")
    if not raw or not raw.strip():
        return None

    token = raw.strip()
    if token.lower().startswith("bearer "):
        return token[7:].strip()
    return token


def _extract_output_text(response_body: dict[str, Any]) -> str:
    output_text = response_body.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text

    parts: list[str] = []
    for item in response_body.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                text = content.get("text")
                if isinstance(text, str):
                    parts.append(text)

    if parts:
        return "".join(parts)

    approval_requests = [
        item
        for item in response_body.get("output", [])
        if isinstance(item, dict) and item.get("type") == "mcp_approval_request"
    ]
    if approval_requests:
        raise NotionMcpApiError(
            "Notion MCP requested tool approval, but this endpoint is configured "
            "for one-shot requests. Set NOTION_MCP_REQUIRE_APPROVAL=never or add "
            "an approval workflow."
        )

    raise NotionMcpParseError("OpenAI response did not include output text")


def _extract_mcp_tool_calls(response_body: dict[str, Any]) -> list[str]:
    calls: list[str] = []
    for item in response_body.get("output", []):
        if not isinstance(item, dict) or item.get("type") != "mcp_call":
            continue
        name = item.get("name")
        if isinstance(name, str) and name:
            calls.append(name)
    return calls


def _parse_output_json(output_text: str) -> dict[str, Any]:
    try:
        parsed = json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise NotionMcpParseError(f"OpenAI returned invalid JSON: {exc}") from exc

    if not isinstance(parsed, dict):
        raise NotionMcpParseError("OpenAI returned a non-object Notion result")

    return parsed

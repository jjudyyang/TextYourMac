from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from app.env import PROJECT_ROOT, load_backend_env
from app.tasks.conversation.profile import user_context_prompt


load_backend_env()

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
DEFAULT_NOTION_MCP_SERVER_URL = "https://mcp.notion.com/mcp"
DEFAULT_NOTION_MCP_TOKEN_URL = "https://mcp.notion.com/token"
DEFAULT_TOKEN_PATH = PROJECT_ROOT / "notion-mcp-token.json"
TOKEN_REFRESH_MARGIN = timedelta(minutes=2)
DEFAULT_ALLOWED_TOOLS = [
    "search",
    "fetch",
    "notion-create-pages",
    "notion-update-page",
    "notion-get-async-task",
]
DEFAULT_NOTION_MAX_OUTPUT_TOKENS = 8_000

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
    return bool(_env_notion_mcp_token()) or _token_path().exists()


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
        "tools": _notion_tools(),
        "max_output_tokens": _env_int(
            "OPENAI_NOTION_MAX_OUTPUT_TOKENS",
            DEFAULT_NOTION_MAX_OUTPUT_TOKENS,
        ),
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


def _notion_tools() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [_notion_mcp_tool()]
    if os.getenv("OPENAI_ENABLE_WEB_SEARCH", "true").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }:
        tools.append(
            {
                "type": "web_search",
                "search_context_size": os.getenv(
                    "OPENAI_WEB_SEARCH_CONTEXT_SIZE",
                    "low",
                ).strip()
                or "low",
            }
        )
    return tools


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
- If the target is ambiguous, do not write. Return needs_clarification with a
  concise statement of what is missing, not a question.
- Prefer appending a dated section for updates. Do not replace a full page
  unless the user explicitly asks to rewrite or replace it.
- Convert raw text into clean Notion-friendly markdown: headings, bullets,
  checklists, and short sections. Do not dump messy raw text when a useful
  summary is better.
- If the user asks for current prices, showtimes, hours, nearby places,
  recipes, weather, or other outside facts, use web search before writing.
- Use configured user context from the prompt for "near me", "around me", and
  preference-based requests before deciding what to write.
- Never delete, move, duplicate, create databases, change views, edit users, or
  make comments. If the user asks for those, return unsupported.
- If you cannot complete the write because of permissions, auth, or tool errors,
  return needs_clarification or unsupported and explain the next concrete fix
  without asking a follow-up question.

Final output must be only strict JSON matching the provided schema. Include the
Notion URL when a page was created or updated and the URL is available.
""".strip()


def _compose_user_input(text: str, *, content: str | None = None) -> str:
    user_input = f"User request:\n{text.strip()}"
    profile_context = user_context_prompt()
    if profile_context:
        user_input += f"\n\n{profile_context}"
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
        "Notion MCP is not connected. Run "
        "`uv run python scripts/notion/mcp_auth.py`, or set "
        "NOTION_MCP_ACCESS_TOKEN/NOTION_MCP_AUTHORIZATION."
    )


def _optional_notion_mcp_token() -> str | None:
    env_token = _env_notion_mcp_token()
    if env_token:
        return env_token

    token_path = _token_path()
    if not token_path.exists():
        return None

    token_data = _load_token_file()
    if not _token_is_valid(token_data):
        token_data = _refresh_access_token(token_data)

    token = token_data.get("token") or token_data.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise NotionMcpConfigError("Notion MCP token file is missing access_token")

    return _strip_bearer(token)


def _env_notion_mcp_token() -> str | None:
    raw = os.getenv("NOTION_MCP_ACCESS_TOKEN") or os.getenv("NOTION_MCP_AUTHORIZATION")
    if not raw or not raw.strip():
        return None
    return _strip_bearer(raw)


def _strip_bearer(raw: str) -> str:
    token = raw.strip()
    if token.lower().startswith("bearer "):
        return token[7:].strip()
    return token


def _token_path() -> Path:
    raw_path = os.getenv("NOTION_MCP_TOKEN_PATH")
    if raw_path and raw_path.strip():
        return Path(raw_path).expanduser()
    return DEFAULT_TOKEN_PATH


def _load_token_file() -> dict[str, Any]:
    token_path = _token_path()
    try:
        token_data = json.loads(token_path.read_text())
    except FileNotFoundError as exc:
        raise NotionMcpConfigError(
            "Notion MCP is not connected. Run "
            "`uv run python scripts/notion/mcp_auth.py`."
        ) from exc
    except json.JSONDecodeError as exc:
        raise NotionMcpConfigError(
            f"Notion MCP token file is invalid JSON: {token_path}"
        ) from exc

    if not isinstance(token_data, dict):
        raise NotionMcpConfigError("Notion MCP token file must contain a JSON object")
    return token_data


def _save_token_file(token_data: dict[str, Any]) -> None:
    token_path = _token_path()
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps(token_data, indent=2, sort_keys=True))
    try:
        token_path.chmod(0o600)
    except OSError:
        pass


def _parse_expiry(token_data: dict[str, Any]) -> datetime | None:
    raw_expiry = token_data.get("expiry") or token_data.get("expires_at")
    if not isinstance(raw_expiry, str) or not raw_expiry.strip():
        return None

    try:
        expiry = datetime.fromisoformat(raw_expiry.replace("Z", "+00:00"))
    except ValueError:
        return None

    if expiry.tzinfo is None:
        return expiry.replace(tzinfo=timezone.utc)
    return expiry.astimezone(timezone.utc)


def _token_is_valid(token_data: dict[str, Any]) -> bool:
    token = token_data.get("token") or token_data.get("access_token")
    if not isinstance(token, str) or not token.strip():
        return False

    expiry = _parse_expiry(token_data)
    if expiry is None:
        return True

    return expiry > datetime.now(timezone.utc) + TOKEN_REFRESH_MARGIN


def _refresh_access_token(token_data: dict[str, Any]) -> dict[str, Any]:
    refresh_token = token_data.get("refresh_token")
    client_id = token_data.get("client_id") or os.getenv("NOTION_MCP_CLIENT_ID")
    client_secret = token_data.get("client_secret") or os.getenv(
        "NOTION_MCP_CLIENT_SECRET"
    )
    token_endpoint = (
        token_data.get("token_endpoint")
        or token_data.get("token_uri")
        or os.getenv("NOTION_MCP_TOKEN_URL")
        or DEFAULT_NOTION_MCP_TOKEN_URL
    )

    if not isinstance(refresh_token, str) or not refresh_token.strip():
        raise NotionMcpConfigError(
            "Notion MCP token is expired and has no refresh_token. Run "
            "`uv run python scripts/notion/mcp_auth.py` again."
        )
    if not isinstance(client_id, str) or not client_id.strip():
        raise NotionMcpConfigError(
            "Notion MCP token is expired and has no client_id. Run "
            "`uv run python scripts/notion/mcp_auth.py` again."
        )
    if not isinstance(token_endpoint, str) or not token_endpoint.strip():
        raise NotionMcpConfigError("Notion MCP token endpoint is missing")

    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token.strip(),
        "client_id": client_id.strip(),
    }
    if isinstance(client_secret, str) and client_secret.strip():
        data["client_secret"] = client_secret.strip()

    response = requests.post(
        token_endpoint.strip(),
        data=data,
        headers={"Accept": "application/json"},
        timeout=30,
    )
    if not response.ok:
        try:
            error_body = response.json()
        except ValueError:
            error_body = {}
        error = error_body.get("error") if isinstance(error_body, dict) else None
        if error == "invalid_grant":
            raise NotionMcpConfigError(
                "Notion MCP refresh token expired or was revoked. Run "
                "`uv run python scripts/notion/mcp_auth.py` again."
            )
        if error == "invalid_client":
            raise NotionMcpConfigError(
                "Notion MCP client registration is no longer valid. Run "
                "`uv run python scripts/notion/mcp_auth.py` again."
            )
        raise NotionMcpApiError(
            f"Notion MCP token refresh failed with {response.status_code}: "
            f"{response.text}"
        )

    refreshed = response.json()
    access_token = refreshed.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise NotionMcpApiError("Notion MCP token refresh did not return access_token")

    expires_in = _safe_expires_in(refreshed.get("expires_in"))
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    token_data["token"] = access_token
    token_data["access_token"] = access_token
    token_data["expiry"] = expiry
    token_data["expires_at"] = expiry
    token_data["token_endpoint"] = token_endpoint.strip()

    next_refresh_token = refreshed.get("refresh_token")
    if isinstance(next_refresh_token, str) and next_refresh_token.strip():
        token_data["refresh_token"] = next_refresh_token.strip()

    for field in ("token_type", "scope", "workspace_id", "user_id", "email_domain"):
        value = refreshed.get(field)
        if value is not None:
            token_data[field] = value

    _save_token_file(token_data)
    return token_data


def _safe_expires_in(raw_value: Any) -> int:
    try:
        expires_in = int(raw_value)
    except (TypeError, ValueError):
        return 3600
    return max(expires_in, 60)


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value or not value.strip():
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return parsed if parsed > 0 else default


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

    incomplete_details = response_body.get("incomplete_details")
    reason = None
    if isinstance(incomplete_details, dict):
        reason = incomplete_details.get("reason")
    if response_body.get("status") == "incomplete" and reason == "max_output_tokens":
        raise NotionMcpParseError(
            "OpenAI hit max_output_tokens before returning a Notion result"
        )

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

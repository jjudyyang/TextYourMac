from app.commands.calendar.service import (
    CalendarUnsupportedQuery,
    answer_calendar_query,
    has_active_calendar_workflow,
    looks_like_calendar_query,
)
from app.commands.local_system import count_tmux_processes
from app.commands.notion.client import NotionError, create_page_from_content
from app.commands.notion.mcp import (
    NotionMcpConfigError,
    NotionMcpError,
    answer_notion_mcp_query,
    looks_like_notion_query,
    notion_mcp_configured,
)


class UnsupportedQuery(Exception):
    pass


def handle_query(
    text: str,
    content: str | None = None,
    sender_id: str | None = None,
    content_items: list[dict] | None = None,
    tool_hints: list[str] | None = None,
):
    normalized = text.strip().lower()
    hints = set(tool_hints or [])

    if has_active_calendar_workflow(sender_id):
        return answer_calendar_query(text, sender_id=sender_id)

    if normalized == "how many tmux processes are running?":
        data = count_tmux_processes()
        return {
            "ok": True,
            "intent": "tmux_process_count",
            "answer": f"{data['count']} tmux processes are running.",
            "data": data,
        }

    if normalized == "create a notion page from this supplied content.":
        if not content or not str(content).strip():
            return {
                "ok": False,
                "intent": "create_notion_page",
                "error": "content is required",
            }

        try:
            data = create_page_from_content(str(content).strip())
        except NotionError as exc:
            return {
                "ok": False,
                "intent": "create_notion_page",
                "error": str(exc),
            }

        return {
            "ok": True,
            "intent": "create_notion_page",
            "answer": f"Created Notion page: {data['title']}.",
            "data": data,
        }

    if looks_like_notion_query(text) or "notion" in hints:
        if not content or not str(content).strip():
            content = None

        try:
            if notion_mcp_configured():
                return answer_notion_mcp_query(text, content=content)
        except NotionMcpConfigError as exc:
            return {
                "ok": False,
                "intent": "notion_mcp",
                "answer": str(exc),
                "error": "notion_mcp_config_required",
            }
        except NotionMcpError as exc:
            return {
                "ok": False,
                "intent": "notion_mcp",
                "answer": "I could not finish the Notion MCP task yet.",
                "error": str(exc),
            }

        return {
            "ok": False,
            "intent": "notion_mcp",
            "answer": (
                "Fuzzy Notion tasks need Notion MCP connected. Run "
                "`uv run python scripts/notion/mcp_auth.py`, or set "
                "NOTION_MCP_ACCESS_TOKEN/NOTION_MCP_AUTHORIZATION."
            ),
            "error": "notion_mcp_config_required",
        }

    if looks_like_calendar_query(text) or "calendar" in hints:
        try:
            return answer_calendar_query(text, sender_id=sender_id)
        except CalendarUnsupportedQuery:
            pass

    raise UnsupportedQuery(f"Unsupported query: {text}")

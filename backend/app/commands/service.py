from app.commands.calendar.service import (
    CalendarUnsupportedQuery,
    answer_calendar_query,
    looks_like_calendar_query,
)
from app.commands.local_system import count_tmux_processes
from app.commands.notion_client import NotionError, create_page_from_content


class UnsupportedQuery(Exception):
    pass


def handle_query(text: str, content: str | None = None):
    normalized = text.strip().lower()

    if normalized == "how many tmux processes are running?":
        data = count_tmux_processes()
        return {
            "ok": True,
            "intent": "tmux_process_count",
            "answer": f"{data['count']} tmux processes are running.",
            "data": data,
        }

    if looks_like_calendar_query(text):
        try:
            return answer_calendar_query(text)
        except CalendarUnsupportedQuery:
            pass

    if normalized == "create a notion page from this supplied content.":
        if not content or not content.strip():
            return {
                "ok": False,
                "intent": "create_notion_page",
                "error": "content is required",
            }

        try:
            data = create_page_from_content(content.strip())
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

    raise UnsupportedQuery(f"Unsupported query: {text}")

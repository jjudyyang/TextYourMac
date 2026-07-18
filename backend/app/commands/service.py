from app.commands.calendar_client import get_events_two_weeks_from_now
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

    if normalized == "what is on my calendar two weeks from now?":
        data = get_events_two_weeks_from_now()

        if not data["events"]:
            return {
                "ok": True,
                "intent": "calendar_two_weeks",
                "answer": f"You have nothing on your calendar on {data['date']}.",
                "data": data,
            }

        return {
            "ok": True,
            "intent": "calendar_two_weeks",
            "answer": f"You have {len(data['events'])} events on {data['date']}.",
            "data": data,
        }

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

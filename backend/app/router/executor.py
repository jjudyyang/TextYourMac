"""Execute the router's tool decision against the actual backend services."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Any

from app.commands.calendar.client import (
    CalendarError,
    calendar_timezone,
    create_event,
    get_events_between_dates,
    get_events_for_day,
    get_next_event,
)
from app.commands.notion.mcp import (
    NotionMcpConfigError,
    NotionMcpError,
    answer_notion_mcp_query,
    notion_mcp_configured,
)
from app.commands.notion.client import NotionError, create_page_from_content
from app.router.llm_router import RouterResult


logger = logging.getLogger(__name__)


def execute(result: RouterResult) -> dict[str, Any]:
    """Execute the router's decision and return a result dict."""
    tool = result.tool
    params = result.parameters

    try:
        if tool == "calendar_read":
            return _execute_calendar_read(params)
        elif tool == "calendar_create":
            return _execute_calendar_create(params)
        elif tool == "notion_write":
            return _execute_notion_write(params, result.reply)
        elif tool == "desktop_agent":
            return _execute_desktop_agent(params)
        elif tool == "conversation":
            return {
                "ok": True,
                "intent": "conversation",
                "answer": result.reply,
                "tool": "conversation",
            }
        else:
            return {
                "ok": True,
                "intent": "conversation",
                "answer": result.reply,
                "tool": "conversation",
            }
    except Exception as exc:
        logger.exception("Tool execution failed: %s", tool)
        return {
            "ok": False,
            "intent": tool,
            "answer": f"I tried to do that but hit an error: {exc}",
            "error": str(exc),
            "tool": tool,
        }


def _execute_calendar_read(params: dict[str, Any]) -> dict[str, Any]:
    action = params.get("action", "next_event")

    if action == "next_event":
        data = get_next_event()
        event = data.get("event")
        if not event:
            answer = "Nothing coming up on your calendar."
        else:
            answer = f"Next up: {event['title']} at {event.get('start', 'unknown time')}."
        return {"ok": True, "intent": "calendar_read", "answer": answer, "data": data, "tool": "calendar_read"}

    if action in ("events_on_date", "count_events_on_date"):
        target_date = _parse_date(params.get("date"))
        if not target_date:
            return {"ok": False, "intent": "calendar_read", "answer": "I couldn't figure out which date you mean.", "tool": "calendar_read"}
        data = get_events_for_day(target_date)
        events = data.get("events", [])
        count = len(events)
        if count == 0:
            answer = f"Nothing on your calendar for {target_date.strftime('%A')}."
        else:
            answer = f"You have {count} thing{'s' if count != 1 else ''} on {target_date.strftime('%A')}."
        return {"ok": True, "intent": "calendar_read", "answer": answer, "data": data, "tool": "calendar_read"}

    if action in ("events_between", "count_events_between"):
        start = _parse_date(params.get("start_date"))
        end = _parse_date(params.get("end_date"))
        if not start or not end:
            return {"ok": False, "intent": "calendar_read", "answer": "I need a date range to look that up.", "tool": "calendar_read"}
        data = get_events_between_dates(start, end)
        events = data.get("events", [])
        count = len(events)
        answer = f"You have {count} thing{'s' if count != 1 else ''} between {start.strftime('%a')} and {end.strftime('%a')}."
        return {"ok": True, "intent": "calendar_read", "answer": answer, "data": data, "tool": "calendar_read"}

    return {"ok": False, "intent": "calendar_read", "answer": "I couldn't understand that calendar question.", "tool": "calendar_read"}


def _execute_calendar_create(params: dict[str, Any]) -> dict[str, Any]:
    title = params.get("title")
    date_str = params.get("date")
    start_time = params.get("start_time")
    duration = params.get("duration_minutes", 30)

    if not title:
        return {"ok": False, "intent": "calendar_create", "answer": "What should I call the event?", "tool": "calendar_create"}

    target_date = _parse_date(date_str)
    if not target_date:
        return {"ok": False, "intent": "calendar_create", "answer": f"I want to create '{title}' but need a date — when?", "tool": "calendar_create"}

    if not start_time:
        start_time = "10:00"

    try:
        hour, minute = [int(p) for p in start_time.split(":", 1)]
    except (ValueError, AttributeError):
        hour, minute = 10, 0

    if not isinstance(duration, int) or duration <= 0:
        duration = 30

    tz = calendar_timezone()
    start = datetime.combine(target_date, datetime.min.time(), tzinfo=tz).replace(hour=hour, minute=minute)
    end = start + timedelta(minutes=duration)

    try:
        event = create_event(
            title=title,
            start=start,
            end=end,
            location=params.get("location"),
        )
    except CalendarError as exc:
        return {"ok": False, "intent": "calendar_create", "answer": f"Couldn't create that event: {exc}", "error": str(exc), "tool": "calendar_create"}

    time_display = start.strftime("%-I:%M %p")
    date_display = target_date.strftime("%A")
    return {
        "ok": True,
        "intent": "calendar_create",
        "answer": f"Done — '{title}' on {date_display} at {time_display}, {duration} min.",
        "data": {"event": event},
        "tool": "calendar_create",
    }


def _execute_notion_write(params: dict[str, Any], reply: str) -> dict[str, Any]:
    action = params.get("action", "create")
    title = params.get("title", "")
    content = params.get("content", "")
    text = params.get("text", content or title)

    if not notion_mcp_configured():
        if not title and not content:
            return {"ok": False, "intent": "notion_write", "answer": "What should I save to Notion?", "tool": "notion_write"}
        try:
            data = create_page_from_content(content or title)
            return {"ok": True, "intent": "notion_write", "answer": f"Saved to Notion: {data.get('title', 'new page')}.", "data": data, "tool": "notion_write"}
        except NotionError as exc:
            return {"ok": False, "intent": "notion_write", "answer": f"Notion error: {exc}", "tool": "notion_write"}

    try:
        result = answer_notion_mcp_query(text, content=content)
        return {**result, "tool": "notion_write"}
    except NotionMcpConfigError as exc:
        return {"ok": False, "intent": "notion_write", "answer": str(exc), "tool": "notion_write"}
    except NotionMcpError as exc:
        return {"ok": False, "intent": "notion_write", "answer": f"Notion MCP error: {exc}", "tool": "notion_write"}


def _execute_desktop_agent(params: dict[str, Any]) -> dict[str, Any]:
    instruction = params.get("instruction", "")
    if not instruction:
        return {"ok": False, "intent": "desktop_agent", "answer": "What should I do on your computer?", "tool": "desktop_agent"}

    try:
        from app.common.http import safe_post
        from app.agent.client import agent_s_client

        response = safe_post(agent_s_client, "/api/chat", {"message": instruction})
        if response is None:
            return {"ok": False, "intent": "desktop_agent", "answer": "Desktop agent isn't responding — is it running?", "tool": "desktop_agent"}

        if response.ok:
            return {"ok": True, "intent": "desktop_agent", "answer": f"On it — {instruction}", "tool": "desktop_agent"}
        else:
            return {"ok": False, "intent": "desktop_agent", "answer": "Desktop agent couldn't handle that right now.", "tool": "desktop_agent"}
    except Exception as exc:
        return {"ok": False, "intent": "desktop_agent", "answer": f"Desktop agent error: {exc}", "tool": "desktop_agent"}


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None

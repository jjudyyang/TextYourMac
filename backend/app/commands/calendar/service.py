from __future__ import annotations

from datetime import date
from typing import Any

from app.commands.calendar.agent import parse_calendar_action
from app.commands.calendar.client import (
    CalendarError,
    get_events_between_dates,
    get_events_for_day,
    get_next_event,
)
from app.commands.llm_client import LLMError


class CalendarUnsupportedQuery(Exception):
    pass


def looks_like_calendar_query(text: str) -> bool:
    normalized = text.lower()
    calendar_words = [
        "calendar",
        "event",
        "events",
        "meeting",
        "meetings",
        "schedule",
        "agenda",
        "appointment",
        "appointments",
    ]
    if any(word in normalized for word in calendar_words):
        return True

    date_words = [
        "today",
        "tomorrow",
        "tonight",
        "next ",
        "this month",
        "this week",
        "month",
        "week",
        "next week",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
    ]
    calendar_phrases = [
        "what do i have",
        "what's on",
        "whats on",
        "am i free",
        "how busy",
        "how many do i have",
    ]
    return any(phrase in normalized for phrase in calendar_phrases) and any(
        word in normalized for word in date_words
    )


def _event_word(action: dict[str, Any]) -> str:
    reason = str(action.get("reason") or "").lower()
    if "meeting" in reason:
        return "meeting"
    return "event"


def _format_count_answer(count: int, event_word: str, period_label: str) -> str:
    noun = event_word if count == 1 else f"{event_word}s"
    return f"You have {count} {noun} in {period_label}."


def _answer_for_day(
    target_date: date,
    *,
    action: dict[str, Any],
    count_only: bool,
) -> dict[str, Any]:
    data = get_events_for_day(target_date)
    events = data["events"]
    event_word = _event_word(action)

    if count_only:
        count = len(events)
        noun = event_word if count == 1 else f"{event_word}s"
        return {
            "ok": True,
            "intent": "calendar_count_events",
            "answer": f"You have {count} {noun} on {data['date']}.",
            "data": {
                **data,
                "count": count,
            },
        }

    if not events:
        return {
            "ok": True,
            "intent": "calendar_list_events",
            "answer": f"You have nothing on your calendar on {data['date']}.",
            "data": data,
        }

    count = len(events)
    noun = event_word if count == 1 else f"{event_word}s"
    return {
        "ok": True,
        "intent": "calendar_list_events",
        "answer": f"You have {count} {noun} on {data['date']}.",
        "data": data,
    }


def _answer_for_range(
    start_date: date,
    end_date: date,
    *,
    action: dict[str, Any],
    count_only: bool,
) -> dict[str, Any]:
    data = get_events_between_dates(start_date, end_date)
    events = data["events"]
    event_word = _event_word(action)
    period_label = str(action.get("period_label") or "").strip()
    if not period_label:
        period_label = f"{data['start_date']} to {data['end_date']}"

    count = len(events)
    result_data = {
        **data,
        "count": count,
        "period_label": period_label,
    }
    if count_only:
        return {
            "ok": True,
            "intent": "calendar_count_events",
            "answer": _format_count_answer(count, event_word, period_label),
            "data": result_data,
        }

    if not events:
        return {
            "ok": True,
            "intent": "calendar_list_events",
            "answer": f"You have nothing on your calendar in {period_label}.",
            "data": result_data,
        }

    noun = event_word if count == 1 else f"{event_word}s"
    return {
        "ok": True,
        "intent": "calendar_list_events",
        "answer": f"You have {count} {noun} in {period_label}.",
        "data": result_data,
    }


def _answer_next_event() -> dict[str, Any]:
    data = get_next_event()
    event = data["event"]
    if not event:
        return {
            "ok": True,
            "intent": "calendar_next_event",
            "answer": "You have no upcoming calendar events.",
            "data": data,
        }

    time_text = event["start"] or "an unknown time"
    return {
        "ok": True,
        "intent": "calendar_next_event",
        "answer": f"Your next event is {event['title']} at {time_text}.",
        "data": data,
    }


def _parse_date(action: dict[str, Any]) -> date:
    raw_date = action.get("date")
    if not isinstance(raw_date, str) or not raw_date:
        raise CalendarUnsupportedQuery("Calendar question needs a specific date")
    try:
        return date.fromisoformat(raw_date)
    except ValueError as exc:
        raise CalendarUnsupportedQuery(f"Invalid calendar date: {raw_date}") from exc


def _parse_date_field(action: dict[str, Any], field_name: str) -> date:
    raw_date = action.get(field_name)
    if not isinstance(raw_date, str) or not raw_date:
        raise CalendarUnsupportedQuery(f"Calendar question needs {field_name}")
    try:
        return date.fromisoformat(raw_date)
    except ValueError as exc:
        raise CalendarUnsupportedQuery(f"Invalid calendar date: {raw_date}") from exc


def answer_calendar_query(text: str) -> dict[str, Any]:
    try:
        action = parse_calendar_action(text)
    except LLMError as exc:
        return {
            "ok": False,
            "intent": "calendar_parse",
            "answer": "I could not understand that calendar question yet.",
            "error": "calendar_parse_failed",
            "data": {
                "detail": str(exc),
            },
        }

    action_name = action.get("action")
    if action_name == "unsupported":
        raise CalendarUnsupportedQuery(text)

    try:
        if action_name == "next_event":
            return _answer_next_event()

        if action_name == "events_on_date":
            return _answer_for_day(
                _parse_date(action),
                action=action,
                count_only=False,
            )

        if action_name == "count_events_on_date":
            return _answer_for_day(
                _parse_date(action),
                action=action,
                count_only=True,
            )

        if action_name == "events_between":
            return _answer_for_range(
                _parse_date_field(action, "start_date"),
                _parse_date_field(action, "end_date"),
                action=action,
                count_only=False,
            )

        if action_name == "count_events_between":
            return _answer_for_range(
                _parse_date_field(action, "start_date"),
                _parse_date_field(action, "end_date"),
                action=action,
                count_only=True,
            )
    except CalendarError as exc:
        return {
            "ok": False,
            "intent": "calendar_lookup",
            "error": str(exc),
        }

    raise CalendarUnsupportedQuery(text)

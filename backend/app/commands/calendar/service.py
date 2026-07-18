from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from app.commands.calendar.agent import parse_calendar_action
from app.commands.calendar.client import (
    CalendarError,
    calendar_timezone,
    create_event,
    get_events_between_dates,
    get_events_for_day,
    get_next_event,
)
from app.commands.calendar.session import (
    clear_calendar_session,
    get_calendar_session,
    has_calendar_session,
    set_calendar_session,
)
from app.commands.llm_client import LLMError


class CalendarUnsupportedQuery(Exception):
    pass


YES_WORDS = {"yes", "y", "yeah", "yep", "sure", "confirm", "confirmed", "do it"}
NO_WORDS = {"no", "n", "nope", "cancel", "never mind", "nevermind", "stop"}
CREATE_REQUIRED_FIELDS = ["title", "date", "start_time"]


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
        "create",
        "add",
        "book",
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


def has_active_calendar_workflow(sender_id: str | None) -> bool:
    return has_calendar_session(sender_id)


def _format_count_answer(count: int, event_word: str, period_label: str) -> str:
    noun = event_word if count == 1 else f"{event_word}s"
    return f"You have {count} {noun} in {period_label}."


def _format_display_date(raw_date: str) -> str:
    try:
        parsed = date.fromisoformat(raw_date)
    except ValueError:
        return raw_date
    return parsed.strftime("%A, %B %-d")


def _format_display_time(raw_time: str) -> str:
    try:
        parsed = datetime.strptime(raw_time, "%H:%M")
    except ValueError:
        return raw_time
    return parsed.strftime("%-I:%M %p")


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


def _missing_create_fields(draft: dict[str, Any]) -> list[str]:
    return [
        field
        for field in CREATE_REQUIRED_FIELDS
        if not isinstance(draft.get(field), str) or not draft[field].strip()
    ]


def _create_draft_from_action(action: dict[str, Any]) -> dict[str, Any]:
    duration = action.get("duration_minutes")
    if not isinstance(duration, int) or duration <= 0:
        duration = 30

    attendees = action.get("attendees")
    if not isinstance(attendees, list):
        attendees = []

    return {
        "title": _clean_optional_string(action.get("title")),
        "date": _clean_optional_string(action.get("date")),
        "start_time": _clean_optional_string(action.get("start_time")),
        "duration_minutes": duration,
        "location": _clean_optional_string(action.get("location")),
        "attendees": [
            item.strip()
            for item in attendees
            if isinstance(item, str) and item.strip()
        ],
    }


def _clean_optional_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _ask_for_missing_create_field(draft: dict[str, Any], missing: list[str]) -> str:
    title = draft.get("title") or "the meeting"
    if "title" in missing:
        return "What should I call the meeting?"
    if "date" in missing:
        return f"What day should I schedule {title}?"
    if "start_time" in missing:
        date_text = _format_display_date(str(draft.get("date") or ""))
        return f"What time should I schedule {title} on {date_text}?"
    return "What else should I know about the meeting?"


def _confirmation_answer(draft: dict[str, Any]) -> str:
    title = draft["title"]
    date_text = _format_display_date(draft["date"])
    time_text = _format_display_time(draft["start_time"])
    duration = int(draft.get("duration_minutes") or 30)
    location = draft.get("location")

    answer = f"Create {title} on {date_text} at {time_text} for {duration} minutes?"
    if location:
        answer += f" Location: {location}."
    answer += " Reply yes to confirm or no to cancel."
    return answer


def _pending_create_response(
    *,
    sender_id: str | None,
    draft: dict[str, Any],
) -> dict[str, Any]:
    missing = _missing_create_fields(draft)
    if missing:
        set_calendar_session(
            sender_id,
            {
                "pending_action": "create_event",
                "draft": draft,
                "missing_fields": missing,
                "awaiting_confirmation": False,
            },
        )
        return {
            "ok": True,
            "intent": "calendar_create_event_pending",
            "answer": _ask_for_missing_create_field(draft, missing),
            "data": {
                "draft": draft,
                "missing_fields": missing,
                "awaiting_confirmation": False,
            },
        }

    set_calendar_session(
        sender_id,
        {
            "pending_action": "create_event",
            "draft": draft,
            "missing_fields": [],
            "awaiting_confirmation": True,
        },
    )
    return {
        "ok": True,
        "intent": "calendar_create_event_confirmation",
        "answer": _confirmation_answer(draft),
        "data": {
            "draft": draft,
            "missing_fields": [],
            "awaiting_confirmation": True,
        },
    }


def _parse_followup_time(text: str) -> str | None:
    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text, re.I)
    if not match:
        return None

    hour = int(match.group(1))
    minute = int(match.group(2) or "0")
    meridiem = match.group(3).lower()
    if hour == 12:
        hour = 0
    if meridiem == "pm":
        hour += 12
    return f"{hour:02d}:{minute:02d}"


def _parse_followup_date(text: str) -> str | None:
    normalized = text.lower()
    today = date.today()
    if "tomorrow" in normalized:
        return (today + timedelta(days=1)).isoformat()
    if "today" in normalized:
        return today.isoformat()

    match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if match:
        return match.group(1)

    return None


def _merge_create_followup(draft: dict[str, Any], text: str) -> dict[str, Any]:
    updated = dict(draft)
    if not updated.get("start_time"):
        parsed_time = _parse_followup_time(text)
        if parsed_time:
            updated["start_time"] = parsed_time

    if not updated.get("date"):
        parsed_date = _parse_followup_date(text)
        if parsed_date:
            updated["date"] = parsed_date

    if not updated.get("title") and text.strip():
        parsed_time = _parse_followup_time(text)
        parsed_date = _parse_followup_date(text)
        if not parsed_time and not parsed_date:
            updated["title"] = text.strip()

    return updated


def _create_event_from_draft(draft: dict[str, Any]) -> dict[str, Any]:
    tz = calendar_timezone()
    start_date = date.fromisoformat(draft["date"])
    hour, minute = [int(part) for part in draft["start_time"].split(":", 1)]
    start = datetime.combine(start_date, datetime.min.time(), tzinfo=tz).replace(
        hour=hour,
        minute=minute,
    )
    duration = int(draft.get("duration_minutes") or 30)
    end = start + timedelta(minutes=duration)
    return create_event(
        title=draft["title"],
        start=start,
        end=end,
        location=draft.get("location"),
    )


def _handle_create_session(
    text: str,
    *,
    sender_id: str | None,
    session: dict[str, Any],
) -> dict[str, Any]:
    normalized = text.strip().lower()
    if normalized in NO_WORDS:
        clear_calendar_session(sender_id)
        return {
            "ok": True,
            "intent": "calendar_create_event_cancelled",
            "answer": "Okay, I will not create that calendar event.",
            "data": {},
        }

    draft = dict(session.get("draft") or {})
    if session.get("awaiting_confirmation"):
        if normalized not in YES_WORDS:
            return {
                "ok": True,
                "intent": "calendar_create_event_confirmation",
                "answer": "Please reply yes to create it, or no to cancel.",
                "data": {
                    "draft": draft,
                    "awaiting_confirmation": True,
                },
            }

        try:
            event = _create_event_from_draft(draft)
        except CalendarError as exc:
            return {
                "ok": False,
                "intent": "calendar_create_event",
                "answer": str(exc),
                "error": "calendar_create_failed",
                "data": {
                    "draft": draft,
                    "detail": str(exc),
                },
            }
        finally:
            clear_calendar_session(sender_id)

        return {
            "ok": True,
            "intent": "calendar_create_event",
            "answer": (
                f"Created {event['title']} on {_format_display_date(draft['date'])} "
                f"at {_format_display_time(draft['start_time'])}."
            ),
            "data": {
                "event": event,
            },
        }

    return _pending_create_response(
        sender_id=sender_id,
        draft=_merge_create_followup(draft, text),
    )


def _handle_active_session(text: str, sender_id: str | None) -> dict[str, Any]:
    session = get_calendar_session(sender_id)
    if not session:
        raise CalendarUnsupportedQuery(text)

    if session.get("pending_action") == "create_event":
        return _handle_create_session(text, sender_id=sender_id, session=session)

    clear_calendar_session(sender_id)
    raise CalendarUnsupportedQuery(text)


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


def answer_calendar_query(text: str, sender_id: str | None = None) -> dict[str, Any]:
    if has_active_calendar_workflow(sender_id):
        return _handle_active_session(text, sender_id)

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
        if action_name == "create_event_draft":
            return _pending_create_response(
                sender_id=sender_id,
                draft=_create_draft_from_action(action),
            )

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

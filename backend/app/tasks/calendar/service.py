from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from app.tasks.calendar.agent import parse_calendar_action
from app.tasks.calendar.client import (
    CalendarError,
    calendar_timezone,
    create_event,
    get_events_between_dates,
    get_events_for_day,
    get_next_event,
)
from app.tasks.calendar.session import (
    clear_calendar_session,
    get_calendar_session,
    has_calendar_session,
    set_calendar_session,
)
from app.tasks.llm_client import LLMError


class CalendarUnsupportedQuery(Exception):
    pass


YES_WORDS = {
    "confirm",
    "confirmed",
    "do it",
    "k",
    "ok",
    "okay",
    "sure",
    "y",
    "yeah",
    "yep",
    "yes",
}
NO_WORDS = {"no", "n", "nope", "cancel", "never mind", "nevermind", "stop"}
CREATE_REQUIRED_FIELDS = ["title", "date", "start_time"]
DEFAULT_PLANNED_EVENT_DURATION_MINUTES = 180
DEFAULT_PLANNING_WINDOW_START_MINUTE = 9 * 60
DEFAULT_PLANNING_WINDOW_END_MINUTE = 20 * 60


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
        "description": _clean_optional_string(action.get("description")),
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


def _missing_create_field_answer(draft: dict[str, Any], missing: list[str]) -> str:
    title = draft.get("title") or "the meeting"
    if "title" in missing:
        return "i need a title before i can create that calendar event"
    if "date" in missing:
        return f"i need the day before i can schedule {title}"
    if "start_time" in missing:
        date_text = _format_display_date(str(draft.get("date") or ""))
        return f"i need the start time before i can schedule {title} on {date_text}"
    return "i need more event details before i can create that calendar event"


def _confirmation_answer(draft: dict[str, Any]) -> str:
    title = draft["title"]
    date_text = _format_display_date(draft["date"])
    time_text = _format_display_time(draft["start_time"])
    duration = int(draft.get("duration_minutes") or 30)
    location = draft.get("location")

    answer = f"ready to create {title} on {date_text} at {time_text} for {duration} minutes."
    if location:
        answer += f" location: {location}."
    answer += " k or okay confirms. no cancels."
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
            "answer": _missing_create_field_answer(draft, missing),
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


def _followup_adds_missing_fields(
    before: dict[str, Any],
    after: dict[str, Any],
    missing_fields: list[str],
) -> bool:
    for field in missing_fields:
        if not before.get(field) and after.get(field):
            return True
    return False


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
        description=draft.get("description"),
        attendees=draft.get("attendees"),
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
            raise CalendarUnsupportedQuery(text)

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

    updated = _merge_create_followup(draft, text)
    missing_fields = [
        field
        for field in session.get("missing_fields", [])
        if isinstance(field, str)
    ]
    if missing_fields and not _followup_adds_missing_fields(
        draft,
        updated,
        missing_fields,
    ):
        raise CalendarUnsupportedQuery(text)

    return _pending_create_response(sender_id=sender_id, draft=updated)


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


def _looks_like_auto_schedule_request(text: str) -> bool:
    normalized = text.lower()
    phrases = [
        "chunk in my calendar",
        "find a chunk",
        "find me a chunk",
        "find me time",
        "find time",
        "free block",
        "free chunk",
        "free time",
        "when i am free",
        "when i'm free",
    ]
    if any(phrase in normalized for phrase in phrases):
        return True
    return "consider travel" in normalized and "calendar" in normalized


def _planned_duration_minutes(text: str, action: dict[str, Any]) -> int:
    duration = action.get("duration_minutes")
    normalized = text.lower()
    if isinstance(duration, int) and duration > 30:
        return duration
    if any(word in normalized for word in ["costco", "travel", "ttc", "commute"]):
        return DEFAULT_PLANNED_EVENT_DURATION_MINUTES
    return 60


def _plan_create_event_response(
    text: str,
    *,
    sender_id: str | None,
    action: dict[str, Any],
) -> dict[str, Any]:
    draft = _create_draft_from_action(action)
    missing_without_time = [
        field for field in _missing_create_fields(draft) if field != "start_time"
    ]
    if missing_without_time:
        return _pending_create_response(sender_id=sender_id, draft=draft)

    target_date = date.fromisoformat(draft["date"])
    duration = _planned_duration_minutes(text, action)
    events_data = get_events_for_day(target_date)
    start_minute = _find_free_start_minute(
        events_data.get("events", []),
        duration_minutes=duration,
    )
    if start_minute is None:
        return {
            "ok": False,
            "intent": "calendar_plan_event",
            "answer": (
                f"i couldn't find a free {duration // 60}h block on "
                f"{_format_display_date(draft['date'])}"
            ),
            "data": {
                "date": draft["date"],
                "duration_minutes": duration,
                "events": events_data.get("events", []),
            },
        }

    draft["start_time"] = _minute_to_time(start_minute)
    draft["duration_minutes"] = duration
    draft["description"] = _planning_description(text, events_data.get("events", []))
    return _pending_create_response(sender_id=sender_id, draft=draft)


def _find_free_start_minute(
    events: list[dict[str, Any]],
    *,
    duration_minutes: int,
) -> int | None:
    busy = sorted(
        interval
        for event in events
        if (interval := _event_busy_interval_minutes(event)) is not None
    )

    candidate = DEFAULT_PLANNING_WINDOW_START_MINUTE
    for start, end in busy:
        if end <= candidate:
            continue
        if candidate + duration_minutes <= start:
            return candidate
        candidate = max(candidate, end)

    if candidate + duration_minutes <= DEFAULT_PLANNING_WINDOW_END_MINUTE:
        return candidate
    return None


def _event_busy_interval_minutes(event: dict[str, Any]) -> tuple[int, int] | None:
    if event.get("all_day"):
        return (DEFAULT_PLANNING_WINDOW_START_MINUTE, DEFAULT_PLANNING_WINDOW_END_MINUTE)

    start = _display_time_to_minute(event.get("start"))
    end = _display_time_to_minute(event.get("end"))
    if start is None or end is None:
        return None
    if end <= start:
        return None
    return (start, end)


def _display_time_to_minute(value: Any) -> int | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.strptime(value.strip(), "%I:%M %p")
    except ValueError:
        try:
            parsed = datetime.strptime(value.strip(), "%H:%M")
        except ValueError:
            return None
    return parsed.hour * 60 + parsed.minute


def _minute_to_time(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def _planning_description(text: str, events: list[dict[str, Any]]) -> str:
    lines = [
        "Created from TextYourMac planning request.",
        f"Original request: {text.strip()}",
        "Calendar availability was checked before choosing this block.",
    ]
    if "travel" in text.lower() or "ttc" in text.lower():
        lines.append("Travel time was included in the calendar block.")
    if events:
        lines.append(f"Existing events considered: {len(events)}.")
    return "\n".join(lines)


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
            if _looks_like_auto_schedule_request(text):
                return _plan_create_event_response(
                    text,
                    sender_id=sender_id,
                    action=action,
                )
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

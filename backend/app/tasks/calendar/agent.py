from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from app.tasks.calendar.client import calendar_timezone
from app.tasks.llm_client import create_structured_response


CALENDAR_ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "action": {
            "type": "string",
            "enum": [
                "next_event",
                "events_on_date",
                "count_events_on_date",
                "events_between",
                "count_events_between",
                "create_event_draft",
                "unsupported",
            ],
        },
        "date": {
            "type": ["string", "null"],
            "description": "YYYY-MM-DD date for date-specific actions, otherwise null.",
        },
        "start_date": {
            "type": ["string", "null"],
            "description": "Inclusive YYYY-MM-DD start date for range actions.",
        },
        "end_date": {
            "type": ["string", "null"],
            "description": "Exclusive YYYY-MM-DD end date for range actions.",
        },
        "period_label": {
            "type": ["string", "null"],
            "description": "Human label for range actions, like July 2026.",
        },
        "title": {
            "type": ["string", "null"],
            "description": "Event title for create-event drafts, otherwise null.",
        },
        "start_time": {
            "type": ["string", "null"],
            "description": "24-hour HH:MM start time for create-event drafts.",
        },
        "duration_minutes": {
            "type": ["integer", "null"],
            "description": "Event duration in minutes. Use 30 if unspecified.",
        },
        "location": {
            "type": ["string", "null"],
            "description": "Event location if supplied, otherwise null.",
        },
        "attendees": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Attendee names or emails mentioned by the user.",
        },
        "reason": {
            "type": "string",
        },
    },
    "required": [
        "action",
        "date",
        "start_date",
        "end_date",
        "period_label",
        "title",
        "start_time",
        "duration_minutes",
        "location",
        "attendees",
        "reason",
    ],
}


def _first_day_of_next_month(value: date) -> date:
    if value.month == 12:
        return date(value.year + 1, 1, 1)
    return date(value.year, value.month + 1, 1)


def _empty_action_payload(action_name: str) -> dict[str, Any]:
    return {
        "action": action_name,
        "date": None,
        "start_date": None,
        "end_date": None,
        "period_label": None,
        "title": None,
        "start_time": None,
        "duration_minutes": None,
        "location": None,
        "attendees": [],
        "reason": "",
    }


def _parse_date_text(user_text: str, today: date) -> str | None:
    normalized = user_text.lower()
    if "tomorrow" in normalized:
        return (today + timedelta(days=1)).isoformat()
    if "today" in normalized:
        return today.isoformat()

    iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", user_text)
    if iso_match:
        return iso_match.group(1)

    return None


def _parse_time_text(user_text: str) -> str | None:
    match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", user_text, re.I)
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


def _parse_24_hour_time(text: str) -> str | None:
    match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    if not match:
        return None
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def _parse_duration_minutes(user_text: str) -> int:
    match = re.search(r"\bfor\s+(\d+)\s*(minute|minutes|min|mins)\b", user_text, re.I)
    if match:
        return int(match.group(1))

    match = re.search(r"\bfor\s+(\d+)\s*(hour|hours|hr|hrs)\b", user_text, re.I)
    if match:
        return int(match.group(1)) * 60

    return 30


def _infer_create_title(user_text: str) -> str | None:
    named_value = _extract_named_event_title(user_text)
    if named_value:
        return named_value

    called_match = re.search(
        r"\bcalled\s+(.+?)(?:\s+(?:today|tomorrow|on|at|for)\b|$)",
        user_text,
        re.I,
    )
    if called_match:
        return called_match.group(1).strip(" .")

    with_match = re.search(
        r"\bwith\s+(.+?)(?:\s+(?:today|tomorrow|on|at|for)\b|$)",
        user_text,
        re.I,
    )
    if with_match:
        person = with_match.group(1).strip(" .")
        if person:
            return f"Meeting with {person}"

    if any(word in user_text.lower() for word in ["meeting", "event", "call"]):
        return "Meeting"

    return None


def _extract_named_event_title(user_text: str) -> str | None:
    match = re.search(
        r"\b(?:name\s+it|title\s+it|call\s+it|event\s+name|title)\s*:?\s*"
        r"(.+?)(?:\n|$)",
        user_text,
        re.I,
    )
    if not match:
        return None

    title = match.group(1).strip(" .")
    return title[:80] if title else None


def _extract_attendees(user_text: str) -> list[str]:
    return sorted(set(re.findall(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", user_text)))


def _infer_create_location(user_text: str) -> str | None:
    normalized = user_text.lower()
    if "costco" in normalized:
        return "Costco"

    match = re.search(
        r"\b(?:at|location:)\s+(.+?)(?:\s+(?:today|tomorrow|on|at|for)\b|$)",
        user_text,
        re.I,
    )
    if match:
        location = match.group(1).strip(" .")
        return location[:120] if location else None

    return None


def _labeled_value(user_text: str, label: str) -> str | None:
    pattern = rf"^\s*{re.escape(label)}:\s*(.+?)\s*$"
    match = re.search(pattern, user_text, re.I | re.M)
    if not match:
        return None

    value = match.group(1).strip()
    if not value or value.lower() in {"unknown", "null", "none"}:
        return None
    return value


def _parse_labeled_duration(user_text: str) -> int | None:
    raw = _labeled_value(user_text, "Duration minutes")
    if raw is None:
        return None
    try:
        duration = int(raw)
    except ValueError:
        return None
    return duration if duration > 0 else None


def _parse_extracted_event_context(user_text: str) -> dict[str, Any] | None:
    if "Extracted event fields:" not in user_text:
        return None

    raw_date = _labeled_value(user_text, "Date")
    parsed_date = None
    if raw_date and re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        parsed_date = raw_date

    raw_time = _labeled_value(user_text, "Start time")
    parsed_time = None
    if raw_time:
        parsed_time = _parse_24_hour_time(raw_time) or _parse_time_text(raw_time)

    event_fields = {
        "title": _labeled_value(user_text, "Title"),
        "date": parsed_date,
        "start_time": parsed_time,
        "duration_minutes": _parse_labeled_duration(user_text) or 30,
        "location": _labeled_value(user_text, "Location"),
        "reason": "User asked to create a calendar event from attached content.",
    }

    if any(event_fields.get(field) for field in ["title", "date", "start_time"]):
        return event_fields
    return None


def _looks_like_create_request(normalized: str) -> bool:
    create_words = ["create", "schedule", "add", "book", "put"]
    event_words = ["meeting", "event", "call", "appointment", "calendar"]
    return any(word in normalized for word in create_words) and any(
        word in normalized for word in event_words
    )


def _parse_common_calendar_action(
    user_text: str,
    today: date | None = None,
) -> dict[str, Any] | None:
    today = today or date.today()
    normalized = user_text.lower()
    wants_count = any(word in normalized for word in ["how many", "count"])

    if _looks_like_create_request(normalized):
        extracted_event = _parse_extracted_event_context(user_text)
        if extracted_event is not None:
            action = _empty_action_payload("create_event_draft")
            action.update(extracted_event)
            return action

        action = _empty_action_payload("create_event_draft")
        action.update(
            {
                "date": _parse_date_text(user_text, today),
                "title": _infer_create_title(user_text),
                "start_time": _parse_time_text(user_text),
                "duration_minutes": _parse_duration_minutes(user_text),
                "location": _infer_create_location(user_text),
                "attendees": _extract_attendees(user_text),
                "reason": "User asked to create a calendar event.",
            }
        )
        return action

    if "this month" in normalized:
        start = date(today.year, today.month, 1)
        end = _first_day_of_next_month(today)
        period_label = today.strftime("%B %Y")
        action = _empty_action_payload(
            "count_events_between" if wants_count else "events_between"
        )
        action.update(
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "period_label": period_label,
                "reason": f"User asked about meetings in {period_label}.",
            }
        )
        return {
            **action,
        }

    if "next 7 days" in normalized:
        start = today
        end = today + timedelta(days=7)
        action = _empty_action_payload(
            "count_events_between" if wants_count else "events_between"
        )
        action.update(
            {
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "period_label": "the next 7 days",
                "reason": "User asked about meetings in the next 7 days.",
            }
        )
        return action

    return None


def parse_calendar_action(user_text: str) -> dict[str, Any]:
    common_action = _parse_common_calendar_action(user_text)
    if common_action is not None:
        return common_action

    today = date.today().isoformat()
    timezone_name = str(calendar_timezone())
    instructions = f"""
You are the TextYourMac Calendar Agent.
Convert the user's calendar question into one safe JSON action.

Today is {today}. The user's timezone is {timezone_name}.

Allowed actions:
- next_event: for questions like "when is my next event?"
- events_on_date: for questions asking what is on the calendar for a date
- count_events_on_date: for questions asking how many meetings/events are on a date
- events_between: for questions asking what is on the calendar for a date range
- count_events_between: for questions asking how many meetings/events are in a date range
- create_event_draft: for requests to create, add, book, or schedule a calendar event
- unsupported: for anything that is not a read-only calendar lookup

Rules:
- Convert relative dates like today, tomorrow, next Friday, or two weeks from now
  into absolute YYYY-MM-DD dates.
- For date actions, set date and use null for start_date/end_date/period_label.
- For range actions, set start_date inclusive, end_date exclusive, and period_label.
- For create_event_draft, extract title, date, start_time, duration_minutes,
  location, and attendees. Use 30 minutes if no duration is supplied.
- Phrases like "name it:", "title it:", or "call it:" provide the event title.
- Email addresses after words like invite/add/include are attendees.
- If the user asks to find a free chunk/free block/time in the calendar, create
  an event draft with the known title/date/location/attendees and null
  start_time. The calendar service will choose the free slot from real events.
- The user text may include labeled attachment context from the media
  understanding layer. Treat those labeled extracted fields as user-provided
  context.
- Use null for unknown scalar fields and [] for attendees.
- Do not choose update or delete actions yet. Use unsupported for update/delete.
- Do not actually create, edit, delete, invite, RSVP, or schedule calendar events.
- If the user asks about non-calendar work, choose unsupported.
""".strip()

    return create_structured_response(
        instructions=instructions,
        user_text=user_text,
        schema_name="calendar_action",
        schema=CALENDAR_ACTION_SCHEMA,
    )

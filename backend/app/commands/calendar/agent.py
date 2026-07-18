from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.commands.calendar.client import calendar_timezone
from app.commands.llm_client import create_structured_response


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
        "reason": {
            "type": "string",
        },
    },
    "required": ["action", "date", "start_date", "end_date", "period_label", "reason"],
}


def _first_day_of_next_month(value: date) -> date:
    if value.month == 12:
        return date(value.year + 1, 1, 1)
    return date(value.year, value.month + 1, 1)


def _parse_common_calendar_action(
    user_text: str,
    today: date | None = None,
) -> dict[str, Any] | None:
    today = today or date.today()
    normalized = user_text.lower()
    wants_count = any(word in normalized for word in ["how many", "count"])

    if "this month" in normalized:
        start = date(today.year, today.month, 1)
        end = _first_day_of_next_month(today)
        period_label = today.strftime("%B %Y")
        return {
            "action": "count_events_between" if wants_count else "events_between",
            "date": None,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "period_label": period_label,
            "reason": f"User asked about meetings in {period_label}.",
        }

    if "next 7 days" in normalized:
        start = today
        end = today + timedelta(days=7)
        return {
            "action": "count_events_between" if wants_count else "events_between",
            "date": None,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "period_label": "the next 7 days",
            "reason": "User asked about meetings in the next 7 days.",
        }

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
- unsupported: for anything that is not a read-only calendar lookup

Rules:
- Convert relative dates like today, tomorrow, next Friday, or two weeks from now
  into absolute YYYY-MM-DD dates.
- For date actions, set date and use null for start_date/end_date/period_label.
- For range actions, set start_date inclusive, end_date exclusive, and period_label.
- Use null for date/start_date/end_date/period_label when action is next_event or unsupported.
- Do not create, edit, delete, invite, RSVP, or schedule calendar events.
- If the user asks about non-calendar work, choose unsupported.
""".strip()

    return create_structured_response(
        instructions=instructions,
        user_text=user_text,
        schema_name="calendar_action",
        schema=CALENDAR_ACTION_SCHEMA,
    )

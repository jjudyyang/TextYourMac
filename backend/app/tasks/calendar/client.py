import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from app.env import load_backend_env


load_backend_env()

GOOGLE_EVENTS_URL = (
    "https://www.googleapis.com/calendar/v3/calendars/{calendar_id}/events"
)
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
WRITE_CALENDAR_SCOPES = {
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/calendar.events",
}
PROJECT_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_TOKEN_PATH = PROJECT_ROOT / "google-calendar-token.json"


class CalendarError(Exception):
    pass


class CalendarConfigError(CalendarError):
    pass


class CalendarApiError(CalendarError):
    pass


def _calendar_id() -> str:
    return os.getenv("GOOGLE_CALENDAR_ID", "primary").strip() or "primary"


def calendar_timezone() -> ZoneInfo:
    timezone_name = os.getenv("GOOGLE_CALENDAR_TIMEZONE", "America/Toronto")
    return ZoneInfo(timezone_name)


def _token_path() -> Path:
    raw_path = os.getenv("GOOGLE_CALENDAR_TOKEN_PATH")
    if raw_path and raw_path.strip():
        return Path(raw_path).expanduser()
    return DEFAULT_TOKEN_PATH


def _load_token_file() -> dict[str, Any]:
    token_path = _token_path()
    if not token_path.exists():
        raise CalendarConfigError(
            "GOOGLE_CALENDAR_ACCESS_TOKEN or google-calendar-token.json is required"
        )
    return json.loads(token_path.read_text())


def _save_token_file(token_data: dict[str, Any]) -> None:
    token_path = _token_path()
    token_path.write_text(json.dumps(token_data, indent=2, sort_keys=True))


def _parse_expiry(token_data: dict[str, Any]) -> datetime | None:
    expiry = token_data.get("expiry") or token_data.get("expires_at")
    if not isinstance(expiry, str) or not expiry:
        return None
    try:
        return datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    except ValueError:
        return None


def _token_is_valid(token_data: dict[str, Any]) -> bool:
    token = token_data.get("token") or token_data.get("access_token")
    if not token:
        return False

    expiry = _parse_expiry(token_data)
    if expiry is None:
        return True

    return expiry > datetime.now(timezone.utc) + timedelta(minutes=2)


def _refresh_access_token(token_data: dict[str, Any]) -> dict[str, Any]:
    refresh_token = token_data.get("refresh_token")
    client_id = token_data.get("client_id") or os.getenv("GOOGLE_CALENDAR_CLIENT_ID")
    client_secret = token_data.get("client_secret") or os.getenv(
        "GOOGLE_CALENDAR_CLIENT_SECRET"
    )

    if not refresh_token or not client_id or not client_secret:
        raise CalendarConfigError(
            "Google Calendar token is expired and refresh credentials are missing"
        )

    response = requests.post(
        GOOGLE_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if not response.ok:
        raise CalendarApiError(
            f"Google token refresh failed with {response.status_code}: {response.text}"
        )

    refreshed = response.json()
    expires_in = int(refreshed.get("expires_in", 3600))
    token_data["token"] = refreshed["access_token"]
    token_data["access_token"] = refreshed["access_token"]
    token_data["expiry"] = (
        datetime.now(timezone.utc) + timedelta(seconds=expires_in)
    ).isoformat()
    _save_token_file(token_data)
    return token_data


def _access_token() -> str:
    env_token = os.getenv("GOOGLE_CALENDAR_ACCESS_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    token_data = _load_token_file()
    if not _token_is_valid(token_data):
        token_data = _refresh_access_token(token_data)

    token = token_data.get("token") or token_data.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise CalendarConfigError("Google Calendar access token is missing")
    return token.strip()


def _ensure_write_scope() -> None:
    env_token = os.getenv("GOOGLE_CALENDAR_ACCESS_TOKEN")
    if env_token and env_token.strip():
        return

    token_data = _load_token_file()
    scopes = token_data.get("scopes") or []
    if not isinstance(scopes, list):
        scopes = []

    if not any(scope in WRITE_CALENDAR_SCOPES for scope in scopes):
        raise CalendarConfigError(
            "Google Calendar write access is not connected. "
            "Run `uv run python scripts/google_calendar_auth.py` again."
        )


def _rfc3339(value: datetime) -> str:
    return value.isoformat()


def day_bounds(target_date: date) -> tuple[datetime, datetime]:
    tz = calendar_timezone()
    start = datetime.combine(target_date, datetime.min.time(), tzinfo=tz)
    end = start + timedelta(days=1)
    return start, end


def _format_time(raw: dict[str, Any]) -> tuple[str | None, bool]:
    start = raw.get("dateTime")
    if isinstance(start, str):
        parsed = datetime.fromisoformat(start.replace("Z", "+00:00"))
        return parsed.astimezone(calendar_timezone()).strftime("%-I:%M %p"), False

    all_day = raw.get("date")
    if isinstance(all_day, str):
        return all_day, True

    return None, False


def _normalize_event(event: dict[str, Any]) -> dict[str, Any]:
    start, all_day = _format_time(event.get("start", {}))
    end, _ = _format_time(event.get("end", {}))
    return {
        "id": event.get("id"),
        "title": event.get("summary") or "Untitled event",
        "start": start,
        "end": end,
        "all_day": all_day,
        "html_link": event.get("htmlLink"),
    }


def list_events_between(
    start: datetime,
    end: datetime | None = None,
    max_results: int = 20,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "timeMin": _rfc3339(start),
        "singleEvents": "true",
        "orderBy": "startTime",
        "maxResults": max_results,
        "timeZone": str(calendar_timezone()),
    }
    if end is not None:
        params["timeMax"] = _rfc3339(end)

    response = requests.get(
        GOOGLE_EVENTS_URL.format(calendar_id=quote(_calendar_id(), safe="")),
        headers={"Authorization": f"Bearer {_access_token()}"},
        params=params,
        timeout=30,
    )
    if not response.ok:
        raise CalendarApiError(
            f"Google Calendar API returned {response.status_code}: {response.text}"
        )

    return [_normalize_event(event) for event in response.json().get("items", [])]


def get_events_for_day(target_date: date) -> dict[str, Any]:
    start, end = day_bounds(target_date)
    events = list_events_between(start, end)
    return {
        "date": target_date.isoformat(),
        "events": events,
    }


def get_events_between_dates(
    start_date: date,
    end_date: date,
    max_results: int = 250,
) -> dict[str, Any]:
    if end_date <= start_date:
        raise CalendarConfigError("Calendar range end date must be after start date")

    tz = calendar_timezone()
    start = datetime.combine(start_date, datetime.min.time(), tzinfo=tz)
    end = datetime.combine(end_date, datetime.min.time(), tzinfo=tz)
    events = list_events_between(start, end, max_results=max_results)
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "events": events,
    }


def create_event(
    *,
    title: str,
    start: datetime,
    end: datetime,
    location: str | None = None,
    description: str | None = None,
    attendees: list[str] | None = None,
) -> dict[str, Any]:
    _ensure_write_scope()

    timezone_name = str(calendar_timezone())
    event_body: dict[str, Any] = {
        "summary": title,
        "start": {
            "dateTime": start.isoformat(),
            "timeZone": timezone_name,
        },
        "end": {
            "dateTime": end.isoformat(),
            "timeZone": timezone_name,
        },
    }
    if location:
        event_body["location"] = location
    if description:
        event_body["description"] = description
    clean_attendees = [
        {"email": attendee.strip()}
        for attendee in attendees or []
        if isinstance(attendee, str) and attendee.strip()
    ]
    if clean_attendees:
        event_body["attendees"] = clean_attendees

    response = requests.post(
        GOOGLE_EVENTS_URL.format(calendar_id=quote(_calendar_id(), safe="")),
        headers={"Authorization": f"Bearer {_access_token()}"},
        params={"sendUpdates": "all" if clean_attendees else "none"},
        json=event_body,
        timeout=30,
    )
    if not response.ok:
        raise CalendarApiError(
            f"Google Calendar API returned {response.status_code}: {response.text}"
        )

    return _normalize_event(response.json())


def get_next_event() -> dict[str, Any]:
    events = list_events_between(
        datetime.now(calendar_timezone()),
        None,
        max_results=1,
    )
    return {
        "events": events,
        "event": events[0] if events else None,
    }


def get_events_two_weeks_from_now():
    return get_events_for_day(date.today() + timedelta(days=14))

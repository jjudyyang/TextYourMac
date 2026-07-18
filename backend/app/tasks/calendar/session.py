"""In-memory calendar workflow sessions."""

from __future__ import annotations

from copy import deepcopy
from threading import Lock
from typing import Any


DEFAULT_SESSION_ID = "default"

_sessions: dict[str, dict[str, Any]] = {}
_lock = Lock()


def normalize_session_id(sender_id: str | None) -> str:
    if isinstance(sender_id, str) and sender_id.strip():
        return sender_id.strip()
    return DEFAULT_SESSION_ID


def get_calendar_session(sender_id: str | None) -> dict[str, Any] | None:
    session_id = normalize_session_id(sender_id)
    with _lock:
        session = _sessions.get(session_id)
        return deepcopy(session) if session else None


def set_calendar_session(sender_id: str | None, session: dict[str, Any]) -> None:
    session_id = normalize_session_id(sender_id)
    with _lock:
        _sessions[session_id] = deepcopy(session)


def clear_calendar_session(sender_id: str | None) -> None:
    session_id = normalize_session_id(sender_id)
    with _lock:
        _sessions.pop(session_id, None)


def clear_all_calendar_sessions() -> None:
    with _lock:
        _sessions.clear()


def has_calendar_session(sender_id: str | None) -> bool:
    session_id = normalize_session_id(sender_id)
    with _lock:
        return session_id in _sessions

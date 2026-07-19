"""In-memory conversation history for short follow-up questions."""

from __future__ import annotations

import os
from copy import deepcopy
from threading import Lock
from typing import Any


DEFAULT_SESSION_ID = "default"
DEFAULT_MAX_TURNS = 8

_histories: dict[str, list[dict[str, Any]]] = {}
_lock = Lock()


def normalize_session_id(sender_id: str | None) -> str:
    if isinstance(sender_id, str) and sender_id.strip():
        return sender_id.strip()
    return DEFAULT_SESSION_ID


def get_conversation_history(sender_id: str | None) -> list[dict[str, Any]]:
    session_id = normalize_session_id(sender_id)
    with _lock:
        return deepcopy(_histories.get(session_id, []))


def append_conversation_turn(
    sender_id: str | None,
    *,
    user_text: str,
    assistant_text: str,
    intent: str,
) -> None:
    clean_user_text = str(user_text or "").strip()
    clean_assistant_text = str(assistant_text or "").strip()
    if not clean_user_text and not clean_assistant_text:
        return

    turn = {
        "user": clean_user_text,
        "assistant": clean_assistant_text,
        "intent": intent,
    }
    session_id = normalize_session_id(sender_id)
    with _lock:
        history = _histories.setdefault(session_id, [])
        history.append(turn)
        max_turns = _max_turns()
        if len(history) > max_turns:
            del history[: len(history) - max_turns]


def clear_conversation_history(sender_id: str | None) -> None:
    session_id = normalize_session_id(sender_id)
    with _lock:
        _histories.pop(session_id, None)


def clear_all_conversation_histories() -> None:
    with _lock:
        _histories.clear()


def _max_turns() -> int:
    raw = os.getenv("CONVERSATION_MEMORY_TURNS")
    if not raw:
        return DEFAULT_MAX_TURNS
    try:
        value = int(raw)
    except ValueError:
        return DEFAULT_MAX_TURNS
    return max(1, value)

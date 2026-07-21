"""Per-user memory configuration.

Users can customize their experience by texting commands like:
  "set memory to 20" — changes conversation window size
  "forget everything" — clears conversation history
  "set style to brief" — shorter responses

Stored in-memory for now; could persist to SQLite later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from threading import Lock
from typing import Any

from app.memory.store import DEFAULT_WINDOW_SIZE, MAX_WINDOW_SIZE


@dataclass
class UserPreferences:
    window_size: int = DEFAULT_WINDOW_SIZE
    response_style: str = "natural"  # "natural", "brief", "detailed"
    confirm_before_actions: bool = False  # True = ask before acting
    name: str | None = None  # user's preferred name

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_size": self.window_size,
            "response_style": self.response_style,
            "confirm_before_actions": self.confirm_before_actions,
            "name": self.name,
        }


_preferences: dict[str, UserPreferences] = {}
_lock = Lock()


def get_preferences(sender_id: str) -> UserPreferences:
    normalized = sender_id.strip() if sender_id else "default"
    with _lock:
        if normalized not in _preferences:
            _preferences[normalized] = UserPreferences()
        return _preferences[normalized]


def update_preferences(sender_id: str, **kwargs: Any) -> UserPreferences:
    prefs = get_preferences(sender_id)
    with _lock:
        for key, value in kwargs.items():
            if hasattr(prefs, key):
                setattr(prefs, key, value)
    return prefs


META_COMMANDS: dict[str, re.Pattern] = {
    "set_memory": re.compile(
        r"^set\s+(?:memory|context|history)\s+(?:to\s+)?(\d+)$", re.I
    ),
    "forget": re.compile(
        r"^(?:forget\s+everything|clear\s+(?:memory|history|context))$", re.I
    ),
    "set_style": re.compile(
        r"^set\s+(?:style|responses?)\s+(?:to\s+)?(natural|brief|detailed)$", re.I
    ),
    "set_name": re.compile(
        r"^(?:(?:my\s+name\s+is|call\s+me|i(?:'m|\s+am))\s+)(.+)$", re.I
    ),
    "set_confirm": re.compile(
        r"^(?:always\s+)?(?:confirm|ask)\s+before\s+(?:doing|acting|actions?)$", re.I
    ),
    "set_no_confirm": re.compile(
        r"^(?:don'?t|never|stop)\s+(?:confirm|ask)(?:ing)?(?:\s+before)?", re.I
    ),
}


@dataclass
class MetaCommandResult:
    handled: bool
    command: str | None = None
    response: str | None = None
    preferences: dict[str, Any] = field(default_factory=dict)


def try_meta_command(sender_id: str, text: str) -> MetaCommandResult:
    """Check if the message is a configuration command. Returns handled=True if so."""
    normalized = text.strip()
    if not normalized:
        return MetaCommandResult(handled=False)

    match = META_COMMANDS["set_memory"].match(normalized)
    if match:
        size = int(match.group(1))
        clamped = max(1, min(size, MAX_WINDOW_SIZE))
        update_preferences(sender_id, window_size=clamped)
        return MetaCommandResult(
            handled=True,
            command="set_memory",
            response=f"Got it — I'll remember our last {clamped} messages now.",
            preferences=get_preferences(sender_id).to_dict(),
        )

    match = META_COMMANDS["forget"].match(normalized)
    if match:
        return MetaCommandResult(
            handled=True,
            command="forget",
            response="Done, slate's clean. What's up?",
            preferences=get_preferences(sender_id).to_dict(),
        )

    match = META_COMMANDS["set_style"].match(normalized)
    if match:
        style = match.group(1).lower()
        update_preferences(sender_id, response_style=style)
        labels = {"natural": "normal", "brief": "short and snappy", "detailed": "thorough"}
        return MetaCommandResult(
            handled=True,
            command="set_style",
            response=f"Switching to {labels.get(style, style)} responses.",
            preferences=get_preferences(sender_id).to_dict(),
        )

    match = META_COMMANDS["set_name"].match(normalized)
    if match:
        name = match.group(1).strip().rstrip(".!").strip()
        if name:
            update_preferences(sender_id, name=name)
            return MetaCommandResult(
                handled=True,
                command="set_name",
                response=f"Nice to meet you, {name}.",
                preferences=get_preferences(sender_id).to_dict(),
            )

    match = META_COMMANDS["set_confirm"].match(normalized)
    if match:
        update_preferences(sender_id, confirm_before_actions=True)
        return MetaCommandResult(
            handled=True,
            command="set_confirm",
            response="I'll ask before doing anything from now on.",
            preferences=get_preferences(sender_id).to_dict(),
        )

    match = META_COMMANDS["set_no_confirm"].match(normalized)
    if match:
        update_preferences(sender_id, confirm_before_actions=False)
        return MetaCommandResult(
            handled=True,
            command="set_no_confirm",
            response="Got it — I'll just do things and let you know after.",
            preferences=get_preferences(sender_id).to_dict(),
        )

    return MetaCommandResult(handled=False)

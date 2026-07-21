"""Conversation memory store.

Keeps a sliding window of messages per sender so the LLM router has context
about what was said recently. Configurable per-user via memory/config.py.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import asdict, dataclass, field
from threading import Lock
from typing import Any


DEFAULT_WINDOW_SIZE = 10
MAX_WINDOW_SIZE = 50


@dataclass(frozen=True)
class Message:
    role: str  # "user" or "assistant"
    text: str
    timestamp: float = field(default_factory=time.time)
    intent: str | None = None
    tool_used: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_llm_message(self) -> dict[str, str]:
        return {"role": self.role, "content": self.text}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Conversation:
    """A single sender's conversation history."""

    def __init__(self, sender_id: str, window_size: int = DEFAULT_WINDOW_SIZE) -> None:
        self.sender_id = sender_id
        self.window_size = min(window_size, MAX_WINDOW_SIZE)
        self._messages: deque[Message] = deque(maxlen=self.window_size)
        self._created_at = time.time()
        self._last_active = time.time()

    @property
    def last_active(self) -> float:
        return self._last_active

    @property
    def messages(self) -> list[Message]:
        return list(self._messages)

    def add(self, message: Message) -> None:
        self._messages.append(message)
        self._last_active = time.time()

    def add_user_message(self, text: str, **metadata: Any) -> None:
        self.add(Message(role="user", text=text, metadata=metadata))

    def add_assistant_message(
        self,
        text: str,
        intent: str | None = None,
        tool_used: str | None = None,
        **metadata: Any,
    ) -> None:
        self.add(Message(
            role="assistant",
            text=text,
            intent=intent,
            tool_used=tool_used,
            metadata=metadata,
        ))

    def to_llm_messages(self) -> list[dict[str, str]]:
        return [msg.to_llm_message() for msg in self._messages]

    def summary_context(self) -> str:
        """One-paragraph summary for injecting into a system prompt."""
        if not self._messages:
            return ""
        lines = []
        for msg in self._messages:
            prefix = "User" if msg.role == "user" else "You"
            lines.append(f"{prefix}: {msg.text}")
        return "\n".join(lines)

    def resize(self, new_size: int) -> None:
        clamped = max(1, min(new_size, MAX_WINDOW_SIZE))
        if clamped == self.window_size:
            return
        self.window_size = clamped
        old = list(self._messages)
        self._messages = deque(old[-clamped:], maxlen=clamped)

    def clear(self) -> None:
        self._messages.clear()

    def __len__(self) -> int:
        return len(self._messages)


class ConversationStore:
    """Thread-safe store for all active conversations."""

    def __init__(self, default_window_size: int = DEFAULT_WINDOW_SIZE) -> None:
        self.default_window_size = default_window_size
        self._conversations: dict[str, Conversation] = {}
        self._lock = Lock()

    def get(self, sender_id: str) -> Conversation:
        normalized = _normalize_sender(sender_id)
        with self._lock:
            if normalized not in self._conversations:
                self._conversations[normalized] = Conversation(
                    normalized,
                    window_size=self.default_window_size,
                )
            return self._conversations[normalized]

    def get_or_none(self, sender_id: str) -> Conversation | None:
        normalized = _normalize_sender(sender_id)
        with self._lock:
            return self._conversations.get(normalized)

    def clear(self, sender_id: str) -> None:
        normalized = _normalize_sender(sender_id)
        with self._lock:
            self._conversations.pop(normalized, None)

    def clear_all(self) -> None:
        with self._lock:
            self._conversations.clear()

    def set_window_size(self, sender_id: str, size: int) -> None:
        conversation = self.get(sender_id)
        conversation.resize(size)

    def active_count(self) -> int:
        with self._lock:
            return len(self._conversations)

    def prune_inactive(self, max_age_seconds: float = 3600) -> int:
        """Remove conversations that haven't been active in max_age_seconds."""
        cutoff = time.time() - max_age_seconds
        removed = 0
        with self._lock:
            stale = [
                sid for sid, conv in self._conversations.items()
                if conv.last_active < cutoff
            ]
            for sid in stale:
                del self._conversations[sid]
                removed += 1
        return removed


def _normalize_sender(sender_id: str) -> str:
    if isinstance(sender_id, str) and sender_id.strip():
        return sender_id.strip()
    return "default"


conversation_store = ConversationStore()

"""Shared reply-shaping rules for iMessage-facing answers."""

from __future__ import annotations

import re


QUESTION_FOLLOWUP_PREFIXES = (
    "can i ",
    "could i ",
    "do you want",
    "need me to",
    "shall i ",
    "should i ",
    "tell me ",
    "want ",
    "want me ",
    "what day ",
    "what do you want",
    "what else ",
    "what should i ",
    "what time ",
    "what would you like",
    "when should ",
    "which ",
    "would you like",
)

CONFIRMATION_QUESTION_PREFIXES = (
    "create ",
)


def apply_reply_policy(answer: str) -> str:
    """Remove follow-up questions from assistant replies."""
    cleaned = str(answer or "").strip()
    if not cleaned:
        return cleaned

    cleaned = _remove_followup_questions(cleaned)
    return cleaned or "i need more detail to finish that"


def _remove_followup_questions(answer: str) -> str:
    kept: list[str] = []
    for sentence in _split_sentences(answer):
        if _looks_like_confirmation_question(sentence):
            kept.append(sentence[:-1].rstrip() + ".")
            continue
        if _looks_like_followup_question(sentence):
            continue
        kept.append(sentence)
    return " ".join(kept).strip()


def _split_sentences(answer: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?])\s+", answer) if part.strip()]


def _looks_like_followup_question(sentence: str) -> bool:
    normalized = sentence.lower().strip()
    return normalized.endswith("?") and any(
        normalized.startswith(prefix) for prefix in QUESTION_FOLLOWUP_PREFIXES
    )


def _looks_like_confirmation_question(sentence: str) -> bool:
    normalized = sentence.lower().strip()
    return normalized.endswith("?") and any(
        normalized.startswith(prefix) for prefix in CONFIRMATION_QUESTION_PREFIXES
    )

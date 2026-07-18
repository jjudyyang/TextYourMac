"""Typed request/response shapes for audio endpoints."""

from __future__ import annotations

from typing import TypedDict


class AudioSynthesisRequest(TypedDict, total=False):
    text: str
    voice: str
    format: str


class AudioTranscriptionRequest(TypedDict, total=False):
    audio: str
    language: str

"""Build command context from text plus attachments before routing."""

from __future__ import annotations

import base64
import mimetypes
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from app.commands.llm_client import (
    LLMConfigError,
    LLMError,
    create_multimodal_structured_response,
)


CONTEXT_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "kind": {
            "type": "string",
            "enum": [
                "event_poster",
                "note",
                "receipt",
                "document",
                "screenshot",
                "unknown",
            ],
        },
        "summary": {"type": "string"},
        "text": {
            "type": ["string", "null"],
            "description": "Visible OCR text if useful, otherwise null.",
        },
        "title": {
            "type": ["string", "null"],
            "description": "Event title, note title, receipt merchant, or document title.",
        },
        "date": {
            "type": ["string", "null"],
            "description": "YYYY-MM-DD date if clearly visible, otherwise null.",
        },
        "start_time": {
            "type": ["string", "null"],
            "description": "24-hour HH:MM start time if clearly visible.",
        },
        "end_time": {
            "type": ["string", "null"],
            "description": "24-hour HH:MM end time if clearly visible.",
        },
        "duration_minutes": {
            "type": ["integer", "null"],
            "description": "Duration in minutes if clearly inferable.",
        },
        "location": {
            "type": ["string", "null"],
            "description": "Physical or virtual location if visible.",
        },
        "url": {
            "type": ["string", "null"],
            "description": "URL or handle visible in the media if relevant.",
        },
        "confidence": {
            "type": "string",
            "enum": ["low", "medium", "high"],
        },
        "tool_hints": {
            "type": "array",
            "items": {
                "type": "string",
                "enum": ["calendar", "notion", "local_system", "desktop_agent"],
            },
        },
        "reason": {"type": "string"},
    },
    "required": [
        "kind",
        "summary",
        "text",
        "title",
        "date",
        "start_time",
        "end_time",
        "duration_minutes",
        "location",
        "url",
        "confidence",
        "tool_hints",
        "reason",
    ],
}

IMAGE_MIME_PREFIX = "image/"
DEFAULT_MAX_IMAGE_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class AttachmentRef:
    path: str
    mime_type: str | None = None
    uti: str | None = None
    total_bytes: int | None = None


@dataclass(frozen=True)
class ContentItem:
    type: str
    path: str
    mime_type: str | None
    extracted: dict[str, Any] | None = None
    error: str | None = None

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PreparedCommandContext:
    user_text: str
    query_text: str
    content: str | None
    content_items: list[dict[str, Any]]
    tool_hints: list[str]


def prepare_command_context(
    *,
    user_text: str,
    content: str | None = None,
    attachments: Any = None,
) -> PreparedCommandContext:
    clean_text = str(user_text or "").strip()
    attachment_refs = normalize_attachments(attachments)
    content_items = [
        item.to_payload()
        for item in understand_attachments(attachment_refs, user_text=clean_text)
    ]
    tool_hints = _tool_hints_from_content_items(content_items)

    if content_items:
        query_text = _compose_query_text(clean_text, content_items)
    else:
        query_text = clean_text

    return PreparedCommandContext(
        user_text=clean_text,
        query_text=query_text,
        content=content,
        content_items=content_items,
        tool_hints=tool_hints,
    )


def normalize_attachments(raw_attachments: Any) -> list[AttachmentRef]:
    if raw_attachments is None:
        return []

    if not isinstance(raw_attachments, list):
        raw_attachments = [raw_attachments]

    attachments: list[AttachmentRef] = []
    for raw in raw_attachments:
        attachment = _attachment_from_raw(raw)
        if attachment is not None:
            attachments.append(attachment)
    return attachments


def understand_attachments(
    attachments: list[AttachmentRef],
    *,
    user_text: str,
) -> list[ContentItem]:
    items: list[ContentItem] = []
    for attachment in attachments:
        if not _looks_like_image(attachment):
            items.append(
                ContentItem(
                    type="file",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    extracted={
                        "kind": "unknown",
                        "summary": "Attachment is not an image, so it was not analyzed.",
                        "confidence": "low",
                        "tool_hints": [],
                    },
                    error="unsupported_attachment_type",
                )
            )
            continue

        if not _context_builder_enabled():
            items.append(
                ContentItem(
                    type="image",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    error="context_builder_disabled",
                )
            )
            continue

        try:
            extracted = _extract_image_context(attachment, user_text=user_text)
        except LLMConfigError as exc:
            items.append(
                ContentItem(
                    type="image",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    error=str(exc),
                )
            )
            continue
        except (OSError, ValueError, LLMError) as exc:
            items.append(
                ContentItem(
                    type="image",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    error=str(exc),
                )
            )
            continue

        items.append(
            ContentItem(
                type="image",
                path=attachment.path,
                mime_type=attachment.mime_type,
                extracted=_normalize_extraction(extracted),
            )
        )
    return items


def _attachment_from_raw(raw: Any) -> AttachmentRef | None:
    if isinstance(raw, str):
        path = _normalize_path(raw)
        return AttachmentRef(path=path, mime_type=_guess_mime_type(path))

    if not isinstance(raw, dict):
        return None

    raw_path = raw.get("path") or raw.get("filename")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None

    path = _normalize_path(raw_path)
    mime_type = raw.get("mime_type") or raw.get("mime")
    if not isinstance(mime_type, str) or not mime_type.strip():
        mime_type = _guess_mime_type(path)

    total_bytes = raw.get("total_bytes")
    if not isinstance(total_bytes, int):
        total_bytes = None

    uti = raw.get("uti")
    if not isinstance(uti, str) or not uti.strip():
        uti = None

    return AttachmentRef(
        path=path,
        mime_type=mime_type.strip() if isinstance(mime_type, str) else None,
        uti=uti,
        total_bytes=total_bytes,
    )


def _normalize_path(raw_path: str) -> str:
    value = raw_path.strip().strip("\"'")
    if value.startswith("file://"):
        parsed = urlparse(value)
        value = unquote(parsed.path)
    return str(Path(value).expanduser())


def _guess_mime_type(path: str) -> str | None:
    guessed, _ = mimetypes.guess_type(path)
    return guessed


def _looks_like_image(attachment: AttachmentRef) -> bool:
    if attachment.mime_type and attachment.mime_type.startswith(IMAGE_MIME_PREFIX):
        return True
    extension = Path(attachment.path).suffix.lower()
    return extension in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".heic", ".heif"}


def _context_builder_enabled() -> bool:
    raw = os.getenv(
        "CONTEXT_BUILDER_ENABLED",
        os.getenv("MEDIA_UNDERSTANDING_ENABLED", "true"),
    ).strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _max_image_bytes() -> int:
    raw = os.getenv(
        "CONTEXT_BUILDER_MAX_IMAGE_BYTES",
        os.getenv("MEDIA_UNDERSTANDING_MAX_IMAGE_BYTES"),
    )
    if not raw:
        return DEFAULT_MAX_IMAGE_BYTES
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_MAX_IMAGE_BYTES


def _extract_image_context(
    attachment: AttachmentRef,
    *,
    user_text: str,
) -> dict[str, Any]:
    path = Path(attachment.path)
    if not path.exists():
        raise ValueError(f"attachment not found: {path}")
    if not path.is_file():
        raise ValueError(f"attachment is not a file: {path}")

    size = path.stat().st_size
    if size > _max_image_bytes():
        raise ValueError(f"attachment is too large for media understanding: {size} bytes")

    mime_type = attachment.mime_type or _guess_mime_type(str(path)) or "image/jpeg"
    image_url = _image_data_url(path, mime_type)

    prompt = (
        "User text:\n"
        f"{user_text or '(no text supplied)'}\n\n"
        "Read the attached image for downstream personal automation. Extract only "
        "visible or strongly implied facts. If this is an event poster, fill the "
        "calendar fields with YYYY-MM-DD dates and HH:MM 24-hour local times. Use "
        "null when a field is not clearly present."
    )

    return create_multimodal_structured_response(
        instructions=_context_builder_instructions(),
        user_text=prompt,
        image_urls=[image_url],
        schema_name="context_extraction",
        schema=CONTEXT_EXTRACTION_SCHEMA,
    )


def _image_data_url(path: Path, mime_type: str) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def _context_builder_instructions() -> str:
    return """
You are the TextYourMac Context Builder.
Your job is to extract compact structured context from message attachments for
downstream routing and agents. You do not choose or execute the final action.

Rules:
- Extract only what is visible or strongly implied by the image.
- Prefer null over guessing.
- Use YYYY-MM-DD for dates.
- Use HH:MM 24-hour time for start_time and end_time.
- If the image is an event poster, set kind to event_poster and include calendar
  in tool_hints.
- If the image looks like notes, a document, or text the user may want saved,
  include notion in tool_hints.
- Keep OCR text concise and useful, not a full transcript unless it is short.
""".strip()


def _normalize_extraction(extracted: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(extracted)
    if normalized.get("kind") == "event_poster":
        hints = normalized.get("tool_hints")
        if not isinstance(hints, list):
            hints = []
        if "calendar" not in hints:
            hints.append("calendar")
        normalized["tool_hints"] = hints
    return normalized


def _tool_hints_from_content_items(content_items: list[dict[str, Any]]) -> list[str]:
    hints: list[str] = []
    for item in content_items:
        extracted = item.get("extracted")
        if not isinstance(extracted, dict):
            continue

        if extracted.get("kind") == "event_poster" and "calendar" not in hints:
            hints.append("calendar")

        raw_hints = extracted.get("tool_hints")
        if isinstance(raw_hints, list):
            for hint in raw_hints:
                if isinstance(hint, str) and hint not in hints:
                    hints.append(hint)
    return hints


def _compose_query_text(
    user_text: str,
    content_items: list[dict[str, Any]],
) -> str:
    parts = [f"User asked: {user_text or 'Please handle the attached content.'}"]
    for index, item in enumerate(content_items, start=1):
        parts.append(_format_content_item(index, item))
    return "\n\n".join(part for part in parts if part.strip())


def _format_content_item(index: int, item: dict[str, Any]) -> str:
    item_type = str(item.get("type") or "attachment")
    mime_type = item.get("mime_type")
    header = f"Attached content item {index}: {item_type}"
    if isinstance(mime_type, str) and mime_type:
        header += f" ({mime_type})"

    extracted = item.get("extracted")
    if not isinstance(extracted, dict):
        error = item.get("error")
        if isinstance(error, str) and error:
            return f"{header}\nExtraction error: {error}"
        return header

    kind = str(extracted.get("kind") or "unknown")
    lines = [header, f"Kind: {kind}"]

    if kind == "event_poster":
        lines.append("Attached image appears to be an event poster.")
        lines.append("Extracted event fields:")
        lines.append(f"Title: {_display_value(extracted.get('title'))}")
        lines.append(f"Date: {_display_value(extracted.get('date'))}")
        lines.append(f"Start time: {_display_value(extracted.get('start_time'))}")
        lines.append(f"End time: {_display_value(extracted.get('end_time'))}")
        lines.append(
            f"Duration minutes: {_display_value(extracted.get('duration_minutes'))}"
        )
        lines.append(f"Location: {_display_value(extracted.get('location'))}")
    else:
        lines.append(f"Summary: {_display_value(extracted.get('summary'))}")
        title = extracted.get("title")
        if title:
            lines.append(f"Title: {title}")

    text = extracted.get("text")
    if isinstance(text, str) and text.strip():
        lines.append(f"OCR text: {_truncate(text.strip(), 1000)}")

    lines.append(f"Confidence: {_display_value(extracted.get('confidence'))}")
    return "\n".join(lines)


def _display_value(value: Any) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, str) and not value.strip():
        return "unknown"
    return str(value)


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 3].rstrip() + "..."

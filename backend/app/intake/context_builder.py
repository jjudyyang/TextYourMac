"""Build command context from text plus attachments before routing."""

from __future__ import annotations

import base64
import mimetypes
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from uuid import uuid4

from app.tasks.llm_client import (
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
        "summary": {"type": "string", "maxLength": 500},
        "text": {
            "type": ["string", "null"],
            "description": "Visible OCR text if useful, otherwise null.",
            "maxLength": 2000,
        },
        "details": {
            "type": "array",
            "description": "Important non-calendar details visible in the image.",
            "maxItems": 12,
            "items": {"type": "string", "maxLength": 180},
        },
        "menu_items": {
            "type": "array",
            "description": "Food, drink, or product items visible in the image.",
            "maxItems": 20,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string", "maxLength": 120},
                    "description": {"type": ["string", "null"], "maxLength": 200},
                    "price": {"type": ["string", "null"], "maxLength": 40},
                    "category": {"type": ["string", "null"], "maxLength": 80},
                },
                "required": ["name", "description", "price", "category"],
            },
        },
        "title": {
            "type": ["string", "null"],
            "description": "Event title, note title, receipt merchant, or document title.",
            "maxLength": 160,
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
        "reason": {"type": "string", "maxLength": 500},
    },
    "required": [
        "kind",
        "summary",
        "text",
        "details",
        "menu_items",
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
HEIC_MIME_TYPES = {"image/heic", "image/heif"}
HEIC_EXTENSIONS = {".heic", ".heif"}
DEFAULT_MAX_IMAGE_BYTES = 20 * 1024 * 1024
PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ATTACHMENT_STORAGE_DIR = PROJECT_ROOT / "data" / "attachments"


@dataclass(frozen=True)
class AttachmentRef:
    path: str
    mime_type: str | None = None
    uti: str | None = None
    total_bytes: int | None = None
    original_path: str | None = None
    stored: bool = False


@dataclass(frozen=True)
class ContentItem:
    type: str
    path: str
    mime_type: str | None
    original_path: str | None = None
    stored: bool = False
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
                    original_path=attachment.original_path,
                    stored=attachment.stored,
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

        try:
            attachment = _persist_image_attachment(attachment)
        except (OSError, ValueError) as exc:
            items.append(
                ContentItem(
                    type="image",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    original_path=attachment.path,
                    stored=False,
                    error=f"attachment persistence failed: {exc}",
                )
            )
            continue

        if not _context_builder_enabled():
            items.append(
                ContentItem(
                    type="image",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    original_path=attachment.original_path,
                    stored=attachment.stored,
                    error="context_builder_disabled",
                )
            )
            continue

        try:
            openai_attachment = _prepare_image_for_openai(attachment)
            extracted = _extract_image_context(openai_attachment, user_text=user_text)
        except LLMConfigError as exc:
            items.append(
                ContentItem(
                    type="image",
                    path=attachment.path,
                    mime_type=attachment.mime_type,
                    original_path=attachment.original_path,
                    stored=attachment.stored,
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
                    original_path=attachment.original_path,
                    stored=attachment.stored,
                    error=str(exc),
                )
            )
            continue

        items.append(
            ContentItem(
                type="image",
                path=openai_attachment.path,
                mime_type=openai_attachment.mime_type,
                original_path=openai_attachment.original_path,
                stored=openai_attachment.stored,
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


def _prepare_image_for_openai(attachment: AttachmentRef) -> AttachmentRef:
    if not _needs_heic_conversion(attachment):
        return attachment

    source = Path(attachment.path).expanduser()
    if not source.exists():
        raise ValueError(f"attachment not found: {source}")
    if not source.is_file():
        raise ValueError(f"attachment is not a file: {source}")

    destination = source.with_name(f"{source.stem}_openai.jpg")
    _convert_heic_to_jpeg(source, destination)

    return AttachmentRef(
        path=str(destination.resolve()),
        mime_type="image/jpeg",
        uti="public.jpeg",
        total_bytes=destination.stat().st_size,
        original_path=attachment.original_path or attachment.path,
        stored=True,
    )


def _convert_heic_to_jpeg(source: Path, destination: Path) -> None:
    try:
        subprocess.run(
            [
                "sips",
                "-s",
                "format",
                "jpeg",
                str(source),
                "--out",
                str(destination),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise ValueError(
            "HEIC image needs JPEG conversion, but macOS sips is not available"
        ) from exc
    except subprocess.CalledProcessError as exc:
        message = (exc.stderr or exc.stdout or "").strip()
        detail = f": {message}" if message else ""
        raise ValueError(f"HEIC image conversion failed{detail}") from exc

    if not destination.exists():
        raise ValueError("HEIC image conversion did not create a JPEG file")


def _needs_heic_conversion(attachment: AttachmentRef) -> bool:
    mime_type = (attachment.mime_type or "").lower()
    extension = Path(attachment.path).suffix.lower()
    return mime_type in HEIC_MIME_TYPES or extension in HEIC_EXTENSIONS


def _attachment_storage_enabled() -> bool:
    raw = os.getenv("ATTACHMENT_STORAGE_ENABLED", "true").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _attachment_storage_dir() -> Path:
    raw = os.getenv("ATTACHMENT_STORAGE_DIR")
    if raw and raw.strip():
        return Path(raw).expanduser()
    return DEFAULT_ATTACHMENT_STORAGE_DIR


def _persist_image_attachment(attachment: AttachmentRef) -> AttachmentRef:
    if not _attachment_storage_enabled():
        return attachment

    source = Path(attachment.path).expanduser()
    if not source.exists():
        raise ValueError(f"attachment not found: {source}")
    if not source.is_file():
        raise ValueError(f"attachment is not a file: {source}")

    storage_root = _attachment_storage_dir()
    if _path_is_inside(source, storage_root):
        return AttachmentRef(
            path=str(source.resolve()),
            mime_type=attachment.mime_type,
            uti=attachment.uti,
            total_bytes=attachment.total_bytes or source.stat().st_size,
            original_path=attachment.original_path,
            stored=True,
        )

    destination_dir = storage_root / datetime.now(timezone.utc).strftime("%Y/%m/%d")
    destination_dir.mkdir(parents=True, exist_ok=True)
    destination = destination_dir / _stored_attachment_name(source, attachment.mime_type)
    shutil.copy2(source, destination)

    return AttachmentRef(
        path=str(destination.resolve()),
        mime_type=attachment.mime_type or _guess_mime_type(str(destination)),
        uti=attachment.uti,
        total_bytes=destination.stat().st_size,
        original_path=attachment.path,
        stored=True,
    )


def _path_is_inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.expanduser().resolve())
    except (OSError, ValueError):
        return False
    return True


def _stored_attachment_name(source: Path, mime_type: str | None) -> str:
    suffix = source.suffix.lower() or _extension_from_mime_type(mime_type)
    stem = _safe_filename_part(source.stem) or "attachment"
    timestamp = datetime.now(timezone.utc).strftime("%H%M%S")
    return f"{timestamp}_{uuid4().hex}_{stem}{suffix}"


def _extension_from_mime_type(mime_type: str | None) -> str:
    if not mime_type:
        return ""
    guessed = mimetypes.guess_extension(mime_type)
    return guessed or ""


def _safe_filename_part(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._-")[:80]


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
        "null when a field is not clearly present. Keep OCR text under 2000 "
        "characters."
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
- If the image has a lot of text, summarize the useful text instead of copying
  every line.
- Preserve important visible details in details, including addresses, offers,
  menus, prices, restrictions, contact details, and calls to action.
- For restaurant menus, specials, flyers, or price lists, extract visible items
  into menu_items with names, descriptions, prices, and categories when present.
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
    normalized["details"] = _normalize_string_list(normalized.get("details"), 12)
    normalized["menu_items"] = _normalize_menu_items(normalized.get("menu_items"))
    return normalized


def _normalize_string_list(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for raw in value:
        if isinstance(raw, str) and raw.strip():
            items.append(raw.strip())
        if len(items) >= limit:
            break
    return items


def _normalize_menu_items(value: Any) -> list[dict[str, str | None]]:
    if not isinstance(value, list):
        return []

    items: list[dict[str, str | None]] = []
    for raw in value:
        if not isinstance(raw, dict):
            continue

        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            continue

        items.append(
            {
                "name": name.strip(),
                "description": _clean_string_or_none(raw.get("description")),
                "price": _clean_string_or_none(raw.get("price")),
                "category": _clean_string_or_none(raw.get("category")),
            }
        )
        if len(items) >= 20:
            break
    return items


def _clean_string_or_none(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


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
    lines.append(f"Summary: {_display_value(extracted.get('summary'))}")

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
        title = extracted.get("title")
        if title:
            lines.append(f"Title: {title}")

    details = extracted.get("details")
    if isinstance(details, list):
        clean_details = [
            item.strip()
            for item in details
            if isinstance(item, str) and item.strip()
        ]
        if clean_details:
            lines.append("Visible details:")
            lines.extend(f"- {item}" for item in clean_details[:12])

    menu_items = extracted.get("menu_items")
    if isinstance(menu_items, list):
        formatted_items = [_format_menu_item(item) for item in menu_items[:20]]
        formatted_items = [item for item in formatted_items if item]
        if formatted_items:
            lines.append("Visible menu/items:")
            lines.extend(f"- {item}" for item in formatted_items)

    text = extracted.get("text")
    if isinstance(text, str) and text.strip():
        lines.append(f"OCR text: {_truncate(text.strip(), 2000)}")

    lines.append(f"Confidence: {_display_value(extracted.get('confidence'))}")
    return "\n".join(lines)


def _format_menu_item(item: Any) -> str | None:
    if not isinstance(item, dict):
        return None
    name = item.get("name")
    if not isinstance(name, str) or not name.strip():
        return None

    pieces = [name.strip()]
    description = item.get("description")
    if isinstance(description, str) and description.strip():
        pieces.append(description.strip())
    price = item.get("price")
    if isinstance(price, str) and price.strip():
        pieces.append(price.strip())
    category = item.get("category")
    if isinstance(category, str) and category.strip():
        pieces.append(f"category: {category.strip()}")
    return " | ".join(pieces)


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

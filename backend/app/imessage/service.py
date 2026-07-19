"""iMessage command processing service."""

from __future__ import annotations

import logging
import json
import os
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Optional

from app.env import PROJECT_ROOT
from app.tasks.service import UnsupportedQuery, handle_query
from app.tasks.reply_policy import apply_reply_policy
from app.common.http import safe_post, text_preview, trace_id_from_payload
from app.config import IMESSAGE_REPLY_MODE
from app.imessage.client import imessage_bridge_client
from app.intake.context_builder import prepare_command_context


logger = logging.getLogger(__name__)

_state_lock = Lock()
_last_requester_phone: Optional[str] = None
_latest_status: Optional[Dict[str, Any]] = None
_last_media_by_sender: dict[str, dict[str, Any]] = {}
_session_transcripts: dict[str, list[dict[str, Any]]] = {}

_MEDIA_CONTEXT_RESET_INTENTS = {
    "conversation_end",
    "conversation_memory_reset",
    "conversation_start",
}
IMESSAGE_ATTACHMENT_PLACEHOLDER = "\ufffc"


class IMessagePayloadError(ValueError):
    pass


def record_requester_phone(phone_number: Any) -> None:
    global _last_requester_phone
    if isinstance(phone_number, str) and phone_number.strip():
        with _state_lock:
            _last_requester_phone = phone_number.strip()


def get_last_requester_phone() -> Optional[str]:
    with _state_lock:
        return _last_requester_phone


def build_prompt_from_imessage(payload: Dict[str, Any]) -> str:
    phone_number = payload.get("phone_number")
    message_text = payload.get("text")
    if message_text is None:
        message_text = ""
    elif not isinstance(message_text, str):
        message_text = str(message_text)

    if isinstance(phone_number, str) and phone_number.strip():
        prompt_body = message_text.strip()
        if prompt_body:
            return f"Message from {phone_number.strip()}:\n{prompt_body}"
        return f"Message from {phone_number.strip()}."

    return message_text


def get_latest_imessage_status() -> Dict[str, Any]:
    with _state_lock:
        latest = dict(_latest_status) if _latest_status else None
    return {
        "ok": True,
        "reply_mode": _reply_mode(),
        "latest": latest,
    }


def get_imessage_transcript(
    *,
    sender_id: str | None = None,
    limit: int = 50,
) -> Dict[str, Any]:
    limit = max(1, min(limit, 500))
    with _state_lock:
        if sender_id:
            entries = list(_session_transcripts.get(sender_id, []))[-limit:]
        else:
            entries = [
                item
                for transcript in _session_transcripts.values()
                for item in transcript
            ]
            entries = sorted(entries, key=lambda item: item.get("processed_at") or "")[
                -limit:
            ]

    return {
        "ok": True,
        "sender_id": sender_id,
        "count": len(entries),
        "entries": entries,
        "text": _format_transcript_text(entries),
        "transcript_path": str(_transcript_path()),
    }


def reset_imessage_runtime_state() -> None:
    global _last_requester_phone, _latest_status
    with _state_lock:
        _last_requester_phone = None
        _latest_status = None
        _last_media_by_sender.clear()
        _session_transcripts.clear()


def process_incoming_imessage(payload: Dict[str, Any]) -> Dict[str, Any]:
    trace_id = trace_id_from_payload(payload)
    text = _message_text(payload)
    attachments = payload.get("attachments")
    if not text and not attachments:
        raise IMessagePayloadError("text or attachments are required")

    record_requester_phone(payload.get("phone_number"))
    query_text, content = _query_from_imessage_text(text)
    prepared = prepare_command_context(
        user_text=query_text,
        content=content,
        attachments=attachments,
    )
    sender_id = _sender_id(payload)
    effective_query_text = prepared.query_text
    effective_content_items = prepared.content_items
    effective_tool_hints = prepared.tool_hints

    if _image_content_items(prepared.content_items):
        _remember_media_context(
            sender_id,
            content_items=prepared.content_items,
            tool_hints=prepared.tool_hints,
        )
    elif _looks_like_media_followup(text):
        remembered = _remembered_media_context(sender_id)
        if remembered:
            effective_content_items = remembered["content_items"]
            effective_tool_hints = remembered["tool_hints"]
            effective_query_text = _query_text_for_remembered_media(
                text,
                effective_content_items,
            )

    context_error = _blocking_image_context_error(effective_content_items)
    if context_error:
        result = {
            "ok": False,
            "intent": "image_context_error",
            "answer": _image_context_error_answer(context_error),
            "error": context_error,
        }
    else:
        logger.info(
            "[TRACE %s] -> /api/query from iMessage rowid=%s query=%r",
            trace_id,
            payload.get("rowid"),
            text_preview(effective_query_text),
        )
        try:
            handle_kwargs = {
                "content": prepared.content,
                "sender_id": sender_id,
            }
            if effective_content_items or effective_tool_hints:
                handle_kwargs["content_items"] = effective_content_items
                handle_kwargs["tool_hints"] = effective_tool_hints

            result = handle_query(effective_query_text, **handle_kwargs)
        except UnsupportedQuery as exc:
            result = {
                "ok": False,
                "error": str(exc),
            }

    if result.get("intent") in _MEDIA_CONTEXT_RESET_INTENTS:
        _clear_remembered_media(sender_id)
    result = _apply_reply_policy_to_result(result)

    reply = _maybe_send_reply(payload, result, trace_id)
    status = _build_status_record(
        payload=payload,
        trace_id=trace_id,
        sender_id=sender_id,
        text=text,
        query_text=effective_query_text,
        content_items=effective_content_items,
        tool_hints=effective_tool_hints,
        result=result,
        reply=reply,
    )
    _record_latest_status(status)
    _record_transcript_status(status)

    logger.info(
        "[TRACE %s] iMessage command processed ok=%s intent=%s reply_sent=%s",
        trace_id,
        result.get("ok"),
        result.get("intent"),
        reply["sent"],
    )
    return {
        "ok": bool(result.get("ok")),
        "status": "processed",
        "trace_id": trace_id,
        "result": result,
        "reply": reply,
    }


def _message_text(payload: Dict[str, Any]) -> str:
    text = payload.get("text")
    if text is None:
        return ""
    return str(text).replace(IMESSAGE_ATTACHMENT_PLACEHOLDER, "").strip()


def _query_from_imessage_text(text: str) -> tuple[str, Optional[str]]:
    if text.lower().startswith("notion:"):
        content = text[len("notion:") :].strip()
        return "Create a Notion page from this supplied content.", content
    return text, None


def _sender_id(payload: Dict[str, Any]) -> str:
    for key in ("phone_number", "contact_label", "source", "conversation"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "imessage-default"


def _blocking_image_context_error(content_items: list[dict[str, Any]]) -> str | None:
    for item in content_items:
        if item.get("type") != "image":
            continue
        if isinstance(item.get("extracted"), dict):
            continue

        error = item.get("error")
        if isinstance(error, str) and error.strip():
            return _friendly_image_context_error(error)

    return None


def _friendly_image_context_error(error: str) -> str:
    lowered = error.lower()
    if "invalid_api_key" in lowered or "incorrect api key" in lowered:
        return "OpenAI rejected OPENAI_API_KEY while reading the image."
    if "openai_api_key is required" in lowered:
        return "OPENAI_API_KEY is missing, so the image could not be read."
    return error.strip()


def _image_context_error_answer(context_error: str) -> str:
    lowered = context_error.lower()
    if "openai_api_key" in lowered or "openai rejected" in lowered:
        return "i couldn't read that pic yet - my image OCR key is failing rn"
    if "attachment not found" in lowered:
        return "i couldn't read that pic - the image file is missing on my mac"
    if "too large" in lowered:
        return "i couldn't read that pic - the image file is too large"
    return "i couldn't read that pic yet"


def _image_content_items(
    content_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        item
        for item in content_items
        if isinstance(item, dict) and item.get("type") == "image"
    ]


def _remember_media_context(
    sender_id: str,
    *,
    content_items: list[dict[str, Any]],
    tool_hints: list[str],
) -> None:
    image_items = _image_content_items(content_items)
    if not image_items:
        return

    with _state_lock:
        _last_media_by_sender[sender_id] = {
            "content_items": deepcopy(image_items),
            "tool_hints": list(tool_hints or []),
            "remembered_at": datetime.now(timezone.utc).isoformat(),
        }


def _remembered_media_context(sender_id: str) -> dict[str, Any] | None:
    with _state_lock:
        remembered = _last_media_by_sender.get(sender_id)
        if not remembered:
            return None
        return deepcopy(remembered)


def _clear_remembered_media(sender_id: str) -> None:
    with _state_lock:
        _last_media_by_sender.pop(sender_id, None)


def _looks_like_media_followup(text: str) -> bool:
    normalized = text.strip().lower()
    if not normalized:
        return False

    direct_reference_phrases = [
        "that attachment",
        "that document",
        "that flyer",
        "that image",
        "that menu",
        "that page",
        "that photo",
        "that pic",
        "that picture",
        "that poster",
        "that screenshot",
        "the attachment",
        "the document",
        "the flyer",
        "the image",
        "the menu",
        "the page",
        "the photo",
        "the pic",
        "the picture",
        "the poster",
        "the screenshot",
        "this attachment",
        "this document",
        "this flyer",
        "this image",
        "this menu",
        "this page",
        "this photo",
        "this pic",
        "this picture",
        "this poster",
        "this screenshot",
    ]
    if any(phrase in normalized for phrase in direct_reference_phrases):
        return True

    followup_phrases = [
        "what book is this",
        "what book is that",
        "what is this",
        "what's this",
        "what is that",
        "what's that",
        "what is it",
        "what's it",
        "what does this say",
        "what does that say",
        "what does it say",
        "read this",
        "read that",
        "describe this",
        "describe that",
    ]
    if any(phrase in normalized for phrase in followup_phrases):
        return True

    return bool(
        re.search(
            r"\b(add|create|make|put|save|summarize|turn)\s+(this|that|it)\b",
            normalized,
        )
    )


def _query_text_for_remembered_media(
    user_text: str,
    content_items: list[dict[str, Any]],
) -> str:
    parts = [f"User asked: {user_text or 'Please handle the previous image.'}"]
    for index, item in enumerate(content_items, start=1):
        mime_type = item.get("mime_type")
        header = f"Previous attached content item {index}: image"
        if isinstance(mime_type, str) and mime_type:
            header += f" ({mime_type})"

        extracted = item.get("extracted")
        if isinstance(extracted, dict):
            title = extracted.get("title") or extracted.get("summary")
            if isinstance(title, str) and title.strip():
                parts.append(f"{header}\nPreviously extracted: {title.strip()}")
            else:
                parts.append(f"{header}\nPreviously extracted image context is available.")
            continue

        error = item.get("error")
        if isinstance(error, str) and error.strip():
            parts.append(f"{header}\nPrevious extraction error: {error.strip()}")
        else:
            parts.append(header)

    return "\n\n".join(parts)


def _reply_mode() -> str:
    mode = os.getenv("IMESSAGE_REPLY_MODE", IMESSAGE_REPLY_MODE).strip().lower()
    if mode not in {"none", "imessage"}:
        logger.warning("Unsupported IMESSAGE_REPLY_MODE=%r; using none", mode)
        return "none"
    return mode


def _reply_target(payload: Dict[str, Any]) -> Optional[str]:
    if bool(payload.get("is_group")):
        return None

    for key in (
        "phone_number",
        "contact_label",
        "conversation",
        "source",
        "display_name",
    ):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _reply_text(result: Dict[str, Any]) -> str:
    answer = result.get("answer")
    if isinstance(answer, str) and answer.strip():
        return apply_reply_policy(answer)

    error = str(result.get("error") or "I could not run that command.").strip()
    if error.startswith("Unsupported query:"):
        return "I do not know how to do that yet."
    return apply_reply_policy(f"I could not run that: {error}")


def _apply_reply_policy_to_result(result: Dict[str, Any]) -> Dict[str, Any]:
    answer = result.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        return result

    shaped = apply_reply_policy(answer)
    if shaped == answer:
        return result

    updated = dict(result)
    updated["answer"] = shaped
    return updated


def _maybe_send_reply(
    payload: Dict[str, Any],
    result: Dict[str, Any],
    trace_id: str,
) -> Dict[str, Any]:
    mode = _reply_mode()
    reply: Dict[str, Any] = {
        "mode": mode,
        "sent": False,
    }
    if mode == "none":
        return reply

    target = _reply_target(payload)
    if not target:
        reply["error"] = "No safe iMessage reply target."
        return reply

    message = _reply_text(result)
    response = safe_post(
        imessage_bridge_client,
        "/api/send_imessage",
        {
            "target": target,
            "text": message,
        },
    )
    if response is None:
        reply["error"] = "iMessage bridge did not respond."
        return reply

    reply["status_code"] = response.status_code
    if not response.ok:
        reply["error"] = f"iMessage bridge returned {response.status_code}."
        logger.warning(
            "[TRACE %s] iMessage reply failed status=%s",
            trace_id,
            response.status_code,
        )
        return reply

    reply["sent"] = True
    reply["target"] = target
    return reply


def _build_status_record(
    *,
    payload: Dict[str, Any],
    trace_id: str,
    sender_id: str,
    text: str,
    query_text: str,
    content_items: list[dict[str, Any]],
    tool_hints: list[str],
    result: Dict[str, Any],
    reply: Dict[str, Any],
) -> Dict[str, Any]:
    return {
        "processed_at": datetime.now(timezone.utc).isoformat(),
        "trace_id": trace_id,
        "rowid": payload.get("rowid"),
        "sender_id": sender_id,
        "source": payload.get("source")
        or payload.get("contact_label")
        or payload.get("phone_number"),
        "text": text,
        "query_text": query_text,
        "content_items": content_items,
        "tool_hints": tool_hints,
        "ok": bool(result.get("ok")),
        "intent": result.get("intent"),
        "answer": result.get("answer"),
        "error": result.get("error"),
        "reply_mode": reply["mode"],
        "reply_sent": reply["sent"],
        "reply_error": reply.get("error"),
    }


def _record_latest_status(status: Dict[str, Any]) -> None:
    global _latest_status
    with _state_lock:
        _latest_status = status


def _record_transcript_status(status: Dict[str, Any]) -> None:
    sender_id = str(status.get("sender_id") or "imessage-default")
    with _state_lock:
        entries = _session_transcripts.setdefault(sender_id, [])
        entries.append(deepcopy(status))
        del entries[:-200]

    _append_transcript_file(status)


def _transcript_path() -> Path:
    raw_path = os.getenv("IMESSAGE_TRANSCRIPT_PATH")
    if raw_path and raw_path.strip():
        return Path(raw_path).expanduser()
    return PROJECT_ROOT / "data" / "imessage-transcript.jsonl"


def _append_transcript_file(status: Dict[str, Any]) -> None:
    path = _transcript_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(status, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        logger.warning("Could not write iMessage transcript to %s", path, exc_info=True)


def _format_transcript_text(entries: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for entry in entries:
        source = str(entry.get("source") or entry.get("sender_id") or "user")
        text = str(entry.get("text") or "").strip()
        answer = str(entry.get("answer") or entry.get("error") or "").strip()
        intent = entry.get("intent")

        if text:
            lines.append(f"{source}:\n{text}")
        if answer:
            label = "TextYourMac"
            if intent:
                label += f" ({intent})"
            lines.append(f"{label}:\n{answer}")

    return "\n\n".join(lines)

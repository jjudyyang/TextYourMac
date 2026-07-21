"""iMessage command processing service."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Dict, Optional

from app.commands.service import UnsupportedQuery, handle_query
from app.common.http import safe_post, text_preview, trace_id_from_payload
from app.config import IMESSAGE_REPLY_MODE
from app.imessage.client import imessage_bridge_client
from app.intake.context_builder import prepare_command_context
from app.memory.config import MetaCommandResult, try_meta_command
from app.memory.store import conversation_store
from app.router.executor import execute as execute_tool
from app.router.llm_router import route_message


logger = logging.getLogger(__name__)

_state_lock = Lock()
_last_requester_phone: Optional[str] = None
_latest_status: Optional[Dict[str, Any]] = None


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


def process_incoming_imessage(payload: Dict[str, Any]) -> Dict[str, Any]:
    trace_id = trace_id_from_payload(payload)
    text = _message_text(payload)
    attachments = payload.get("attachments")
    if not text and not attachments:
        raise IMessagePayloadError("text or attachments are required")

    record_requester_phone(payload.get("phone_number"))
    sender_id = _sender_id(payload)

    meta = try_meta_command(sender_id, text)
    if meta.handled:
        if meta.command == "forget":
            conversation_store.clear(sender_id)
        result = {
            "ok": True,
            "intent": "meta_command",
            "answer": meta.response,
        }
        reply = _maybe_send_reply(payload, result, trace_id)
        _record_latest_status(_build_status_record(
            payload=payload, trace_id=trace_id, text=text,
            query_text=text, content_items=[], tool_hints=[],
            result=result, reply=reply,
        ))
        return {"ok": True, "status": "processed", "trace_id": trace_id, "result": result, "reply": reply}

    query_text, content = _query_from_imessage_text(text)
    prepared = prepare_command_context(
        user_text=query_text,
        content=content,
        attachments=attachments,
    )

    logger.info(
        "[TRACE %s] -> LLM router from iMessage rowid=%s query=%r",
        trace_id,
        payload.get("rowid"),
        text_preview(prepared.query_text),
    )

    use_llm_router = os.getenv("USE_LLM_ROUTER", "true").lower() in {"1", "true", "yes", "on"}

    if use_llm_router:
        router_result = route_message(
            prepared.query_text,
            sender_id=sender_id,
            content_items=prepared.content_items,
            tool_hints=prepared.tool_hints,
        )

        if router_result.tool == "conversation":
            result = {
                "ok": True,
                "intent": "conversation",
                "answer": router_result.reply,
            }
        else:
            result = execute_tool(router_result)
            if result.get("answer") is None:
                result["answer"] = router_result.reply
    else:
        try:
            handle_kwargs = {
                "content": prepared.content,
                "sender_id": sender_id,
            }
            if prepared.content_items or prepared.tool_hints:
                handle_kwargs["content_items"] = prepared.content_items
                handle_kwargs["tool_hints"] = prepared.tool_hints

            result = handle_query(prepared.query_text, **handle_kwargs)
        except UnsupportedQuery as exc:
            result = {
                "ok": False,
                "error": str(exc),
            }

    reply = _maybe_send_reply(payload, result, trace_id)
    status = _build_status_record(
        payload=payload,
        trace_id=trace_id,
        text=text,
        query_text=prepared.query_text,
        content_items=prepared.content_items,
        tool_hints=prepared.tool_hints,
        result=result,
        reply=reply,
    )
    _record_latest_status(status)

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
    return str(text).strip()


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
        return answer.strip()

    error = str(result.get("error") or "I could not run that command.").strip()
    if error.startswith("Unsupported query:"):
        return "I do not know how to do that yet."
    return f"I could not run that: {error}"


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

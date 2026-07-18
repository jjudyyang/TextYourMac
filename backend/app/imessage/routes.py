"""iMessage API routes and request shaping."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

from app.agent.client import agent_s_client
from app.common.http import forward_response, safe_post, text_preview, trace_id_from_payload
from app.imessage.client import imessage_bridge_client


imessage_bp = Blueprint("imessage", __name__)
_last_requester_phone: Optional[str] = None


def record_requester_phone(phone_number: Any) -> None:
    global _last_requester_phone
    if isinstance(phone_number, str) and phone_number.strip():
        _last_requester_phone = phone_number.strip()


def get_last_requester_phone() -> Optional[str]:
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


@imessage_bp.route("/api/send_imessage", methods=["POST"])
def send_imessage_endpoint() -> Any:
    payload = request.get_json(silent=True) or {}
    target = payload.get("target")
    text = payload.get("text")
    attachments = payload.get("attachments")
    logging.info("Send iMessage request for target=%s", target)

    if not isinstance(target, str) or not target.strip():
        return jsonify({"error": "target is required"}), 400
    if text is not None and not isinstance(text, str):
        return jsonify({"error": "text must be a string"}), 400
    if attachments is not None and not isinstance(attachments, list):
        return jsonify({"error": "attachments must be a list"}), 400

    file_list: Optional[list[str]] = None
    if attachments:
        file_list = []
        for item in attachments:
            if not isinstance(item, str) or not item.strip():
                return (
                    jsonify({"error": "attachments must contain non-empty paths"}),
                    400,
                )
            file_list.append(str(Path(item.strip().strip("\"'")).expanduser()))

    if text is not None and not text.strip():
        text = None
    if text is None and not file_list:
        return jsonify({"error": "text or attachments must be provided"}), 400

    forward_payload: Dict[str, Any] = {
        "target": target.strip(),
        "text": text,
        "attachments": file_list,
    }
    response = safe_post(
        imessage_bridge_client,
        "/api/send_imessage",
        forward_payload,
    )
    if response is None:
        return jsonify({"status": "failed", "bridge_forwarded": False}), 502

    return forward_response(response)


@imessage_bp.route("/api/new_imessage", methods=["POST"])
def new_imessage() -> Any:
    payload = request.get_json(silent=True) or {}
    trace_id = trace_id_from_payload(payload)
    logging.info(
        "[TRACE %s] iMessage arrived rowid=%s source=%s chars=%d preview=%r",
        trace_id,
        payload.get("rowid"),
        payload.get("source") or payload.get("contact_label") or payload.get("phone_number"),
        len(str(payload.get("text") or "")),
        text_preview(payload.get("text")),
    )

    record_requester_phone(payload.get("phone_number"))
    prompt = build_prompt_from_imessage(payload)

    metadata = {k: v for k, v in payload.items() if k != "text"}
    metadata["trace_id"] = trace_id
    forward_payload: Dict[str, Any] = {
        "prompt": prompt,
        "metadata": metadata,
    }
    logging.info(
        "[TRACE %s] -> Desktop Operator /api/chat prompt_chars=%d metadata_keys=%s",
        trace_id,
        len(prompt),
        sorted(metadata.keys()),
    )
    response = safe_post(agent_s_client, "/api/chat", forward_payload)
    if response is None:
        logging.warning("[TRACE %s] Desktop Operator chat forward failed", trace_id)
        return jsonify({"status": "queued", "agent_forwarded": False}), 202

    logging.info(
        "[TRACE %s] <- Desktop Operator /api/chat status=%s",
        trace_id,
        response.status_code,
    )
    return forward_response(response)

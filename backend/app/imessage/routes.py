"""iMessage API routes."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

from app.common.http import (
    forward_response,
    safe_post,
    text_preview,
    trace_id_from_payload,
)
from app.imessage.client import imessage_bridge_client
from app.imessage.service import (
    IMessagePayloadError,
    get_imessage_transcript,
    get_latest_imessage_status,
    process_incoming_imessage,
)


imessage_bp = Blueprint("imessage", __name__)

@imessage_bp.route("/api/new_imessage", methods=["POST"])
def new_imessage() -> Any:
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"ok": False, "error": "JSON object is required"}), 400

    trace_id = trace_id_from_payload(payload)
    logging.info(
        "[TRACE %s] iMessage arrived rowid=%s source=%s chars=%d preview=%r",
        trace_id,
        payload.get("rowid"),
        payload.get("source")
        or payload.get("contact_label")
        or payload.get("phone_number"),
        len(str(payload.get("text") or "")),
        text_preview(payload.get("text")),
    )

    try:
        return jsonify(process_incoming_imessage(payload)), 200
    except IMessagePayloadError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400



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


@imessage_bp.route("/api/imessage/status", methods=["GET"])
def imessage_status() -> Any:
    return jsonify(get_latest_imessage_status()), 200


@imessage_bp.route("/api/imessage/transcript", methods=["GET"])
def imessage_transcript() -> Any:
    sender_id = request.args.get("sender_id") or None
    raw_limit = request.args.get("limit", "50")
    try:
        limit = int(raw_limit)
    except ValueError:
        return jsonify({"ok": False, "error": "limit must be an integer"}), 400

    return jsonify(get_imessage_transcript(sender_id=sender_id, limit=limit)), 200

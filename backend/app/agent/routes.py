"""Desktop Operator proxy and status routes."""

from __future__ import annotations

import base64
import logging
import tempfile
from pathlib import Path
from typing import Any
from uuid import uuid4

from flask import Blueprint, jsonify, request

from app.agent.client import agent_s_client, proxy_agent_command, ui_client
from app.agent.service import ScreenshotError, capture_screenshot
from app.audio import fish_client as audio
from app.audio.playback import play_audio_bytes, synthesize_speech_payload
from app.common.http import forward_response, safe_post, text_preview, trace_id_from_payload
from app.imessage.client import imessage_bridge_client
from app.imessage.service import get_last_requester_phone


agent_bp = Blueprint("agent", __name__)


@agent_bp.route("/api/completetask", methods=["POST"])
def complete_task():
    payload = request.get_json(silent=True) or {}
    logging.info("Received complete task payload: %s", payload)

    phone_number = get_last_requester_phone()
    if not phone_number:
        logging.warning("No phone number available for task completion notification")
        return jsonify({"error": "phone_number unavailable"}), 400
    phone_number = phone_number.strip()

    try:
        screenshot_b64 = capture_screenshot()
    except ScreenshotError as exc:
        logging.exception("Screenshot capture failed")
        return jsonify({"error": str(exc)}), 500

    action_text = payload.get("action")
    if action_text is not None and not isinstance(action_text, str):
        action_text = str(action_text)

    status = payload.get("status")
    message_parts = []
    if isinstance(status, str) and status.strip():
        message_parts.append(f"Task {status.strip()}")
    if action_text and action_text.strip():
        message_parts.append(action_text.strip())
    message_text = "\n".join(message_parts) if message_parts else "Task update"

    temp_dir = Path(tempfile.gettempdir())
    attachment_path = temp_dir / f"agent_s_task_{uuid4().hex}.png"
    try:
        attachment_path.write_bytes(base64.b64decode(screenshot_b64))
    except (ValueError, OSError) as exc:
        return jsonify({"error": f"Unable to prepare screenshot: {exc}"}), 500

    try:
        forward_payload = {
            "target": phone_number,
            "text": message_text,
            "attachments": [str(attachment_path)],
        }
        response = safe_post(
            imessage_bridge_client,
            "/api/send_imessage",
            forward_payload,
        )
        if response is None:
            return jsonify({"status": "failed", "bridge_forwarded": False}), 502
        return forward_response(response)
    finally:
        try:
            attachment_path.unlink(missing_ok=True)
        except OSError:
            logging.warning("Could not delete temporary attachment %s", attachment_path)


@agent_bp.route("/api/currentaction", methods=["POST"])
def current_action():
    payload = request.get_json(silent=True) or {}
    trace_id = trace_id_from_payload(payload)
    logging.info(
        "[TRACE %s] Desktop Operator current action: original=%r text_summary=%r voice=%s",
        trace_id,
        text_preview(payload.get("original")),
        text_preview(payload.get("text_summary")),
        bool(str(payload.get("voice_summary", "") or "").strip()),
    )
    for _, value in payload.items():
        if isinstance(value, str) and value.strip().lower() == "stopping":
            proxy_agent_command("/api/stop")
            break

    text = str(payload.get("voice_summary", "") or "").strip()
    voice = "b545c585f631496c914815291da4e893"
    audio_format = "mp3"

    if text:
        try:
            audio_bytes, _ = synthesize_speech_payload(
                text,
                voice=voice,
                audio_format=audio_format,
            )
            play_audio_bytes(audio_bytes, audio_format=audio_format)
        except (audio.FishAudioError, ValueError) as exc:
            logging.error("Failed to synthesize voice notification: %s", exc)

    logging.info("[TRACE %s] -> UI /api/currentaction", trace_id)
    response = safe_post(ui_client, "/api/currentaction", payload)
    if response is None:
        logging.warning("[TRACE %s] UI currentaction forward failed", trace_id)
        return jsonify({"status": "queued", "ui_forwarded": False}), 202

    logging.info(
        "[TRACE %s] <- UI /api/currentaction status=%s",
        trace_id,
        response.status_code,
    )
    return forward_response(response)


@agent_bp.route("/api/chat", methods=["POST"])
def chat():
    payload = request.get_json(silent=True) or {}
    logging.info("UI chat payload: %s", payload)

    response = safe_post(agent_s_client, "/api/chat", payload)
    if response is None:
        return jsonify({"status": "queued", "agent_forwarded": False}), 202

    return forward_response(response)


@agent_bp.route("/api/stop", methods=["GET"])
def stop():
    logging.info("Received stop command from UI")
    return proxy_agent_command("/api/stop")


@agent_bp.route("/api/pause", methods=["GET"])
def pause():
    logging.info("Received pause command from UI")
    return proxy_agent_command("/api/pause")


@agent_bp.route("/api/resume", methods=["GET"])
def resume():
    logging.info("Received resume command from UI")
    return proxy_agent_command("/api/resume")

"""Audio API routes."""

from __future__ import annotations

import base64
import io
import logging
from http import HTTPStatus

from flask import Blueprint, Response, jsonify, request

from app.audio import fish_client as audio
from app.audio.playback import synthesize_speech_payload
from app.calls.service import call_manager


audio_bp = Blueprint("audio", __name__)


@audio_bp.route("/api/audio/transcribe", methods=["POST"])
def transcribe() -> Response:
    """Transcribe raw audio bytes sent in the request body via fish.audio ASR."""
    audio_bytes = request.get_data(cache=False)
    if not audio_bytes:
        return (
            jsonify({"error": "Request body must contain audio bytes"}),
            HTTPStatus.BAD_REQUEST,
        )

    language = request.args.get("language")

    try:
        transcript = audio.transcribe_audio_bytes(audio_bytes, language=language)
        return jsonify({"text": transcript}), HTTPStatus.OK
    except audio.FishAudioError as exc:
        logging.error("fish.audio error: %s", exc)
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_GATEWAY
    except ValueError as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST


@audio_bp.route("/api/audio/synthesize", methods=["POST"])
def synthesize() -> Response:
    """Synthesize speech for the provided text via fish.audio TTS."""
    payload = request.get_json(silent=True) or {}
    text = payload.get("text")

    if not text:
        return (
            jsonify({"error": "JSON body with 'text' field is required"}),
            HTTPStatus.BAD_REQUEST,
        )

    voice = payload.get("voice")
    audio_format = payload.get("audio_format")

    try:
        audio_bytes, content_type = synthesize_speech_payload(
            text,
            voice=voice,
            audio_format=audio_format,
        )
        return Response(io.BytesIO(audio_bytes).getvalue(), mimetype=content_type)
    except audio.FishAudioError as exc:
        logging.error("fish.audio error: %s", exc)
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_GATEWAY
    except ValueError as exc:
        return jsonify({"error": str(exc)}), HTTPStatus.BAD_REQUEST


@audio_bp.route("/api/send_audio_to_call", methods=["POST"])
def send_audio_to_call() -> Response:
    """Send audio to be played through the call output."""
    audio_bytes = request.get_data(cache=False)

    if not audio_bytes:
        payload = request.get_json(silent=True) or {}
        audio_b64 = payload.get("audio")
        if audio_b64:
            try:
                audio_bytes = base64.b64decode(audio_b64)
            except Exception as exc:
                return (
                    jsonify({"error": f"Invalid base64 audio data: {exc}"}),
                    HTTPStatus.BAD_REQUEST,
                )
        else:
            return jsonify({"error": "No audio data provided"}), HTTPStatus.BAD_REQUEST

    if not call_manager.call_active:
        return (
            jsonify({"status": "error", "message": "No active call session"}),
            HTTPStatus.BAD_REQUEST,
        )

    try:
        call_manager.send_audio_to_output(audio_bytes)
        return (
            jsonify({"status": "success", "bytes_sent": len(audio_bytes)}),
            HTTPStatus.OK,
        )
    except Exception as exc:
        logging.error("Error sending audio to call: %s", exc)
        return (
            jsonify({"status": "error", "message": str(exc)}),
            HTTPStatus.INTERNAL_SERVER_ERROR,
        )

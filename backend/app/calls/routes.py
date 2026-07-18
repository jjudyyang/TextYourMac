"""FaceTime call API routes."""

from __future__ import annotations

import logging
from http import HTTPStatus

from flask import Blueprint, Response, jsonify, request

from app.calls.service import call_manager
from app.config import CALL_SERVICE_URL


calls_bp = Blueprint("calls", __name__)


@calls_bp.route("/api/call_started", methods=["POST"])
def call_started() -> Response:
    """Handle notification from Desktop Operator that a FaceTime call has been initiated."""
    payload = request.get_json(silent=True) or {}
    logging.info("Received call_started notification from Desktop Operator: %s", payload)

    try:
        success = call_manager.start_call()
        if success:
            return (
                jsonify(
                    {
                        "status": "success",
                        "message": "Call session started",
                        "call_active": True,
                        "connected_to_call_service": call_manager.connected,
                    }
                ),
                HTTPStatus.OK,
            )
        return (
            jsonify(
                {
                    "status": "error",
                    "message": "Failed to start call session",
                    "call_active": False,
                }
            ),
            HTTPStatus.INTERNAL_SERVER_ERROR,
        )
    except Exception as exc:
        logging.error("Error starting call session: %s", exc)
        return (
            jsonify({"status": "error", "message": str(exc), "call_active": False}),
            HTTPStatus.INTERNAL_SERVER_ERROR,
        )


@calls_bp.route("/api/call_ended", methods=["POST"])
def call_ended() -> Response:
    """Handle notification that the FaceTime call has ended."""
    payload = request.get_json(silent=True) or {}
    logging.info("Received call_ended notification: %s", payload)

    try:
        success = call_manager.end_call()
        if success:
            return (
                jsonify(
                    {
                        "status": "success",
                        "message": "Call session ended",
                        "call_active": False,
                    }
                ),
                HTTPStatus.OK,
            )
        return (
            jsonify(
                {
                    "status": "info",
                    "message": "No active call to end",
                    "call_active": False,
                }
            ),
            HTTPStatus.OK,
        )
    except Exception as exc:
        logging.error("Error ending call session: %s", exc)
        return (
            jsonify({"status": "error", "message": str(exc)}),
            HTTPStatus.INTERNAL_SERVER_ERROR,
        )


@calls_bp.route("/api/call_status", methods=["GET"])
def call_status() -> Response:
    """Get the current status of the call session."""
    return (
        jsonify(
            {
                "connected_to_service": call_manager.connected,
                "call_active": call_manager.call_active,
                "service_url": CALL_SERVICE_URL,
            }
        ),
        HTTPStatus.OK,
    )

"""FaceTime call service state."""

from __future__ import annotations

import base64
import logging

import socketio

from app.calls.socket_handlers import register_socket_handlers
from app.config import CALL_SERVICE_URL


sio = socketio.Client(logger=True, engineio_logger=False)


class CallManager:
    """Manages WebSocket connection and audio output to the call service."""

    def __init__(self, sio_client):
        self.sio = sio_client
        self.connected = False
        self.call_active = False
        self.playback_in_progress = False

    def connect_to_call_service(self):
        """Establish WebSocket connection to the call service."""
        if not self.connected:
            try:
                logging.info("Connecting to call service at %s", CALL_SERVICE_URL)
                self.sio.connect(CALL_SERVICE_URL, namespaces=["/"])
                self.connected = True
                logging.info("Connected to call service successfully")
            except Exception as exc:
                logging.error("Failed to connect to call service: %s", exc)
                raise

    def disconnect_from_call_service(self):
        """Disconnect from the call service."""
        if self.connected:
            try:
                self.sio.disconnect()
                self.connected = False
                self.call_active = False
                logging.info("Disconnected from call service")
            except Exception as exc:
                logging.error("Error disconnecting from call service: %s", exc)

    def start_call(self):
        """Start a FaceTime call session."""
        if not self.connected:
            self.connect_to_call_service()

        if self.connected:
            self.sio.emit("start_recording")
            self.call_active = True
            logging.info("Call started, recording initiated")
            return True
        return False

    def end_call(self):
        """End the FaceTime call session."""
        if self.connected and self.call_active:
            self.sio.emit("stop_recording")
            self.call_active = False
            logging.info("Call ended, recording stopped")
            return True
        return False

    def send_audio_to_output(self, audio_bytes: bytes):
        """Send audio to be played through the FaceTime output device."""
        if not self.connected:
            logging.error("Not connected to call service, cannot send audio")
            return False

        if not self.call_active:
            logging.warning("No active call, cannot send audio")
            return False

        try:
            audio_b64 = base64.b64encode(audio_bytes).decode("utf-8")
            self.sio.emit("audio_input", {"audio": audio_b64})
            self.playback_in_progress = True
            logging.debug("Sent %s bytes of audio to FaceTime output", len(audio_bytes))
            return True
        except Exception as exc:
            logging.error("Failed to send audio: %s", exc)
            return False


call_manager = CallManager(sio)
register_socket_handlers(sio, call_manager)

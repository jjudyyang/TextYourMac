"""Socket.IO callbacks for audio streamed from the call service."""

from __future__ import annotations

import base64
import io
import logging
import time
import wave
from typing import Any

from app.agent.client import agent_s_client
from app.audio import fish_client as audio
from app.common.http import safe_post
from app.config import AUDIO_CHANNELS, AUDIO_SAMPLE_RATE, AUDIO_SAMPLE_WIDTH


current_utterance_chunks: list[bytes] = []
utterance_start_time = None


def pcm_to_wav_bytes(pcm_data: bytes) -> bytes:
    """Wrap raw PCM int16 audio data into a WAV container."""
    if not pcm_data:
        raise ValueError("PCM data must not be empty when converting to WAV")

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav_file:
        wav_file.setnchannels(AUDIO_CHANNELS)
        wav_file.setsampwidth(AUDIO_SAMPLE_WIDTH)
        wav_file.setframerate(AUDIO_SAMPLE_RATE)
        wav_file.writeframes(pcm_data)

    return buffer.getvalue()


def register_socket_handlers(sio: Any, call_manager: Any) -> None:
    @sio.on("connect")
    def on_connect():
        logging.info("Connected to call service via WebSocket")
        call_manager.connected = True

    @sio.on("disconnect")
    def on_disconnect():
        logging.info("Disconnected from call service")
        call_manager.connected = False
        call_manager.call_active = False

    @sio.on("utterance_start")
    def on_utterance_start(data):
        """Handle start of user utterance."""
        global current_utterance_chunks, utterance_start_time
        current_utterance_chunks = []
        utterance_start_time = data.get("timestamp", time.time())
        logging.info("UTTERANCE START - Beginning audio stream from call service")

    @sio.on("audio_chunk")
    def on_audio_chunk(data):
        """Handle incoming audio chunk during utterance."""
        global current_utterance_chunks
        try:
            audio_b64 = data.get("audio")
            if not audio_b64:
                return

            audio_bytes = base64.b64decode(audio_b64)
            current_utterance_chunks.append(audio_bytes)
            if (
                len(current_utterance_chunks) <= 5
                or len(current_utterance_chunks) % 10 == 0
            ):
                logging.info(
                    "Audio chunk #%s: %s bytes",
                    len(current_utterance_chunks),
                    len(audio_bytes),
                )
        except Exception as exc:
            logging.error("Error processing audio chunk: %s", exc)

    @sio.on("utterance_end")
    def on_utterance_end(data):
        """Handle end of user utterance and forward the transcript to Desktop Operator."""
        global current_utterance_chunks, utterance_start_time
        try:
            duration = data.get("duration", 0)

            if not current_utterance_chunks:
                logging.warning("No audio chunks received for utterance")
                return

            pcm_bytes = b"".join(current_utterance_chunks)
            logging.info(
                "UTTERANCE END - Received %s bytes of PCM from %s chunks, %.2fs duration",
                len(pcm_bytes),
                len(current_utterance_chunks),
                duration,
            )

            wav_bytes = pcm_to_wav_bytes(pcm_bytes)
            logging.info("Converted PCM to WAV (%s bytes)", len(wav_bytes))

            current_utterance_chunks = []
            utterance_start_time = None

            try:
                transcript = audio.transcribe_audio_bytes(wav_bytes)
                logging.info("User said: %s", transcript)

                if transcript.strip():
                    agent_payload = {
                        "prompt": transcript,
                        "metadata": {
                            "source": "facetime_call",
                            "call_active": call_manager.call_active,
                            "audio_length_bytes": len(wav_bytes),
                            "duration_seconds": duration,
                            "audio_format": "wav",
                        },
                    }

                    try:
                        response = safe_post(agent_s_client, "/api/chat", agent_payload)

                        if response and response.status_code == 200:
                            result = response.json()
                            response_text = result.get("response", "")

                            if response_text:
                                logging.info("Desktop Operator response: %s...", response_text[:100])
                                try:
                                    response_audio = audio.synthesize_speech_from_text(
                                        response_text
                                    )
                                    call_manager.send_audio_to_output(response_audio)
                                    logging.info(
                                        "Sent %s bytes of synthesized audio to FaceTime",
                                        len(response_audio),
                                    )
                                except Exception as exc:
                                    logging.error("Failed to synthesize speech: %s", exc)
                        else:
                            logging.warning("Desktop Operator unavailable, using fallback response")
                            fallback_text = "I understand. Let me process that for you."

                            try:
                                fallback_audio = audio.synthesize_speech_from_text(
                                    fallback_text
                                )
                                call_manager.send_audio_to_output(fallback_audio)
                            except Exception as exc:
                                logging.error("Failed to synthesize fallback speech: %s", exc)

                    except Exception as exc:
                        logging.error("Error communicating with Desktop Operator: %s", exc)

            except audio.FishAudioError as exc:
                logging.error("Failed to transcribe audio: %s", exc)
            except Exception as exc:
                logging.error("Unexpected error during transcription: %s", exc)

        except Exception as exc:
            logging.error("Error handling utterance end: %s", exc, exc_info=True)

    @sio.on("utterance_cancelled")
    def on_utterance_cancelled(data):
        """Handle cancelled utterance, such as one below the VAD duration."""
        global current_utterance_chunks, utterance_start_time
        reason = data.get("reason", "unknown")
        duration = data.get("duration", 0)
        logging.info(
            "UTTERANCE CANCELLED - Reason: %s, Duration: %.2fs",
            reason,
            duration,
        )
        current_utterance_chunks = []
        utterance_start_time = None

    @sio.on("playback_interrupted")
    def on_playback_interrupted(_data):
        """Handle notification that playback was interrupted by user speech."""
        logging.info("Playback interrupted by user speech")

    @sio.on("recording_started")
    def on_recording_started(_data):
        logging.info("Recording started confirmation received")

    @sio.on("recording_stopped")
    def on_recording_stopped(_data):
        logging.info("Recording stopped confirmation received")

    @sio.on("error")
    def on_error(data):
        logging.error("Error from call service: %s", data)

"""Audio synthesis and local playback helpers."""

from __future__ import annotations

import io
import logging
import os
from typing import Any, Optional, Tuple

from app.audio import fish_client as audio


_audio_playing = False


def synthesize_speech_payload(
    text: str,
    *,
    voice: Optional[str] = None,
    audio_format: Optional[str] = None,
) -> Tuple[bytes, str]:
    """Synthesize speech and return audio bytes with best-effort content type."""
    normalized_voice = (
        voice.strip() if isinstance(voice, str) and voice.strip() else None
    )
    normalized_format = (
        audio_format.strip()
        if isinstance(audio_format, str) and audio_format.strip()
        else None
    )

    audio_bytes = audio.synthesize_speech_from_text(
        str(text),
        voice=normalized_voice,
        audio_format=normalized_format,
    )

    content_type_key = normalized_format.lower() if normalized_format else ""
    content_type = audio.AUDIO_FORMAT_CONTENT_TYPES.get(
        content_type_key,
        audio.DEFAULT_AUDIO_CONTENT_TYPE,
    )
    return audio_bytes, content_type


def play_audio_bytes(
    audio_bytes: bytes,
    *,
    audio_format: Optional[str] = None,
    output_device: Optional[str] = None,
) -> None:
    """Play synthesized audio through the requested output device if available."""
    global _audio_playing

    if not audio_bytes:
        logging.debug("No audio bytes provided for playback")
        return

    try:
        import sounddevice as sd  # type: ignore
        import soundfile as sf  # type: ignore
    except Exception as exc:  # pragma: no cover - runtime environment specific
        logging.error("Audio playback libraries unavailable: %s", exc)
        return

    if _audio_playing:
        try:
            sd.stop()
            logging.info("Interrupted previous audio playback for new prompt")
        except Exception as exc:
            logging.debug("Failed to stop previous audio: %s", exc)

    device_name = (
        output_device
        or os.getenv("VOICE_SUMMARY_OUTPUT_DEVICE")
        or os.getenv("CURRENT_ACTION_AUDIO_DEVICE")
        or os.getenv("AUDIO_OUTPUT_DEVICE")
    )

    device_index: Optional[int] = None
    if device_name:
        try:
            devices = sd.query_devices()
        except Exception as exc:  # pragma: no cover - defensive
            logging.error("Unable to query audio devices: %s", exc)
        else:
            lowered = device_name.lower()
            for idx, device in enumerate(devices):
                if device.get("max_output_channels", 0) <= 0:
                    continue
                if lowered in device.get("name", "").lower():
                    device_index = idx
                    break
            if device_index is None:
                logging.warning(
                    "Requested audio output device '%s' not found, using system default",
                    device_name,
                )

    data: Optional[Any] = None
    sample_rate: Optional[int] = None

    try:
        with sf.SoundFile(io.BytesIO(audio_bytes)) as sound_file:
            sample_rate = int(sound_file.samplerate)
            data = sound_file.read(dtype="float32")
    except Exception as exc:
        logging.debug("Primary audio decode failed (%s); attempting fallback", exc)
        if not audio_format or audio_format.lower() != "mp3":
            logging.error("Unable to decode audio for playback: %s", exc)
            return

        try:
            from pydub import AudioSegment
            import numpy as np
        except Exception as inner_exc:  # pragma: no cover - defensive
            logging.error("MP3 playback fallback unavailable: %s", inner_exc)
            return

        segment = AudioSegment.from_file(io.BytesIO(audio_bytes), format="mp3")
        sample_rate = int(segment.frame_rate)
        samples = np.array(segment.get_array_of_samples(), dtype=np.float32)
        max_val = float(1 << (segment.sample_width * 8 - 1))
        if max_val:
            samples /= max_val
        if segment.channels > 1:
            data = samples.reshape((-1, segment.channels))
        else:
            data = samples

    if data is None or sample_rate is None:
        logging.error("Decoded audio data unavailable for playback")
        return

    try:
        _audio_playing = True
        sd.play(data, sample_rate, device=device_index)
        sd.wait()
    except Exception as exc:  # pragma: no cover - runtime specific
        logging.error("Audio playback failed: %s", exc)
    finally:
        _audio_playing = False

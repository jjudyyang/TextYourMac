"""Agent route support helpers."""

from __future__ import annotations

import base64
import logging
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4


class ScreenshotError(RuntimeError):
    pass


def capture_screenshot() -> str:
    """Capture the primary display and return it base64 encoded."""
    temp_dir = Path(tempfile.gettempdir())
    temp_path = temp_dir / f"agent_s_{uuid4().hex}.png"
    try:
        subprocess.run(["screencapture", "-x", str(temp_path)], check=True)
        encoded = base64.b64encode(temp_path.read_bytes()).decode("ascii")
        return encoded
    except (subprocess.CalledProcessError, FileNotFoundError) as exc:
        raise ScreenshotError("Failed to capture screenshot") from exc
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            logging.warning("Could not delete temporary screenshot %s", temp_path)

"""Environment loading for the local TextYourMac backend."""

from __future__ import annotations

from pathlib import Path
import os

from dotenv import dotenv_values, load_dotenv


BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
ROOT_ENV_PATH = PROJECT_ROOT / ".env"
BACKEND_ENV_PATH = BACKEND_DIR / ".env"


def load_backend_env() -> None:
    """Load root env globally, with process env taking final precedence."""
    load_dotenv(dotenv_path=ROOT_ENV_PATH, override=False)

    for key, value in dotenv_values(BACKEND_ENV_PATH).items():
        if value is None or not value.strip() or key in os.environ:
            continue
        os.environ[key] = value

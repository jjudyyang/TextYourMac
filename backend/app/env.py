"""Environment loading for the local TextYourMac backend."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv


BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
ROOT_ENV_PATH = PROJECT_ROOT / ".env"
BACKEND_ENV_PATH = BACKEND_DIR / ".env"


def load_backend_env() -> None:
    """Load shared env first, then let backend/.env win for local backend runs."""
    load_dotenv(dotenv_path=ROOT_ENV_PATH, override=False)
    load_dotenv(dotenv_path=BACKEND_ENV_PATH, override=True)

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import requests


PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"


class LLMError(Exception):
    pass


class LLMConfigError(LLMError):
    pass


class LLMApiError(LLMError):
    pass


class LLMParseError(LLMError):
    pass


def _openai_api_key() -> str:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key or not api_key.strip():
        raise LLMConfigError("OPENAI_API_KEY is required")
    return api_key.strip()


def _extract_output_text(response_body: dict[str, Any]) -> str:
    output_text = response_body.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text

    parts: list[str] = []
    for item in response_body.get("output", []):
        for content in item.get("content", []):
            if content.get("type") == "output_text":
                text = content.get("text")
                if isinstance(text, str):
                    parts.append(text)

    if not parts:
        raise LLMParseError("OpenAI response did not include output text")
    return "".join(parts)


def create_structured_response(
    *,
    instructions: str,
    user_text: str,
    schema_name: str,
    schema: dict[str, Any],
) -> dict[str, Any]:
    model = os.getenv("OPENAI_CALENDAR_MODEL", os.getenv("OPENAI_MODEL", "gpt-5-mini"))

    response = requests.post(
        OPENAI_RESPONSES_URL,
        headers={
            "Authorization": f"Bearer {_openai_api_key()}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "instructions": instructions,
            "input": user_text,
            "max_output_tokens": 300,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "strict": True,
                    "schema": schema,
                }
            },
        },
        timeout=30,
    )
    if not response.ok:
        raise LLMApiError(
            f"OpenAI API returned {response.status_code}: {response.text}"
        )

    output_text = _extract_output_text(response.json())
    try:
        return json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise LLMParseError(f"OpenAI returned invalid JSON: {exc}") from exc

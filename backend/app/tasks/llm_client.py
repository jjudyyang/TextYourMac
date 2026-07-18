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

    return _create_structured_response(
        instructions=instructions,
        input_payload=user_text,
        schema_name=schema_name,
        schema=schema,
        model=model,
        max_output_tokens=300,
    )


def create_multimodal_structured_response(
    *,
    instructions: str,
    user_text: str,
    image_urls: list[str],
    schema_name: str,
    schema: dict[str, Any],
) -> dict[str, Any]:
    model = os.getenv("OPENAI_MEDIA_MODEL", os.getenv("OPENAI_MODEL", "gpt-5-mini"))
    content: list[dict[str, Any]] = [{"type": "input_text", "text": user_text}]
    for image_url in image_urls:
        content.append(
            {
                "type": "input_image",
                "image_url": image_url,
                "detail": "auto",
            }
        )

    return _create_structured_response(
        instructions=instructions,
        input_payload=[{"role": "user", "content": content}],
        schema_name=schema_name,
        schema=schema,
        model=model,
        max_output_tokens=800,
    )


def _create_structured_response(
    *,
    instructions: str,
    input_payload: Any,
    schema_name: str,
    schema: dict[str, Any],
    model: str,
    max_output_tokens: int,
) -> dict[str, Any]:

    response = requests.post(
        OPENAI_RESPONSES_URL,
        headers={
            "Authorization": f"Bearer {_openai_api_key()}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "instructions": instructions,
            "input": input_payload,
            "max_output_tokens": max_output_tokens,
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

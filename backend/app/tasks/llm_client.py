from __future__ import annotations

import json
import os
from typing import Any

from openai import OpenAI, OpenAIError

from app.env import load_backend_env


load_backend_env()

DEFAULT_CHAT_MAX_OUTPUT_TOKENS = 25_000
DEFAULT_MEDIA_MAX_OUTPUT_TOKENS = 25_000
DEFAULT_CALENDAR_MAX_OUTPUT_TOKENS = 2_000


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
            if content.get("type") in {"output_text", "text"}:
                text = content.get("text")
                if isinstance(text, str):
                    parts.append(text)

    if not parts:
        incomplete_details = response_body.get("incomplete_details")
        reason = None
        if isinstance(incomplete_details, dict):
            reason = incomplete_details.get("reason")
        if response_body.get("status") == "incomplete" and reason == "max_output_tokens":
            raise LLMParseError("OpenAI hit max_output_tokens before returning visible text")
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
        max_output_tokens=_env_int(
            "OPENAI_CALENDAR_MAX_OUTPUT_TOKENS",
            DEFAULT_CALENDAR_MAX_OUTPUT_TOKENS,
        ),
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
        max_output_tokens=_env_int(
            "OPENAI_MEDIA_MAX_OUTPUT_TOKENS",
            DEFAULT_MEDIA_MAX_OUTPUT_TOKENS,
        ),
    )


def create_multimodal_text_response(
    *,
    instructions: str,
    user_text: str,
    image_urls: list[str],
    max_output_tokens: int | None = None,
) -> str:
    model = os.getenv("OPENAI_MEDIA_MODEL", os.getenv("OPENAI_MODEL", "gpt-5-mini"))
    token_budget = max_output_tokens or _env_int(
        "OPENAI_MEDIA_MAX_OUTPUT_TOKENS",
        DEFAULT_MEDIA_MAX_OUTPUT_TOKENS,
    )
    content: list[dict[str, Any]] = [{"type": "input_text", "text": user_text}]
    for image_url in image_urls:
        content.append(
            {
                "type": "input_image",
                "image_url": image_url,
                "detail": "auto",
            }
        )

    try:
        response = _openai_client().responses.create(
            model=model,
            instructions=instructions,
            input=[{"role": "user", "content": content}],
            max_output_tokens=token_budget,
            **_reasoning_kwargs(model, "OPENAI_REASONING_EFFORT"),
        )
    except OpenAIError as exc:
        raise LLMApiError(_openai_sdk_error_message(exc)) from exc

    output_text = getattr(response, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    return _extract_output_text(_response_to_dict(response)).strip()


def create_text_response(
    *,
    instructions: str,
    user_text: str,
    max_output_tokens: int | None = None,
    use_web_search: bool = False,
    force_web_search: bool = False,
    use_code_interpreter: bool = False,
    use_file_search: bool = False,
) -> str:
    model = os.getenv("OPENAI_CHAT_MODEL", os.getenv("OPENAI_MODEL", "gpt-5-mini"))
    token_budget = max_output_tokens or _env_int(
        "OPENAI_CHAT_MAX_OUTPUT_TOKENS",
        DEFAULT_CHAT_MAX_OUTPUT_TOKENS,
    )
    tools = _text_response_tools(
        use_web_search=use_web_search,
        use_code_interpreter=use_code_interpreter,
        use_file_search=use_file_search,
    )
    if force_web_search:
        tools = [tool for tool in tools if tool.get("type") == "web_search"]

    tool_kwargs: dict[str, Any] = {}
    if tools:
        tool_kwargs["tools"] = tools
        tool_kwargs["tool_choice"] = "required" if force_web_search else "auto"

    try:
        response = _openai_client().responses.create(
            model=model,
            instructions=instructions,
            input=user_text,
            max_output_tokens=token_budget,
            **tool_kwargs,
            **_reasoning_kwargs(model, "OPENAI_CHAT_REASONING_EFFORT"),
        )
    except OpenAIError as exc:
        raise LLMApiError(_openai_sdk_error_message(exc)) from exc

    output_text = getattr(response, "output_text", None)
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()

    return _extract_output_text(_response_to_dict(response)).strip()


def _create_structured_response(
    *,
    instructions: str,
    input_payload: Any,
    schema_name: str,
    schema: dict[str, Any],
    model: str,
    max_output_tokens: int,
) -> dict[str, Any]:

    try:
        response = _openai_client().responses.create(
            model=model,
            instructions=instructions,
            input=input_payload,
            max_output_tokens=max_output_tokens,
            **_reasoning_kwargs(model, "OPENAI_REASONING_EFFORT"),
            text={
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "strict": True,
                    "schema": schema,
                },
            },
        )
    except OpenAIError as exc:
        raise LLMApiError(_openai_sdk_error_message(exc)) from exc

    response_body = _response_to_dict(response)
    output_text = getattr(response, "output_text", None)
    if not isinstance(output_text, str) or not output_text.strip():
        output_text = _extract_output_text(response_body)

    try:
        return json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise LLMParseError(f"OpenAI returned invalid JSON: {exc}") from exc


def _openai_client() -> OpenAI:
    return OpenAI(api_key=_openai_api_key(), max_retries=3, timeout=30)


def _response_to_dict(response: Any) -> dict[str, Any]:
    if hasattr(response, "model_dump"):
        data = response.model_dump()
        if isinstance(data, dict):
            return data

    if hasattr(response, "to_dict"):
        data = response.to_dict()
        if isinstance(data, dict):
            return data

    return {}


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if not value or not value.strip():
        return default

    try:
        parsed = int(value.strip())
    except ValueError:
        return default

    return parsed if parsed > 0 else default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default

    return value.strip().lower() not in {"0", "false", "no", "off"}


def _env_csv(name: str) -> list[str]:
    value = os.getenv(name)
    if not value:
        return []

    return [part.strip() for part in value.split(",") if part.strip()]


def _text_response_tools(
    *,
    use_web_search: bool,
    use_code_interpreter: bool,
    use_file_search: bool,
) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []

    if use_web_search and _env_bool("OPENAI_ENABLE_WEB_SEARCH", True):
        tools.append(
            {
                "type": "web_search",
                "search_context_size": _web_search_context_size(),
            }
        )

    if use_code_interpreter and _env_bool("OPENAI_ENABLE_CODE_INTERPRETER", True):
        memory_limit = os.getenv("OPENAI_CODE_INTERPRETER_MEMORY_LIMIT", "1g").strip()
        tools.append(
            {
                "type": "code_interpreter",
                "container": {
                    "type": "auto",
                    "memory_limit": memory_limit or "1g",
                },
            }
        )

    vector_store_ids = _env_csv("OPENAI_FILE_SEARCH_VECTOR_STORE_IDS")
    if use_file_search and vector_store_ids:
        tools.append(
            {
                "type": "file_search",
                "vector_store_ids": vector_store_ids,
                "max_num_results": _env_int("OPENAI_FILE_SEARCH_MAX_RESULTS", 3),
            }
        )

    return tools


def _web_search_context_size() -> str:
    context_size = os.getenv("OPENAI_WEB_SEARCH_CONTEXT_SIZE", "low").strip().lower()
    return context_size if context_size in {"low", "medium", "high"} else "low"


def _reasoning_kwargs(model: str, env_name: str) -> dict[str, Any]:
    if not _supports_reasoning(model):
        return {}

    effort = os.getenv(env_name, os.getenv("OPENAI_REASONING_EFFORT", "low")).strip()
    if not effort or effort.lower() == "default":
        return {}

    return {"reasoning": {"effort": effort}}


def _supports_reasoning(model: str) -> bool:
    normalized = model.lower()
    return normalized.startswith(("gpt-5", "o1", "o3", "o4"))


def _openai_sdk_error_message(exc: OpenAIError) -> str:
    status_code = getattr(exc, "status_code", None)
    code = getattr(exc, "code", None)

    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            code = code or error.get("code") or error.get("type")

    if status_code == 401 or code == "invalid_api_key":
        return "OpenAI API returned 401: invalid_api_key. Check OPENAI_API_KEY."

    if status_code:
        suffix = f": {code}" if code else ""
        return f"OpenAI API returned {status_code}{suffix}."

    return f"OpenAI request failed: {type(exc).__name__}."

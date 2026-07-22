import base64
import mimetypes
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from app.tasks.calendar.service import (
    CalendarUnsupportedQuery,
    answer_calendar_query,
    has_active_calendar_workflow,
    looks_like_calendar_query,
)
from app.tasks.calendar.session import clear_calendar_session
from app.tasks.conversation.session import (
    append_conversation_turn,
    clear_conversation_history,
    get_conversation_history,
)
from app.tasks.conversation.profile import user_context_prompt
from app.tasks.llm_client import (
    LLMConfigError,
    LLMError,
    create_multimodal_text_response,
    create_text_response,
)
from app.tasks.notion.client import NotionError, create_page_from_content
from app.tasks.notion.mcp import (
    NotionMcpConfigError,
    NotionMcpError,
    answer_notion_mcp_query,
    looks_like_notion_query,
    notion_mcp_configured,
)
from app.tasks.reply_policy import apply_reply_policy


class UnsupportedQuery(Exception):
    pass


TEXT_MESSAGE_REPLY_STYLE = """
Write like a good personal text message, not like an email or article.
Lead with the direct answer first.
Use casual iMessage phrasing: lowercase is fine, contractions are good, and
short fragments are better than polished forecast/news wording.
Texting is fast, informal, and highly context-driven. Adapt tone, length, and
timing to the relationship and situation.
Match the user's pace and mirror their tone. Use conversation context before
responding.
Never ask follow-up questions, clarifying questions, or conversation-continuing
questions. Do not end with a question. If details are missing, state what is
missing as a short sentence or instruction.
If an action needs confirmation, use an instruction like "k or okay confirms.
no cancels" instead of a question.
For simple questions, use 1 to 3 short sentences and aim to stay under about
320 characters. A single SMS is commonly 160 GSM-7 characters, while Unicode
characters such as emoji or smart punctuation can reduce one segment to about
70 characters, and longer messages may be split into multiple segments.
Avoid emoji, smart quotes, long dashes, markdown headings, tables, long
paragraphs, and customer-support phrasing. If a list is useful, use at most 3
short "-" bullets.
Avoid stiff openers like "Currently", "At this time", "Overnight will",
"According to", "I apologize", and "Sure, here is".
For temperatures, prefer plain ASCII like "23c" or "73f" instead of "23°C".
For weather/current-info replies, use this style:
good: "toronto rn: mostly cloudy, 23c. clears tonight, low 16-17. sunny in the morning."
bad: "Currently mostly cloudy and 23°C in Toronto. Overnight will clear with a low around 16-17°C; sunny by morning."
Only write more when the user asks for detail or the answer would be unsafe or
misleading without a little context.
""".strip()


def handle_query(
    text: str,
    content: str | None = None,
    sender_id: str | None = None,
    content_items: list[dict] | None = None,
    tool_hints: list[str] | None = None,
):
    result = _handle_query(
        text,
        content=content,
        sender_id=sender_id,
        content_items=content_items,
        tool_hints=tool_hints,
    )
    return _apply_reply_policy_to_result(result)


def _handle_query(
    text: str,
    content: str | None = None,
    sender_id: str | None = None,
    content_items: list[dict] | None = None,
    tool_hints: list[str] | None = None,
):
    request_text = _request_text_from_context(text)
    addressed_tool, request_text = _extract_tool_address(request_text)
    normalized = request_text.strip().lower()
    hints = set(tool_hints or [])
    if addressed_tool:
        hints.add(addressed_tool)
    implicit_notion_add = _looks_like_implicit_notion_add_request(
        request_text,
        addressed_tool=addressed_tool,
    )

    if _looks_like_conversation_start_request(request_text):
        _clear_active_conversation(sender_id)
        return {
            "ok": True,
            "intent": "conversation_start",
            "answer": "fresh chat started",
        }

    if _looks_like_conversation_end_request(request_text):
        _clear_active_conversation(sender_id)
        return {
            "ok": True,
            "intent": "conversation_end",
            "answer": "got it, next message starts fresh",
        }

    if has_active_calendar_workflow(sender_id):
        try:
            return answer_calendar_query(request_text, sender_id=sender_id)
        except CalendarUnsupportedQuery:
            clear_calendar_session(sender_id)

    if _looks_like_memory_reset_request(request_text):
        _clear_active_conversation(sender_id)
        return {
            "ok": True,
            "intent": "conversation_memory_reset",
            "answer": "Okay, I cleared this chat's short-term memory.",
        }

    direct_notion_page = _direct_notion_page_request(
        request_text,
        content=content,
        content_items=content_items,
    )
    if direct_notion_page:
        return _create_direct_notion_page_from_context(
            request_text,
            content=content,
            content_items=content_items,
            page_title=direct_notion_page,
        )

    if implicit_notion_add:
        return _answer_notion_task(
            request_text,
            content=content,
            content_items=content_items,
        )

    if _looks_like_notion_research_page_request(
        request_text,
        content=content,
        content_items=content_items,
        addressed_tool=addressed_tool,
    ):
        return _create_notion_research_page(request_text, sender_id=sender_id)

    if normalized == "create a notion page from this supplied content.":
        if not content or not str(content).strip():
            return {
                "ok": False,
                "intent": "create_notion_page",
                "error": "content is required",
            }

        try:
            data = create_page_from_content(str(content).strip())
        except NotionError as exc:
            fallback = _create_notion_page_via_mcp(
                str(content).strip(),
                title=None,
                direct_error=exc,
            )
            if fallback:
                return fallback
            return {
                "ok": False,
                "intent": "create_notion_page",
                "error": str(exc),
            }

        return {
            "ok": True,
            "intent": "create_notion_page",
            "answer": f"Created Notion page: {data['title']}.",
            "data": data,
        }

    if _looks_like_image_summary_request(request_text, content_items):
        return _answer_image_context(content_items)

    if _looks_like_image_question_request(request_text, content_items):
        return _answer_image_question(request_text, content_items)

    if looks_like_notion_query(request_text) or "notion" in hints:
        return _answer_notion_task(
            request_text,
            content=content,
            content_items=content_items,
        )

    calendar_requested = looks_like_calendar_query(request_text) or (
        "calendar" in hints and _looks_like_calendar_action_request(request_text)
    )
    if calendar_requested:
        try:
            result = answer_calendar_query(request_text, sender_id=sender_id)
            return _enrich_calendar_result_with_image_context(result, content_items)
        except CalendarUnsupportedQuery:
            if _extracted_image_contexts(content_items):
                return _clarify_image_action(content_items)
            raise UnsupportedQuery(f"Unsupported query: {request_text}")

    if _extracted_image_contexts(content_items):
        return _clarify_image_action(content_items)

    return _answer_general_chat(request_text, sender_id=sender_id)


def _answer_notion_task(
    request_text: str,
    *,
    content: str | None,
    content_items: list[dict] | None,
) -> dict[str, Any]:
    notion_content = _notion_task_content(content, content_items)
    notion_text = _notion_task_text(request_text)

    try:
        if notion_mcp_configured():
            return answer_notion_mcp_query(notion_text, content=notion_content)
    except NotionMcpConfigError as exc:
        return {
            "ok": False,
            "intent": "notion_mcp",
            "answer": str(exc),
            "error": "notion_mcp_config_required",
        }
    except NotionMcpError as exc:
        return {
            "ok": False,
            "intent": "notion_mcp",
            "answer": "I could not finish the Notion MCP task yet.",
            "error": str(exc),
        }

    return {
        "ok": False,
        "intent": "notion_mcp",
        "answer": (
            "Fuzzy Notion tasks need Notion MCP connected. Run "
            "`uv run python scripts/notion/mcp_auth.py`, or set "
            "NOTION_MCP_ACCESS_TOKEN/NOTION_MCP_AUTHORIZATION."
        ),
        "error": "notion_mcp_config_required",
    }


def _apply_reply_policy_to_result(result: dict[str, Any]) -> dict[str, Any]:
    answer = result.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        return result

    shaped = apply_reply_policy(answer)
    if shaped == answer:
        return result

    updated = dict(result)
    updated["answer"] = shaped
    return updated


def _request_text_from_context(text: str) -> str:
    lines = text.splitlines()
    if not lines:
        return text

    first_line = lines[0].strip()
    prefix = "User asked:"
    if first_line.lower().startswith(prefix.lower()):
        return first_line[len(prefix) :].strip()
    return text


def _extract_tool_address(text: str) -> tuple[str | None, str]:
    match = re.match(
        r"^\s*(?:hey|hi|hello)\s+(notion|calendar)\b[:,]?\s*(.*)$",
        text,
        re.I | re.S,
    )
    if not match:
        return None, text

    tool = match.group(1).lower()
    rest = match.group(2).strip()
    if not rest:
        return tool, text.strip()
    rest = re.sub(r"^(?:can you|could you|please)\s+", "", rest, flags=re.I)
    return tool, rest.strip()


def _looks_like_calendar_action_request(text: str) -> bool:
    normalized = text.lower()
    action_words = [
        "add",
        "book",
        "calendar",
        "create",
        "event",
        "meeting",
        "schedule",
    ]
    return any(word in normalized for word in action_words)


def _looks_like_implicit_notion_add_request(
    text: str,
    *,
    addressed_tool: str | None,
) -> bool:
    normalized = text.strip().lower()
    if addressed_tool == "calendar" or re.search(r"\bcalendar\b", normalized):
        return False

    command_pattern = (
        r"^\s*(?:please\s+)?(?:add|append|save|put|capture|send)\b"
        r"|\b(?:can you|could you|please)\s+"
        r"(?:add|append|save|put|capture|send)\b"
    )
    if not re.search(command_pattern, normalized):
        return False

    destination_pattern = (
        r"\b(?:to|into|in)\s+"
        r"(?:(?:my|our|the|a|an|your)\s+)?"
        r"[a-z][a-z0-9_-]*(?:\s+[a-z][a-z0-9_-]*){0,8}\b"
    )
    return bool(re.search(destination_pattern, normalized))


def _notion_task_text(text: str) -> str:
    cleaned = text.strip()
    if "notion" in cleaned.lower():
        return cleaned
    return f"In Notion, {cleaned}"


def _notion_task_content(
    content: str | None,
    content_items: list[dict] | None,
) -> str | None:
    if content and str(content).strip():
        return str(content).strip()

    contexts = _extracted_image_contexts(content_items)
    if not contexts:
        return None

    joined = "\n\n".join(_format_notion_image_context(context) for context in contexts)
    return joined.strip() or None


def _clear_active_conversation(sender_id: str | None) -> None:
    clear_conversation_history(sender_id)
    clear_calendar_session(sender_id)


def _looks_like_conversation_start_request(text: str) -> bool:
    normalized = text.strip().lower().strip(".! ")
    return normalized in {
        "fresh chat",
        "new chat",
        "new conversation",
        "start chat",
        "start conversation",
        "start over",
    }


def _looks_like_conversation_end_request(text: str) -> bool:
    normalized = text.strip().lower().strip(".! ")
    return normalized in {
        "bye",
        "goodbye",
        "thanks",
        "thank you",
        "ty",
        "thx",
    }


def _looks_like_memory_reset_request(text: str) -> bool:
    normalized = text.strip().lower().strip(".! ")
    return normalized in {
        "clear chat memory",
        "clear conversation memory",
        "forget this conversation",
        "forget this chat",
        "reset chat",
        "reset conversation",
    }


def _direct_notion_page_request(
    text: str,
    *,
    content: str | None,
    content_items: list[dict] | None,
) -> str | None:
    normalized = text.lower()
    if "notion" not in normalized or "page" not in normalized:
        return None
    if not any(word in normalized for word in ["add", "create", "save", "put"]):
        return None
    if not (content and str(content).strip()) and not _extracted_image_contexts(
        content_items
    ):
        return None
    return _extract_requested_page_title(text)


def _looks_like_notion_research_page_request(
    text: str,
    *,
    content: str | None,
    content_items: list[dict] | None,
    addressed_tool: str | None,
) -> bool:
    if content and str(content).strip():
        return False
    if _extracted_image_contexts(content_items):
        return False

    normalized = text.lower()
    if addressed_tool != "notion" and "notion" not in normalized:
        return False
    if (
        addressed_tool != "notion"
        and "page" not in normalized
        and "notion" not in normalized
    ):
        return False

    research_words = [
        "around me",
        "best",
        "build",
        "cheaper",
        "compile",
        "find",
        "list",
        "make",
        "nearby",
        "price",
        "prices",
        "pull together",
        "put together",
        "recommend",
        "recipe",
        "recipes",
        "research",
        "restaurant",
        "restaurants",
        "showtime",
        "showtimes",
        "spots",
        "theater",
        "theaters",
        "theatre",
        "theatres",
        "watch",
        "weather",
        "write",
    ]
    return any(word in normalized for word in research_words)


def _create_notion_research_page(
    request_text: str,
    *,
    sender_id: str | None,
) -> dict[str, Any]:
    page_title = None
    page_content = None
    try:
        page_content = create_text_response(
            instructions=_notion_research_page_instructions(),
            user_text=_notion_research_page_input(request_text, sender_id=sender_id),
            use_web_search=True,
            force_web_search=True,
            use_file_search=False,
        )
        page_content = _normalize_notion_page_content(page_content)
        page_title = _extract_requested_page_title(request_text) or _title_from_page_content(
            page_content
        )
        data = create_page_from_content(page_content, title=page_title)
    except LLMConfigError as exc:
        return {
            "ok": False,
            "intent": "create_notion_page",
            "answer": "i need OPENAI_API_KEY fixed before i can research that",
            "error": str(exc),
        }
    except LLMError as exc:
        return {
            "ok": False,
            "intent": "create_notion_page",
            "answer": "i couldn't research that Notion page yet",
            "error": str(exc),
        }
    except NotionError as exc:
        if page_content:
            fallback = _create_notion_page_via_mcp(
                page_content,
                title=page_title,
                direct_error=exc,
            )
            if fallback:
                return fallback
        return {
            "ok": False,
            "intent": "create_notion_page",
            "answer": "couldn't make the Notion page yet",
            "error": str(exc),
        }

    return {
        "ok": True,
        "intent": "create_notion_page",
        "answer": _created_notion_page_answer(data),
        "data": data,
    }


def _create_notion_page_via_mcp(
    content: str,
    *,
    title: str | None,
    direct_error: Exception,
) -> dict[str, Any] | None:
    try:
        if not notion_mcp_configured():
            return _notion_page_creation_failure(
                direct_error,
                "Notion MCP is not connected",
            )
        request = "Create a new Notion page with the supplied content."
        if title:
            request = f"Create a new Notion page titled {title} with the supplied content."
        result = answer_notion_mcp_query(request, content=content)
    except NotionMcpError as exc:
        return _notion_page_creation_failure(direct_error, exc)

    if not result.get("ok"):
        return _notion_page_creation_failure(
            direct_error,
            result.get("answer") or result.get("error") or "Notion MCP failed",
        )

    mcp_data = dict(result.get("data") or {})
    data = {
        "title": mcp_data.get("title") or title or "TextYourMac Note",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "content_preview": content[:120],
        "url": mcp_data.get("page_url"),
        "fake": False,
        "page_id": mcp_data.get("page_id"),
        "via": "notion_mcp",
        "direct_error": str(direct_error),
        "mcp": mcp_data,
    }
    return {
        "ok": True,
        "intent": "create_notion_page",
        "answer": _created_notion_page_answer(data),
        "data": data,
    }


def _notion_page_creation_failure(
    direct_error: Exception,
    mcp_error: Exception | str,
) -> dict[str, Any]:
    direct_message = str(direct_error)
    mcp_message = str(mcp_error)
    return {
        "ok": False,
        "intent": "create_notion_page",
        "answer": (
            "notion page creation is blocked rn: "
            f"{_notion_direct_problem_label(direct_message)}, and "
            f"{_notion_mcp_problem_label(mcp_message)}"
        ),
        "error": f"direct Notion: {direct_message}; Notion MCP: {mcp_message}",
        "data": {
            "direct_error": direct_message,
            "mcp_error": mcp_message,
        },
    }


def _notion_direct_problem_label(message: str) -> str:
    normalized = message.lower()
    if "notion_token" in normalized or "notion_parent_page_id" in normalized:
        return "direct Notion keys are missing"
    if "401" in normalized or "unauthorized" in normalized:
        return "direct Notion token is invalid"
    if "403" in normalized or "restricted_resource" in normalized:
        return "direct Notion integration lacks page access"
    return "direct Notion API failed"


def _notion_mcp_problem_label(message: str) -> str:
    normalized = message.lower()
    if "invalid_api_key" in normalized or "incorrect api key" in normalized:
        return "OpenAI key for Notion MCP is invalid"
    if "openai_api_key is required" in normalized:
        return "OpenAI key for Notion MCP is missing"
    if "not connected" in normalized or "token" in normalized:
        return "Notion MCP is not connected"
    if "401" in normalized:
        return "Notion MCP auth failed"
    return "Notion MCP failed"


def _notion_research_page_instructions() -> str:
    return f"""
    You create concise Notion-ready markdown pages from user requests.
    {TEXT_MESSAGE_REPLY_STYLE}
    Use web search for facts, recent lists, current rankings, award nominees,
    dates, and anything time-sensitive.
    Make the best reasonable interpretation when the request is broad or fuzzy.
    Use recent conversation history to resolve references like "these",
    "that", "those", "them", "it", or "ones".
    Do not ask follow-up questions.
    For "Oscar movies from the past 4 years", interpret this as Best Picture
    nominees and winners from the last four Academy Awards unless the user
    explicitly asks for every category.
    Put a clear title on the first line. Then include short sections, bullets,
    and a practical watchlist note when useful.
    Keep it useful as a Notion page, not a chat reply.
    """.strip()


def _notion_research_page_input(
    request_text: str,
    *,
    sender_id: str | None,
) -> str:
    user_context = user_context_prompt()
    history_context = _recent_conversation_context_for_notion(sender_id)
    return _join_prompt_sections(
        f"Today: {date.today().isoformat()}",
        user_context,
        history_context,
        f"Current user request:\n{request_text.strip()}",
        "Create the full page content now. Do not ask for missing details.",
    )


def _recent_conversation_context_for_notion(sender_id: str | None) -> str:
    history = get_conversation_history(sender_id)
    if not history:
        return ""

    lines = ["Recent conversation with this sender:"]
    for turn in history[-4:]:
        user_text = str(turn.get("user") or "").strip()
        assistant_text = str(turn.get("assistant") or "").strip()
        if user_text:
            lines.append(f"User: {user_text}")
        if assistant_text:
            lines.append(f"Assistant: {assistant_text}")
    return "\n".join(lines)


def _normalize_notion_page_content(content: str) -> str:
    cleaned = str(content or "").strip()
    return cleaned or "Untitled Notion page"


def _title_from_page_content(content: str) -> str | None:
    first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
    cleaned = first_line.strip("#*-_ ")
    return cleaned[:80] if cleaned else None


def _created_notion_page_answer(data: dict[str, Any]) -> str:
    url = data.get("url")
    if isinstance(url, str) and url.strip():
        return f"here's the Notion link: {url.strip()}. tell me any edits and i'll adjust it"

    title = data.get("title")
    if isinstance(title, str) and title.strip():
        return f"made the Notion page: {title.strip()}"
    return "made the Notion page"


def _extract_requested_page_title(text: str) -> str | None:
    patterns = [
        r"\bcalled\s+(.+)$",
        r"\bnamed\s+(.+)$",
        r"\btitled\s+(.+)$",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return _clean_requested_title(match.group(1))
    return None


def _clean_requested_title(value: str) -> str | None:
    cleaned = value.strip().strip("\"'“”‘’ .")
    cleaned = re.split(r"\s+(?:with|from|using|and include)\b", cleaned, maxsplit=1)[0]
    cleaned = cleaned.strip().strip("\"'“”‘’ .")
    return cleaned[:80] if cleaned else None


def _create_direct_notion_page_from_context(
    request_text: str,
    *,
    content: str | None,
    content_items: list[dict] | None,
    page_title: str | None,
) -> dict[str, Any]:
    page_content = _notion_page_content_from_request(
        request_text,
        content=content,
        content_items=content_items,
    )
    if not page_content:
        return {
            "ok": False,
            "intent": "create_notion_page",
            "answer": "send me what to put in the page",
            "error": "content is required",
        }

    try:
        data = create_page_from_content(page_content, title=page_title)
    except NotionError as exc:
        fallback = _create_notion_page_via_mcp(
            page_content,
            title=page_title,
            direct_error=exc,
        )
        if fallback:
            return fallback
        return {
            "ok": False,
            "intent": "create_notion_page",
            "answer": "couldn't make the Notion page yet",
            "error": str(exc),
        }

    return {
        "ok": True,
        "intent": "create_notion_page",
        "answer": f"made the Notion page: {data['title']}",
        "data": data,
    }


def _notion_page_content_from_request(
    request_text: str,
    *,
    content: str | None,
    content_items: list[dict] | None,
) -> str:
    pieces: list[str] = []
    if content and str(content).strip():
        pieces.append(str(content).strip())

    contexts = _extracted_image_contexts(content_items)
    if contexts:
        pieces.extend(_format_notion_image_context(context) for context in contexts)

    if pieces:
        return "\n\n".join(piece for piece in pieces if piece.strip())
    return request_text.strip()


def _format_notion_image_context(context: dict[str, Any]) -> str:
    lines: list[str] = []
    title = _clean_string(context.get("title"))
    summary = _clean_string(context.get("summary"))

    if title:
        lines.append(title)
    if summary and summary != title:
        lines.append(summary)

    details = _clean_string_list(context.get("details"), limit=10)
    if details:
        lines.append("Details:")
        lines.extend(f"- {detail}" for detail in details)

    menu_items = _format_menu_items(context.get("menu_items"), limit=20)
    if menu_items:
        lines.append("Items:")
        lines.extend(f"- {item}" for item in menu_items)

    text = _clean_string(context.get("text"))
    if text:
        lines.append("Visible text:")
        lines.append(text)

    return "\n".join(lines)


def _looks_like_image_summary_request(
    text: str,
    content_items: list[dict] | None,
) -> bool:
    if not _extracted_image_contexts(content_items):
        return False

    normalized = text.lower()
    summary_phrases = [
        "parse this image",
        "read this image",
        "describe this image",
        "tell me what",
        "what is in this image",
        "what's in this image",
        "what is on this image",
        "what's on this image",
        "what is on the menu",
        "what's on the menu",
        "what are the menu",
        "menu items",
        "ocr",
    ]
    return any(phrase in normalized for phrase in summary_phrases)


def _looks_like_image_question_request(
    text: str,
    content_items: list[dict] | None,
) -> bool:
    if not _extracted_image_contexts(content_items):
        return False

    normalized = text.lower()
    media_words = [
        "attachment",
        "book",
        "document",
        "flyer",
        "image",
        "menu",
        "page",
        "photo",
        "pic",
        "picture",
        "poster",
        "screenshot",
    ]
    question_words = ["what", "who", "where", "when", "why", "how", "read", "describe"]
    if any(word in normalized for word in media_words) and any(
        word in normalized for word in question_words
    ):
        return True

    followup_phrases = [
        "what is this",
        "what's this",
        "what is it",
        "what's it",
        "what does this say",
        "what does it say",
        "read this",
        "describe this",
    ]
    return any(phrase in normalized for phrase in followup_phrases)


def _clarify_image_action(content_items: list[dict] | None) -> dict[str, Any]:
    contexts = _extracted_image_contexts(content_items)
    if not contexts:
        raise UnsupportedQuery("Unsupported query: image context is unavailable")

    context = contexts[0]
    label = _clean_string(context.get("title")) or _clean_string(context.get("summary"))
    if label:
        opener = f"I can read this image. It looks like {label}."
    else:
        opener = "I can read this image."

    return {
        "ok": True,
        "intent": "image_action_clarification",
        "answer": (
            f"{opener} I can summarize it, answer a specific question about it, "
            "save it to Notion, or create a "
            "calendar event if there is date/time information."
        ),
        "data": {
            "media_context": contexts,
            "suggested_actions": [
                "summarize_image",
                "answer_image_question",
                "save_to_notion",
                "create_calendar_event",
            ],
        },
    }


def _answer_general_chat(text: str, *, sender_id: str | None) -> dict[str, Any]:
    history = get_conversation_history(sender_id)
    live_info_requested = _looks_like_live_info_request(text)
    try:
        answer = create_text_response(
            instructions=_general_chat_instructions(),
            user_text=_general_chat_input(text, history),
            use_web_search=True,
            force_web_search=live_info_requested,
            use_code_interpreter=(
                _looks_like_computation_request(text) and not live_info_requested
            ),
            use_file_search=True,
        )
        answer = apply_reply_policy(answer)
    except LLMConfigError as exc:
        return {
            "ok": False,
            "intent": "general_chat",
            "answer": "I need OPENAI_API_KEY configured before I can answer chat questions.",
            "error": str(exc),
        }
    except LLMError as exc:
        return {
            "ok": False,
            "intent": "general_chat",
            "answer": "I could not get a chat answer from OpenAI yet.",
            "error": str(exc),
        }

    append_conversation_turn(
        sender_id,
        user_text=text,
        assistant_text=answer,
        intent="general_chat",
    )

    return {
        "ok": True,
        "intent": "general_chat",
        "answer": answer,
    }


def _looks_like_live_info_request(text: str) -> bool:
    normalized = text.lower()
    live_phrases = [
        "weather",
        "forecast",
        "temperature",
        "right now",
        "latest",
        "current",
        "news",
        "score",
        "scores",
        "standings",
        "stock",
        "stocks",
        "crypto",
        "exchange rate",
        "price of",
        "open now",
        "hours",
        "traffic",
        "flight status",
        "near me",
        "local events",
        "concerts",
        "showtimes",
    ]
    if any(phrase in normalized for phrase in live_phrases):
        return True

    time_phrases = ["today", "tonight", "tomorrow", "this weekend"]
    live_domains = [
        "event",
        "events",
        "forecast",
        "game",
        "games",
        "news",
        "open",
        "schedule",
        "showtime",
        "weather",
    ]
    return (
        any(phrase in normalized for phrase in time_phrases)
        and any(domain in normalized for domain in live_domains)
    )


def _looks_like_computation_request(text: str) -> bool:
    normalized = text.lower()
    computation_phrases = [
        "calculate",
        "convert",
        "conversion",
        "equation",
        "how many",
        "interest",
        "mortgage",
        "percentage",
        "percent",
        "solve",
        "split the bill",
        "tip",
    ]
    if any(phrase in normalized for phrase in computation_phrases):
        return True

    return bool(re.search(r"\d", normalized)) and any(
        operator in normalized for operator in ["+", "*", "/", "%", "="]
    )


def _general_chat_instructions() -> str:
    return f"""
You are TextYourMac's general chat fallback.
{TEXT_MESSAGE_REPLY_STYLE}
Use OpenAI built-in tools when they are available:
- Use web search for weather, news, sports scores, prices, stocks, local hours,
  current facts, or anything time-sensitive.
- Use the python tool for exact calculations, unit conversions, equations, or
  multi-step numeric work.
- Use file search only when the user asks about stored knowledge or uploaded
  documents.
For web-sourced answers, keep the reply concise. Include a source only when the
user asks, when the answer is high-stakes, or when a link is genuinely useful.
Use recent conversation history to resolve short follow-ups like "yes", "that",
"convert it", "what about that", or missing context from the previous turn.
Use configured user context from the prompt before responding.
For location-dependent requests with no explicit place, use the configured
home/default location. If only a city is configured, use city-level context and
state that a precise address is needed only when the task needs street-level
accuracy.
If the user asks for medical, legal, financial, or safety advice, give general
information, avoid pretending to be a professional, and suggest appropriate
professional or urgent help when the situation could be serious.
Do not claim to take actions in local apps, calendars, Notion, files, or the
desktop unless that action was actually completed by this app. If the user asks
you to perform an unavailable action, say what you would need next instead of
pretending it is done.
""".strip()


def _general_chat_input(text: str, history: list[dict[str, Any]]) -> str:
    clean_text = text.strip()
    context = user_context_prompt()
    if not history:
        return _join_prompt_sections(
            context,
            "Conversation state: start of a fresh chat.",
            f"Current user message:\n{clean_text}",
        )

    lines = [
        "Conversation state: continuing an active chat.",
        "Recent conversation with this sender:",
    ]
    for turn in history[-8:]:
        user = _clean_string(turn.get("user"))
        assistant = _clean_string(turn.get("assistant"))
        if user:
            lines.append(f"User: {_truncate(user, 800)}")
        if assistant:
            lines.append(f"Assistant: {_truncate(assistant, 800)}")

    lines.append("")
    lines.append("Current user message:")
    lines.append(clean_text)
    return _join_prompt_sections(context, "\n".join(lines))


def _join_prompt_sections(*sections: str) -> str:
    return "\n\n".join(section.strip() for section in sections if section.strip())


def _answer_image_context(content_items: list[dict] | None) -> dict[str, Any]:
    contexts = _extracted_image_contexts(content_items)
    if not contexts:
        raise UnsupportedQuery("Unsupported query: image context is unavailable")

    answer = "\n\n".join(_format_image_context_answer(context) for context in contexts)
    return {
        "ok": True,
        "intent": "image_context",
        "answer": answer,
        "data": {
            "media_context": contexts,
        },
    }


def _answer_image_question(
    request_text: str,
    content_items: list[dict] | None,
) -> dict[str, Any]:
    contexts = _extracted_image_contexts(content_items)
    if not contexts:
        raise UnsupportedQuery("Unsupported query: image context is unavailable")

    image_urls = _image_data_urls_from_content_items(content_items)
    if not image_urls:
        return _answer_image_context(content_items)

    try:
        answer = create_multimodal_text_response(
            instructions=_image_question_instructions(),
            user_text=_image_question_input(request_text, contexts),
            image_urls=image_urls,
        )
        answer = apply_reply_policy(answer)
    except LLMConfigError as exc:
        return {
            "ok": False,
            "intent": "image_question",
            "answer": "i need OPENAI_API_KEY fixed before i can read that pic",
            "error": str(exc),
        }
    except LLMError as exc:
        return {
            "ok": False,
            "intent": "image_question",
            "answer": "i couldn't read that pic yet",
            "error": str(exc),
        }

    return {
        "ok": True,
        "intent": "image_question",
        "answer": answer,
        "data": {
            "media_context": contexts,
        },
    }


def _image_question_instructions() -> str:
    return f"""
    You answer questions about an attached image in an iMessage conversation.
    {TEXT_MESSAGE_REPLY_STYLE}
    Use the actual image first, then the extracted OCR/context in the prompt.
    If the answer is not visible or knowable from the image, say that plainly.
    Do not invent titles, names, dates, or facts.
    Never ask a follow-up question. If more detail is needed, say what is missing
    as a short statement.
    """.strip()


def _image_question_input(
    request_text: str,
    contexts: list[dict[str, Any]],
) -> str:
    context_text = "\n\n".join(
        _format_image_context_answer(context) for context in contexts
    )
    return _join_prompt_sections(
        f"User question:\n{request_text.strip()}",
        f"Previously extracted image context:\n{context_text}",
    )


def _image_data_urls_from_content_items(
    content_items: list[dict] | None,
) -> list[str]:
    if not isinstance(content_items, list):
        return []

    image_urls: list[str] = []
    for item in content_items:
        if not isinstance(item, dict) or item.get("type") != "image":
            continue

        raw_path = item.get("path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue

        path = Path(raw_path).expanduser()
        if not path.exists() or not path.is_file():
            continue

        mime_type = item.get("mime_type")
        if not isinstance(mime_type, str) or not mime_type.strip():
            guessed, _ = mimetypes.guess_type(str(path))
            mime_type = guessed or "image/jpeg"

        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        image_urls.append(f"data:{mime_type};base64,{encoded}")

    return image_urls


def _enrich_calendar_result_with_image_context(
    result: dict[str, Any],
    content_items: list[dict] | None,
) -> dict[str, Any]:
    contexts = _extracted_image_contexts(content_items)
    if not contexts or result.get("ok") is False:
        return result

    enriched = dict(result)
    existing_data = enriched.get("data")
    if not isinstance(existing_data, dict):
        existing_data = {}

    enriched["data"] = {
        **existing_data,
        "media_context": contexts,
    }

    answer = enriched.get("answer")
    if isinstance(answer, str) and answer.strip():
        prefix = _format_calendar_context_prefix(contexts[0])
        if prefix:
            enriched["answer"] = f"{prefix} {answer.strip()}"

    return enriched


def _extracted_image_contexts(content_items: list[dict] | None) -> list[dict[str, Any]]:
    contexts: list[dict[str, Any]] = []
    if not isinstance(content_items, list):
        return contexts

    for item in content_items:
        if not isinstance(item, dict) or item.get("type") != "image":
            continue

        extracted = item.get("extracted")
        if isinstance(extracted, dict):
            contexts.append(extracted)

    return contexts


def _format_image_context_answer(context: dict[str, Any]) -> str:
    lines: list[str] = []
    title = _clean_string(context.get("title"))
    summary = _clean_string(context.get("summary"))

    if title:
        lines.append(title)
    if summary and summary != title:
        lines.append(summary)

    event_bits = _event_bits(context)
    if event_bits:
        lines.append("Event details: " + "; ".join(event_bits))

    details = _clean_string_list(context.get("details"), limit=8)
    if details:
        lines.append("Details:")
        lines.extend(f"- {detail}" for detail in details)

    menu_items = _format_menu_items(context.get("menu_items"), limit=12)
    if menu_items:
        lines.append("Menu/items:")
        lines.extend(f"- {item}" for item in menu_items)

    text = _clean_string(context.get("text"))
    if text:
        lines.append("Visible text:")
        lines.append(text)

    return "\n".join(lines) if lines else "I read the image, but it did not contain much visible text."


def _format_calendar_context_prefix(context: dict[str, Any]) -> str:
    title = _clean_string(context.get("title"))
    summary = _clean_string(context.get("summary"))
    label = title or summary
    if not label:
        return ""

    pieces = [f"I read the image as {label}."]
    menu_items = _format_menu_items(context.get("menu_items"), limit=5)
    details = _clean_string_list(context.get("details"), limit=3)
    if menu_items:
        pieces.append("Visible items include " + "; ".join(menu_items) + ".")
    elif details:
        pieces.append("Visible details include " + "; ".join(details) + ".")
    return " ".join(pieces)


def _event_bits(context: dict[str, Any]) -> list[str]:
    bits: list[str] = []
    for label, key in [
        ("date", "date"),
        ("start", "start_time"),
        ("end", "end_time"),
        ("duration", "duration_minutes"),
        ("location", "location"),
        ("url", "url"),
    ]:
        value = context.get(key)
        if value is None or value == "":
            continue
        bits.append(f"{label}: {value}")
    return bits


def _format_menu_items(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []

    items: list[str] = []
    for raw in value:
        if not isinstance(raw, dict):
            continue

        name = _clean_string(raw.get("name"))
        if not name:
            continue

        parts = [name]
        description = _clean_string(raw.get("description"))
        price = _clean_string(raw.get("price"))
        category = _clean_string(raw.get("category"))
        if description:
            parts.append(description)
        if price:
            parts.append(price)
        if category:
            parts.append(category)
        items.append(" | ".join(parts))
        if len(items) >= limit:
            break
    return items


def _clean_string_list(value: Any, limit: int) -> list[str]:
    if not isinstance(value, list):
        return []
    items: list[str] = []
    for raw in value:
        cleaned = _clean_string(raw)
        if cleaned:
            items.append(cleaned)
        if len(items) >= limit:
            break
    return items


def _clean_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)].rstrip() + "..."

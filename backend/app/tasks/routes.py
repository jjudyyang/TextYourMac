from flask import Blueprint, jsonify, request
from app.tasks.service import UnsupportedQuery, handle_query
import logging

tasks_bp = Blueprint("tasks", __name__)
logger = logging.getLogger(__name__)


@tasks_bp.route("/api/query", methods=["POST"])
def query():
    payload = request.get_json(silent=True) or {}

    text = str(payload.get("text") or "").strip()
    content = payload.get("content")
    sender_id = payload.get("sender_id") or payload.get("phone_number")
    content_items = payload.get("content_items")
    tool_hints = payload.get("tool_hints")

    logger.info(">>> /api/query text: %s", text)

    if not text:
        return jsonify({"ok": False, "error": "text is required"}), 400

    try:
        handle_kwargs = {
            "content": content,
            "sender_id": sender_id,
        }
        if content_items or tool_hints:
            handle_kwargs["content_items"] = content_items
            handle_kwargs["tool_hints"] = tool_hints

        result = handle_query(text, **handle_kwargs)
        status_code = 400 if result.get("ok") is False else 200
        return jsonify(result), status_code
    except UnsupportedQuery as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

@tasks_bp.route("/api/query/supported", methods=["GET"])
def supported_queries():
    return jsonify({
        "ok": True,
        "queries": [
            {
                "intent": "calendar_next_event",
                "text": "When is my next event?",
                "status": "real",
                "provider": "google_calendar",
            },
            {
                "intent": "calendar_count_events",
                "text": "How many meetings do I have tomorrow?",
                "status": "real",
                "provider": "google_calendar",
            },
            {
                "intent": "calendar_count_events",
                "text": "How many meetings do I have this month?",
                "status": "real",
                "provider": "google_calendar",
            },
            {
                "intent": "calendar_list_events",
                "text": "What is on my calendar two weeks from now?",
                "status": "real",
                "provider": "google_calendar",
            },
            {
                "intent": "calendar_create_event",
                "text": "Create a meeting called Demo Prep tomorrow at 3pm",
                "status": "requires_confirmation",
                "provider": "google_calendar",
            },
            {
                "intent": "image_context",
                "text": "Parse this image and tell me what is on the menu.",
                "status": "real",
                "provider": "openai_multimodal",
                "requires": ["content_items"],
            },
            {
                "intent": "image_question",
                "text": "What book is this?",
                "status": "real",
                "provider": "openai_multimodal",
                "requires": ["content_items"],
            },
            {
                "intent": "image_action_clarification",
                "text": "Here is an image.",
                "status": "clarification",
                "provider": "openai_multimodal",
                "requires": ["content_items"],
            },
            {
                "intent": "general_chat",
                "text": "Should I take a hot or cold bath after I run a marathon?",
                "status": "real",
                "provider": "openai_responses",
                "tools": ["web_search", "code_interpreter", "file_search_if_configured"],
                "requires": ["OPENAI_API_KEY"],
            },
            {
                "intent": "general_chat_live_search",
                "text": "What's the weather in Toronto today?",
                "status": "real",
                "provider": "openai_responses",
                "tools": ["web_search"],
                "requires": ["OPENAI_API_KEY"],
            },
            {
                "intent": "conversation_start",
                "text": "new chat",
                "status": "real",
                "provider": "in_memory_session",
            },
            {
                "intent": "conversation_end",
                "text": "thank you",
                "status": "real",
                "provider": "in_memory_session",
            },
            {
                "intent": "create_notion_page",
                "text": "Create a Notion page from this supplied content.",
                "status": "real",
                "requires": ["content"],
            },
            {
                "intent": "create_notion_page",
                "text": "Hey Notion make me a researched watchlist and put it in a Notion page.",
                "status": "real",
                "provider": "openai_responses + notion_api",
                "tools": ["web_search"],
                "requires": ["OPENAI_API_KEY", "NOTION_TOKEN", "NOTION_PARENT_PAGE_ID"],
            },
            {
                "intent": "notion_mcp",
                "text": "Add this to my backend notes in Notion.",
                "status": "real",
                "provider": "notion_mcp",
                "requires": ["OPENAI_API_KEY", "notion-mcp-token.json"],
            },
            {
                "intent": "notion_mcp",
                "text": "Add Dune to my movie watchlist.",
                "status": "real",
                "provider": "notion_mcp",
                "requires": ["OPENAI_API_KEY", "notion-mcp-token.json"],
            },
        ],
    }), 200

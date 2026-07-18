from flask import Blueprint, jsonify, request
from app.commands.service import UnsupportedQuery, handle_query
import logging

commands_bp = Blueprint("commands", __name__)
logger = logging.getLogger(__name__)


@commands_bp.route("/api/query", methods=["POST"])
def query():
    payload = request.get_json(silent=True) or {}

    text = str(payload.get("text") or "").strip()
    content = payload.get("content")
    sender_id = payload.get("sender_id") or payload.get("phone_number")
    content_items = payload.get("content_items")
    tool_hints = payload.get("tool_hints")

    print(f"query text: {text}")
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
    
@commands_bp.route("/api/query/supported", methods=["GET"])
def supported_queries():
    return jsonify({
        "ok": True,
        "queries": [
            {
                "intent": "tmux_process_count",
                "text": "How many tmux processes are running?",
                "status": "real",
            },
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
                "intent": "create_notion_page",
                "text": "Create a Notion page from this supplied content.",
                "status": "real",
                "requires": ["content"],
            },
            {
                "intent": "notion_mcp",
                "text": "Add this to my backend notes in Notion.",
                "status": "real",
                "provider": "notion_mcp",
                "requires": ["OPENAI_API_KEY", "notion-mcp-token.json"],
            },
        ],
    }), 200

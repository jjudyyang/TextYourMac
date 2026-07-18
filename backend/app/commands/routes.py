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

    print(f"query text: {text}")
    logger.info(">>> /api/query text: %s", text)

    if not text:
        return jsonify({"ok": False, "error": "text is required"}), 400

    try:
        result = handle_query(text, content=content)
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
                "intent": "create_notion_page",
                "text": "Create a Notion page from this supplied content.",
                "status": "real",
                "requires": ["content"],
            },
        ],
    }), 200

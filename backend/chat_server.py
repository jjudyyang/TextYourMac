#!/usr/bin/env python3
"""Minimal HTTP server for testing the agent without iMessage bridge.

Starts ONLY the LLM router + executor on a single port. No iMessage polling,
no Agent-S, no call service. Just the brain.

Usage:
    python chat_server.py              # starts on :5555
    python chat_server.py --port 8080  # custom port

Then test with:
    curl -X POST http://localhost:5555/chat \
      -H "Content-Type: application/json" \
      -d '{"text": "what do I have tomorrow", "sender_id": "test"}'
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

_DEFAULTS = {
    "SERVER_HOST": "127.0.0.1",
    "SERVER_PORT": "5000",
    "AGENT_HOST": "127.0.0.1",
    "AGENT_PORT": "5001",
    "UI_HOST": "127.0.0.1",
    "UI_PORT": "5173",
    "IMESSAGE_BRIDGE_HOST": "127.0.0.1",
    "IMESSAGE_BRIDGE_PORT": "5002",
}
for key, default in _DEFAULTS.items():
    os.environ.setdefault(key, default)

from dotenv import load_dotenv
load_dotenv(dotenv_path=Path(__file__).resolve().parents[1] / ".env")

from flask import Flask, jsonify, request

from app.intake.context_builder import prepare_command_context
from app.memory.config import try_meta_command
from app.memory.store import conversation_store
from app.router.executor import execute as execute_tool
from app.router.llm_router import route_message

app = Flask(__name__)


@app.route("/chat", methods=["POST"])
def chat():
    """Process a message through the full agent pipeline."""
    payload = request.get_json(silent=True) or {}
    text = str(payload.get("text") or "").strip()
    sender_id = str(payload.get("sender_id") or "http-tester").strip()
    attachments = payload.get("attachments")

    if not text:
        return jsonify({"ok": False, "error": "text is required"}), 400

    meta = try_meta_command(sender_id, text)
    if meta.handled:
        if meta.command == "forget":
            conversation_store.clear(sender_id)
        return jsonify({"ok": True, "reply": meta.response, "tool": "meta"})

    prepared = prepare_command_context(
        user_text=text,
        content=None,
        attachments=attachments,
    )

    router_result = route_message(
        prepared.query_text,
        sender_id=sender_id,
        content_items=prepared.content_items,
        tool_hints=prepared.tool_hints,
    )

    if router_result.tool == "conversation":
        return jsonify({
            "ok": True,
            "reply": router_result.reply,
            "tool": "conversation",
            "confidence": router_result.confidence,
        })

    result = execute_tool(router_result)
    return jsonify({
        "ok": result.get("ok", False),
        "reply": result.get("answer") or router_result.reply,
        "tool": router_result.tool,
        "confidence": router_result.confidence,
        "data": result.get("data"),
    })


@app.route("/history", methods=["GET"])
def history():
    """View conversation history for a sender."""
    sender_id = request.args.get("sender_id", "http-tester")
    conv = conversation_store.get_or_none(sender_id)
    if not conv:
        return jsonify({"messages": []})
    return jsonify({
        "messages": [m.to_dict() for m in conv.messages],
        "count": len(conv),
    })


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "mode": "chat-only"})


def main():
    parser = argparse.ArgumentParser(description="TextYourMac chat-only test server")
    parser.add_argument("--port", type=int, default=5555)
    parser.add_argument("--host", default="127.0.0.1")
    args = parser.parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        print("\033[31mError: OPENAI_API_KEY not set. Add it to .env or export it.\033[0m")
        sys.exit(1)

    print(f"\n🧠 TextYourMac Chat Server running on http://{args.host}:{args.port}")
    print(f"   POST /chat  — send a message")
    print(f"   GET  /history?sender_id=test — view conversation\n")
    app.run(host=args.host, port=args.port, debug=True)


if __name__ == "__main__":
    main()

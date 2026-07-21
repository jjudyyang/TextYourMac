#!/usr/bin/env python3
"""Interactive CLI to test the TextYourMac agent without iMessage.

Usage:
    python chat.py                    # interactive REPL
    python chat.py "what's on my calendar tomorrow"   # single message
    python chat.py --attach photo.jpg "add this to my calendar"  # with image

This simulates the full pipeline: context builder → LLM router → tool executor,
with conversation memory persisted across messages in the same session.
No iMessage bridge, no Flask server, no external services needed (except OpenAI).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Make backend/ importable
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Set minimal env vars so config.py doesn't crash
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

from app.intake.context_builder import prepare_command_context
from app.memory.config import try_meta_command, get_preferences
from app.memory.store import conversation_store
from app.router.executor import execute as execute_tool
from app.router.llm_router import route_message


SENDER_ID = "cli-tester"


def process_message(text: str, attachments: list[str] | None = None) -> str:
    """Run a single message through the full pipeline. Returns the reply text."""

    meta = try_meta_command(SENDER_ID, text)
    if meta.handled:
        if meta.command == "forget":
            conversation_store.clear(SENDER_ID)
        return meta.response or ""

    raw_attachments = None
    if attachments:
        raw_attachments = [{"path": p, "mime_type": None} for p in attachments]

    prepared = prepare_command_context(
        user_text=text,
        content=None,
        attachments=raw_attachments,
    )

    router_result = route_message(
        prepared.query_text,
        sender_id=SENDER_ID,
        content_items=prepared.content_items,
        tool_hints=prepared.tool_hints,
    )

    if router_result.tool == "conversation":
        return router_result.reply

    result = execute_tool(router_result)
    return result.get("answer") or router_result.reply


def interactive_loop() -> None:
    """REPL mode — type messages, see replies."""
    prefs = get_preferences(SENDER_ID)
    print("\033[1m╭─ TextYourMac CLI Chat ─────────────────────────────────╮\033[0m")
    print("\033[1m│\033[0m  Type messages like you would in iMessage.             \033[1m│\033[0m")
    print("\033[1m│\033[0m  Commands: /quit, /clear, /status, /attach <path> msg  \033[1m│\033[0m")
    print("\033[1m╰────────────────────────────────────────────────────────╯\033[0m")
    print()

    while True:
        try:
            raw = input("\033[36myou › \033[0m").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n👋")
            break

        if not raw:
            continue

        if raw == "/quit":
            print("👋")
            break

        if raw == "/clear":
            conversation_store.clear(SENDER_ID)
            print("\033[2m  (memory cleared)\033[0m")
            continue

        if raw == "/status":
            conv = conversation_store.get(SENDER_ID)
            prefs = get_preferences(SENDER_ID)
            print(f"\033[2m  messages in memory: {len(conv)}")
            print(f"  window size: {prefs.window_size}")
            print(f"  name: {prefs.name or '(not set)'}")
            print(f"  style: {prefs.response_style}")
            print(f"  confirm before actions: {prefs.confirm_before_actions}\033[0m")
            continue

        attachments = None
        if raw.startswith("/attach "):
            parts = raw[len("/attach "):].strip().split(" ", 1)
            if len(parts) == 2:
                attachments = [parts[0]]
                raw = parts[1]
            else:
                print("\033[2m  usage: /attach <filepath> <message>\033[0m")
                continue

        try:
            reply = process_message(raw, attachments=attachments)
        except Exception as exc:
            print(f"\033[31m  error: {exc}\033[0m")
            continue

        print(f"\033[33mmac › \033[0m{reply}")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="Test TextYourMac agent from CLI")
    parser.add_argument("message", nargs="?", help="Single message to send")
    parser.add_argument("--attach", "-a", action="append", help="Attach a file path")
    args = parser.parse_args()

    if not os.getenv("OPENAI_API_KEY"):
        print("\033[31mError: OPENAI_API_KEY not set. Add it to .env or export it.\033[0m")
        sys.exit(1)

    if args.message:
        reply = process_message(args.message, attachments=args.attach)
        print(reply)
    else:
        interactive_loop()


if __name__ == "__main__":
    main()

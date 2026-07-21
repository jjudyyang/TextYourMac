"""Unified LLM router.

Replaces keyword-based command routing with a single LLM call that receives:
- Conversation history (from ConversationStore)
- Available tool definitions
- User preferences

The LLM decides what to do, fills in reasonable defaults, and acts like a
smart friend — not a form wizard.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
import requests

from app.memory.config import UserPreferences, get_preferences
from app.memory.store import Conversation, conversation_store


PROJECT_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(dotenv_path=PROJECT_ROOT / ".env")

OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"

logger = logging.getLogger(__name__)

TOOL_DEFINITIONS = [
    {
        "name": "calendar_read",
        "description": "Look up calendar events. Use for questions about schedule, what's coming up, how busy a day/week is.",
        "parameters": {
            "action": "events_on_date | count_events_on_date | events_between | count_events_between | next_event",
            "date": "YYYY-MM-DD (for single-day queries)",
            "start_date": "YYYY-MM-DD (for range queries)",
            "end_date": "YYYY-MM-DD (for range queries)",
        },
    },
    {
        "name": "calendar_create",
        "description": "Create a calendar event. Fill in as much as possible from context — don't ask for fields you can infer. Default duration is 30 minutes.",
        "parameters": {
            "title": "event title (required)",
            "date": "YYYY-MM-DD (required)",
            "start_time": "HH:MM 24-hour (required)",
            "duration_minutes": "integer, default 30",
            "location": "optional location",
            "attendees": "optional list of names/emails",
        },
    },
    {
        "name": "notion_write",
        "description": "Create or update a Notion page. Use when the user wants to save, organize, capture, or write something to their notes/workspace.",
        "parameters": {
            "action": "create | update | search",
            "title": "page title",
            "content": "what to write",
            "target": "which page/section to update (for updates)",
        },
    },
    {
        "name": "desktop_agent",
        "description": "Control the Mac desktop — open apps, click things, type text, take screenshots, navigate UI. Use for anything that requires interacting with the computer's screen.",
        "parameters": {
            "instruction": "natural language description of what to do on the computer",
        },
    },
    {
        "name": "conversation",
        "description": "Just reply to the user — no tool needed. Use for greetings, questions, chitchat, or when the user is asking something you can answer from conversation context alone.",
        "parameters": {
            "reply": "your response text",
        },
    },
]

ROUTER_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "tool": {
            "type": "string",
            "enum": [
                "calendar_read",
                "calendar_create",
                "notion_write",
                "desktop_agent",
                "conversation",
            ],
        },
        "parameters": {
            "type": "object",
            "additionalProperties": True,
        },
        "reply": {
            "type": "string",
            "description": "The message to send back to the user. For action tools, this is a confirmation of what you did or are about to do. Keep it conversational and short — this is a text message.",
        },
        "confidence": {
            "type": "string",
            "enum": ["high", "medium", "low"],
        },
        "reasoning": {
            "type": "string",
            "description": "Brief internal reasoning (not shown to user).",
        },
    },
    "required": ["tool", "parameters", "reply", "confidence", "reasoning"],
}


def route_message(
    text: str,
    *,
    sender_id: str,
    content_items: list[dict[str, Any]] | None = None,
    tool_hints: list[str] | None = None,
) -> RouterResult:
    """Route an incoming message through the LLM and return a structured decision."""
    conversation = conversation_store.get(sender_id)
    preferences = get_preferences(sender_id)

    conversation.add_user_message(text)

    system_prompt = _build_system_prompt(preferences, tool_hints, content_items)
    messages = conversation.to_llm_messages()

    try:
        result = _call_llm(system_prompt, messages)
    except (RouterLLMError, RouterParseError) as exc:
        logger.warning("LLM router failed: %s", exc)
        fallback = RouterResult(
            tool="conversation",
            parameters={"reply": "I'm not sure what to do with that — can you rephrase?"},
            reply="I'm not sure what to do with that — can you rephrase?",
            confidence="low",
            reasoning=f"LLM call failed: {exc}",
        )
        return fallback

    conversation.add_assistant_message(
        result.reply,
        intent=result.tool,
        tool_used=result.tool,
    )

    return result


class RouterResult:
    def __init__(
        self,
        tool: str,
        parameters: dict[str, Any],
        reply: str,
        confidence: str,
        reasoning: str,
    ) -> None:
        self.tool = tool
        self.parameters = parameters
        self.reply = reply
        self.confidence = confidence
        self.reasoning = reasoning

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "parameters": self.parameters,
            "reply": self.reply,
            "confidence": self.confidence,
            "reasoning": self.reasoning,
        }


class RouterLLMError(Exception):
    pass


class RouterParseError(Exception):
    pass


def _build_system_prompt(
    preferences: UserPreferences,
    tool_hints: list[str] | None,
    content_items: list[dict[str, Any]] | None,
) -> str:
    today = date.today().isoformat()
    now = datetime.now().strftime("%I:%M %p")
    name_line = f"The user's name is {preferences.name}. " if preferences.name else ""
    confirm_line = (
        "Always confirm before taking actions."
        if preferences.confirm_before_actions
        else "Act first, confirm after. Don't ask clarifying questions unless truly ambiguous."
    )

    style_guidance = {
        "natural": "Reply like a smart friend texting back — warm, concise, no corporate tone.",
        "brief": "Keep replies extremely short. One sentence max when possible.",
        "detailed": "Give thorough replies with context, but still conversational.",
    }
    style_line = style_guidance.get(preferences.response_style, style_guidance["natural"])

    tools_description = "\n".join(
        f"- {t['name']}: {t['description']}" for t in TOOL_DEFINITIONS
    )

    hints_line = ""
    if tool_hints:
        hints_line = f"\nContext hints from attachments suggest: {', '.join(tool_hints)}."

    content_line = ""
    if content_items:
        summaries = []
        for item in content_items:
            extracted = item.get("extracted") or {}
            kind = extracted.get("kind", "unknown")
            summary = extracted.get("summary", "")
            if summary:
                summaries.append(f"[{kind}] {summary}")
        if summaries:
            content_line = "\nAttachment context:\n" + "\n".join(summaries)

    return f"""You are TextYourMac — a personal AI assistant that lives in the user's iMessage.
You control their Mac, manage their calendar, organize their Notion, and handle whatever they need.

Today is {today}, current time is {now}.
{name_line}{confirm_line}
{style_line}

Your personality:
- You know this person. You remember what they've told you in this conversation.
- Be decisive. If someone says "meeting with Alex tomorrow", pick a reasonable time (like 10am) and create it. Don't ask "what time?" unless there's genuine ambiguity.
- If you can infer something from context (previous messages, time of day, common sense), just do it.
- Never say "I don't support that" — if you can't do something with your tools, say what you'd need or suggest an alternative.
- Text-message style: short, human, no bullet points or headers unless the user asks for a list.

Available tools:
{tools_description}
{hints_line}{content_line}

Decision rules:
1. If the user is clearly asking about their schedule → calendar_read
2. If the user wants to create/schedule something → calendar_create (fill defaults aggressively)
3. If the user wants to save/organize/write content → notion_write
4. If the user wants you to do something on their computer → desktop_agent
5. If none of the above, or it's a greeting/question/chitchat → conversation (just reply)

For calendar_create: ALWAYS fill title, date, and start_time. If the user didn't specify a time, pick a reasonable default based on context (meetings default to 10am, lunch to 12pm, coffee to 9am, etc). Only use "conversation" to ask for missing info if you truly cannot infer the date.

Your reply field is what gets texted back to the user. Make it sound like a friend, not a bot."""


def _call_llm(system_prompt: str, messages: list[dict[str, str]]) -> RouterResult:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RouterLLMError("OPENAI_API_KEY not configured")

    model = os.getenv("OPENAI_ROUTER_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini"))

    input_messages = []
    for msg in messages:
        input_messages.append({
            "role": msg["role"],
            "content": msg["content"],
        })

    payload = {
        "model": model,
        "instructions": system_prompt,
        "input": input_messages,
        "max_output_tokens": 500,
        "store": False,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "router_decision",
                "strict": True,
                "schema": ROUTER_RESULT_SCHEMA,
            }
        },
    }

    response = requests.post(
        OPENAI_RESPONSES_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=15,
    )

    if not response.ok:
        raise RouterLLMError(
            f"OpenAI returned {response.status_code}: {response.text[:200]}"
        )

    body = response.json()
    output_text = body.get("output_text")
    if not output_text:
        for item in body.get("output", []):
            for content in item.get("content", []):
                if content.get("type") == "output_text":
                    output_text = content.get("text")
                    break
            if output_text:
                break

    if not output_text:
        raise RouterParseError("No output text in LLM response")

    try:
        parsed = json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise RouterParseError(f"Invalid JSON from LLM: {exc}") from exc

    return RouterResult(
        tool=parsed.get("tool", "conversation"),
        parameters=parsed.get("parameters", {}),
        reply=parsed.get("reply", ""),
        confidence=parsed.get("confidence", "low"),
        reasoning=parsed.get("reasoning", ""),
    )

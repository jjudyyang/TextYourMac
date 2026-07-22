import os
import re
from datetime import datetime
from typing import Any

import requests

from app.env import load_backend_env


load_backend_env()

NOTION_API_URL = "https://api.notion.com/v1/pages"
NOTION_VERSION = os.getenv("NOTION_VERSION", "2026-03-11")
MAX_RICH_TEXT_LENGTH = 1900
MAX_CHILD_BLOCKS = 100
LINK_RE = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$")
TODO_RE = re.compile(r"^\s*[-*]\s+\[([ xX])\]\s+(.+)$")
BULLET_RE = re.compile(r"^\s*[-*]\s+(.+)$")
NUMBERED_RE = re.compile(r"^\s*\d+[.)]\s+(.+)$")
TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$")
BARE_URL_RE = re.compile(r"^https?://\S+$")
FENCE_RE = re.compile(r"^\s*```\s*([A-Za-z0-9_+#.-]*)\s*$")
SUPPORTED_CODE_LANGUAGES = {
    "abap",
    "arduino",
    "bash",
    "basic",
    "c",
    "clojure",
    "coffeescript",
    "c++",
    "c#",
    "css",
    "dart",
    "diff",
    "docker",
    "elixir",
    "elm",
    "erlang",
    "flow",
    "fortran",
    "f#",
    "gherkin",
    "glsl",
    "go",
    "graphql",
    "groovy",
    "haskell",
    "html",
    "java",
    "javascript",
    "json",
    "julia",
    "kotlin",
    "latex",
    "less",
    "lisp",
    "livescript",
    "lua",
    "makefile",
    "markdown",
    "markup",
    "matlab",
    "mermaid",
    "nix",
    "objective-c",
    "ocaml",
    "pascal",
    "perl",
    "php",
    "plain text",
    "powershell",
    "prolog",
    "protobuf",
    "python",
    "r",
    "reason",
    "ruby",
    "rust",
    "sass",
    "scala",
    "scheme",
    "scss",
    "shell",
    "sql",
    "swift",
    "typescript",
    "vb.net",
    "verilog",
    "vhdl",
    "visual basic",
    "webassembly",
    "xml",
    "yaml",
    "java/c/c++/c#",
}


class NotionError(Exception):
    pass


class NotionConfigError(NotionError):
    pass


class NotionApiError(NotionError):
    pass


def _required_env(name: str) -> str:
    value = os.getenv(name)
    if not value or not value.strip():
        raise NotionConfigError(f"{name} is required")
    return value.strip()


def _title_from_content(content: str) -> str:
    first_line = next((line.strip() for line in content.splitlines() if line.strip()), "")
    if not first_line:
        return "TextYourMac Note"
    return _clean_markdown_marker(first_line)[:80]


def _content_blocks(content: str) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    paragraph_lines: list[str] = []
    table_lines: list[str] = []
    code_lines: list[str] = []
    code_language = "plain text"
    in_code_block = False

    def add_blocks(new_blocks: list[dict[str, Any]]) -> None:
        blocks.extend(new_blocks)

    def flush_paragraph() -> None:
        nonlocal paragraph_lines
        if not paragraph_lines:
            return
        text = " ".join(line.strip() for line in paragraph_lines).strip()
        paragraph_lines = []
        if text:
            add_blocks(_text_blocks("paragraph", text))

    def flush_table() -> None:
        nonlocal table_lines
        if not table_lines:
            return
        parsed = _table_block(table_lines)
        table_lines = []
        if parsed:
            add_blocks([parsed])

    def flush_code() -> None:
        nonlocal code_lines, code_language
        text = "\n".join(code_lines).strip("\n")
        code_lines = []
        add_blocks(_code_blocks(text or " ", code_language))
        code_language = "plain text"

    for raw_line in str(content or "").splitlines():
        line = raw_line.rstrip()
        fence_match = FENCE_RE.match(line)
        if fence_match:
            if in_code_block:
                flush_code()
                in_code_block = False
            else:
                flush_paragraph()
                flush_table()
                code_language = _notion_code_language(fence_match.group(1))
                in_code_block = True
            continue

        if in_code_block:
            code_lines.append(raw_line.rstrip("\n"))
            continue

        if _looks_like_table_row(line):
            flush_paragraph()
            table_lines.append(line)
            continue

        flush_table()
        if not line.strip():
            flush_paragraph()
            continue

        line_blocks = _line_blocks(line)
        if line_blocks:
            flush_paragraph()
            add_blocks(line_blocks)
        else:
            paragraph_lines.append(line)

    if in_code_block:
        flush_code()
    flush_table()
    flush_paragraph()

    if not blocks:
        blocks = _text_blocks("paragraph", "")
    return blocks[:MAX_CHILD_BLOCKS]


def _line_blocks(line: str) -> list[dict[str, Any]]:
    stripped = line.strip()

    if stripped in {"---", "***", "___"}:
        return [_divider_block()]

    if BARE_URL_RE.match(stripped):
        return [_bookmark_block(stripped)]

    heading = HEADING_RE.match(stripped)
    if heading:
        block_type = f"heading_{len(heading.group(1))}"
        return _text_blocks(block_type, heading.group(2).strip())

    todo = TODO_RE.match(line)
    if todo:
        checked = todo.group(1).lower() == "x"
        return _text_blocks("to_do", todo.group(2).strip(), checked=checked)

    bullet = BULLET_RE.match(line)
    if bullet:
        return _text_blocks("bulleted_list_item", bullet.group(1).strip())

    numbered = NUMBERED_RE.match(line)
    if numbered:
        return _text_blocks("numbered_list_item", numbered.group(1).strip())

    if stripped.startswith(">"):
        quote = stripped.lstrip(">").strip()
        return _text_blocks("quote", quote)

    return []


def _text_blocks(
    block_type: str,
    text: str,
    *,
    checked: bool | None = None,
) -> list[dict[str, Any]]:
    rich_text_groups = _rich_text_groups(text)
    blocks: list[dict[str, Any]] = []
    for index, rich_text in enumerate(rich_text_groups):
        current_type = block_type if index == 0 else "paragraph"
        blocks.append(_text_block(current_type, rich_text, checked=checked))
    return blocks


def _text_block(
    block_type: str,
    rich_text: list[dict[str, Any]],
    *,
    checked: bool | None = None,
) -> dict[str, Any]:
    block: dict[str, Any] = {
        "object": "block",
        "type": block_type,
        block_type: {
            "rich_text": rich_text,
            "color": "default",
        },
    }
    if block_type == "to_do":
        block[block_type]["checked"] = bool(checked)
    return block


def _divider_block() -> dict[str, Any]:
    return {
        "object": "block",
        "type": "divider",
        "divider": {},
    }


def _bookmark_block(url: str) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "bookmark",
        "bookmark": {
            "caption": [],
            "url": url,
        },
    }


def _code_blocks(text: str, language: str) -> list[dict[str, Any]]:
    return [
        {
            "object": "block",
            "type": "code",
            "code": {
                "caption": [],
                "rich_text": rich_text,
                "language": language,
            },
        }
        for rich_text in _rich_text_groups(text)
    ]


def _rich_text_groups(text: str) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_length = 0

    for item in _rich_text_items(text):
        content = item["text"]["content"]
        if current and current_length + len(content) > MAX_RICH_TEXT_LENGTH:
            groups.append(current)
            current = []
            current_length = 0
        current.append(item)
        current_length += len(content)

    groups.append(current or [_rich_text_item("")])
    return groups


def _rich_text_items(text: str) -> list[dict[str, Any]]:
    value = str(text or "")
    items: list[dict[str, Any]] = []
    cursor = 0
    for match in LINK_RE.finditer(value):
        if match.start() > cursor:
            items.extend(_chunked_rich_text_items(value[cursor : match.start()]))
        label = match.group(1).strip() or match.group(2)
        items.extend(_chunked_rich_text_items(label, link=match.group(2)))
        cursor = match.end()

    if cursor < len(value):
        items.extend(_chunked_rich_text_items(value[cursor:]))
    return items or [_rich_text_item("")]


def _chunked_rich_text_items(
    text: str,
    *,
    link: str | None = None,
) -> list[dict[str, Any]]:
    if text == "":
        return []
    return [
        _rich_text_item(text[index : index + MAX_RICH_TEXT_LENGTH], link=link)
        for index in range(0, len(text), MAX_RICH_TEXT_LENGTH)
    ]


def _rich_text_item(text: str, *, link: str | None = None) -> dict[str, Any]:
    return {
        "type": "text",
        "text": {
            "content": text,
            "link": {"url": link} if link else None,
        },
    }


def _looks_like_table_row(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2


def _table_block(lines: list[str]) -> dict[str, Any] | None:
    rows = [_split_table_row(line) for line in lines]
    rows = [row for row in rows if row]
    if len(rows) < 2:
        return None

    has_header = False
    if len(rows) >= 2 and TABLE_SEPARATOR_RE.match(lines[1]):
        has_header = True
        rows = [rows[0], *rows[2:]]

    if not rows:
        return None

    width = max(len(row) for row in rows)
    if width == 0:
        return None

    normalized_rows = [row + [""] * (width - len(row)) for row in rows]
    return {
        "object": "block",
        "type": "table",
        "table": {
            "table_width": width,
            "has_column_header": has_header,
            "has_row_header": False,
            "children": [_table_row_block(row) for row in normalized_rows],
        },
    }


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip().strip("|")
    return [cell.strip() for cell in stripped.split("|")]


def _table_row_block(row: list[str]) -> dict[str, Any]:
    return {
        "object": "block",
        "type": "table_row",
        "table_row": {
            "cells": [_rich_text_groups(cell)[0] for cell in row],
        },
    }


def _notion_code_language(value: str | None) -> str:
    normalized = (value or "").strip().lower()
    aliases = {
        "": "plain text",
        "js": "javascript",
        "md": "markdown",
        "py": "python",
        "sh": "shell",
        "ts": "typescript",
        "yml": "yaml",
    }
    normalized = aliases.get(normalized, normalized)
    return normalized if normalized in SUPPORTED_CODE_LANGUAGES else "plain text"


def _clean_markdown_marker(value: str) -> str:
    cleaned = re.sub(r"^#{1,3}\s+", "", value.strip())
    cleaned = re.sub(r"^\s*[-*]\s+\[[ xX]\]\s+", "", cleaned)
    cleaned = re.sub(r"^\s*[-*]\s+", "", cleaned)
    cleaned = re.sub(r"^\s*\d+[.)]\s+", "", cleaned)
    return cleaned.strip("*_ ")


def create_page_from_content(content: str, *, title: str | None = None):
    notion_token = _required_env("NOTION_TOKEN")
    parent_page_id = _required_env("NOTION_PARENT_PAGE_ID")
    title = _clean_title(title) or _title_from_content(content)

    payload = {
        "parent": {
            "type": "page_id",
            "page_id": parent_page_id,
        },
        "properties": {
            "title": {
                "title": [
                    {
                        "type": "text",
                        "text": {"content": title},
                    }
                ]
            }
        },
        "children": _content_blocks(content),
    }

    response = requests.post(
        NOTION_API_URL,
        headers={
            "Authorization": f"Bearer {notion_token}",
            "Content-Type": "application/json",
            "Notion-Version": NOTION_VERSION,
        },
        json=payload,
        timeout=30,
    )
    if not response.ok:
        raise NotionApiError(
            f"Notion API returned {response.status_code}: {response.text}"
        )

    body = response.json()
    return {
        "title": title,
        "created_at": body.get(
            "created_time", datetime.now().isoformat(timespec="seconds")
        ),
        "content_preview": content[:120],
        "url": body.get("url"),
        "fake": False,
        "page_id": body.get("id"),
    }


def _clean_title(value: str | None) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()[:80]

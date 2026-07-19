import os
from datetime import datetime
from typing import Any

import requests

from app.env import load_backend_env


load_backend_env()

NOTION_API_URL = "https://api.notion.com/v1/pages"
NOTION_VERSION = os.getenv("NOTION_VERSION", "2026-03-11")
MAX_RICH_TEXT_LENGTH = 1900
MAX_CHILD_BLOCKS = 100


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
    return first_line[:80]


def _content_blocks(content: str) -> list[dict[str, Any]]:
    chunks = [
        content[index : index + MAX_RICH_TEXT_LENGTH]
        for index in range(0, len(content), MAX_RICH_TEXT_LENGTH)
    ]
    if not chunks:
        chunks = [content]

    return [
        {
            "object": "block",
            "type": "paragraph",
            "paragraph": {
                "rich_text": [
                    {
                        "type": "text",
                        "text": {"content": chunk},
                    }
                ]
            },
        }
        for chunk in chunks[:MAX_CHILD_BLOCKS]
    ]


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

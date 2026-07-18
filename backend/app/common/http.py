"""Small HTTP helper primitives shared by backend service modules."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

import requests
from flask import jsonify


@dataclass
class RemoteClient:
    """HTTP helper wrapping requests with shared configuration."""

    base_url: str
    timeout: float

    def _full_url(self, path: str) -> str:
        if not path.startswith("/"):
            raise ValueError("path must start with '/'")
        return f"{self.base_url.rstrip('/')}{path}"

    def post_json(self, path: str, payload: Dict[str, Any]) -> requests.Response:
        url = self._full_url(path)
        logging.debug("POST %s", url)
        return requests.post(url, timeout=self.timeout, json=payload)

    def get(self, path: str) -> requests.Response:
        url = self._full_url(path)
        logging.debug("GET %s", url)
        return requests.get(url, timeout=self.timeout)


def safe_post(
    client: RemoteClient, path: str, payload: Dict[str, Any]
) -> Optional[requests.Response]:
    try:
        return client.post_json(path, payload)
    except requests.RequestException as exc:
        logging.error("POST %s failed: %s", path, exc, exc_info=True)
        return None


def safe_get(client: RemoteClient, path: str) -> Optional[requests.Response]:
    try:
        return client.get(path)
    except requests.RequestException as exc:
        logging.error("GET %s failed: %s", path, exc, exc_info=True)
        return None


def forward_response(remote_response: Optional[requests.Response]):
    if remote_response is None:
        return jsonify({"status": "forward_failed"}), 502

    content_type = (remote_response.headers.get("Content-Type") or "").lower()
    if "application/json" in content_type:
        try:
            body = remote_response.json()
        except ValueError:
            logging.warning(
                "Expected JSON but got invalid payload from %s", remote_response.url
            )
            body = {"raw": remote_response.text}
        return jsonify(body), remote_response.status_code

    return (
        remote_response.text,
        remote_response.status_code,
        {"Content-Type": content_type or "text/plain"},
    )


def trace_id_from_payload(payload: Dict[str, Any]) -> str:
    candidate = payload.get("trace_id")
    if isinstance(candidate, str) and candidate.strip():
        return candidate.strip()

    metadata = payload.get("metadata")
    if isinstance(metadata, dict):
        candidate = metadata.get("trace_id")
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()

    rowid = payload.get("rowid")
    if rowid is not None:
        return f"imsg-{rowid}"

    return "no-trace"


def text_preview(value: Any, limit: int = 160) -> str:
    text = "" if value is None else str(value).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return f"{text[: limit - 3]}..."

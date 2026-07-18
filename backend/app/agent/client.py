"""Desktop Operator and UI HTTP clients."""

from app.common.http import RemoteClient, forward_response, safe_get, safe_post
from app.config import AGENT_S_BASE_URL, HTTP_TIMEOUT, UI_SERVER_BASE_URL


agent_s_client = RemoteClient(base_url=AGENT_S_BASE_URL, timeout=HTTP_TIMEOUT)
ui_client = RemoteClient(base_url=UI_SERVER_BASE_URL, timeout=HTTP_TIMEOUT)


def proxy_agent_command(path: str):
    response = safe_get(agent_s_client, path)
    if response is None:
        from flask import jsonify

        return jsonify({"status": "failed", "agent_forwarded": False}), 502

    return forward_response(response)


__all__ = [
    "agent_s_client",
    "ui_client",
    "proxy_agent_command",
    "RemoteClient",
    "safe_get",
    "safe_post",
    "forward_response",
]

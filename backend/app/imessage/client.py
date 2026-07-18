"""iMessage bridge HTTP client."""

from app.common.http import RemoteClient
from app.config import HTTP_TIMEOUT, IMESSAGE_BRIDGE_BASE_URL


imessage_bridge_client = RemoteClient(
    base_url=IMESSAGE_BRIDGE_BASE_URL,
    timeout=HTTP_TIMEOUT,
)


__all__ = ["imessage_bridge_client", "RemoteClient"]

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import threading
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import requests


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = PROJECT_ROOT / ".env"
DEFAULT_TOKEN_PATH = PROJECT_ROOT / "notion-mcp-token.json"
DEFAULT_SERVER_URL = "https://mcp.notion.com/mcp"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8766


def load_dotenv() -> None:
    if not ENV_PATH.exists():
        return

    for raw_line in ENV_PATH.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Connect TextYourMac to Notion MCP with OAuth + PKCE."
    )
    parser.add_argument(
        "--server-url",
        default=os.getenv("NOTION_MCP_SERVER_URL", DEFAULT_SERVER_URL),
        help=f"Notion MCP server URL. Default: {DEFAULT_SERVER_URL}",
    )
    parser.add_argument(
        "--token-path",
        default=os.getenv("NOTION_MCP_TOKEN_PATH", str(DEFAULT_TOKEN_PATH)),
        help=f"Where to save the OAuth token. Default: {DEFAULT_TOKEN_PATH}",
    )
    parser.add_argument(
        "--host",
        default=os.getenv("NOTION_MCP_OAUTH_HOST", DEFAULT_HOST),
        help=f"Local OAuth callback host. Default: {DEFAULT_HOST}",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.getenv("NOTION_MCP_OAUTH_PORT", str(DEFAULT_PORT))),
        help=f"Local OAuth callback port. Default: {DEFAULT_PORT}",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Print the authorization URL without opening a browser.",
    )
    return parser.parse_args()


def _origin(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        raise SystemExit(f"Invalid Notion MCP server URL: {url}")
    return f"{parsed.scheme}://{parsed.netloc}"


def _protected_resource_metadata_urls(server_url: str) -> list[str]:
    parsed = urlparse(server_url)
    origin = _origin(server_url)
    path = parsed.path.rstrip("/")
    urls: list[str] = []
    if path:
        urls.append(f"{origin}/.well-known/oauth-protected-resource{path}")
    urls.append(f"{origin}/.well-known/oauth-protected-resource")
    return urls


def _fetch_json(url: str) -> dict:
    response = requests.get(
        url,
        headers={"Accept": "application/json", "User-Agent": "TextYourMac/1.0"},
        timeout=30,
    )
    if not response.ok:
        raise RuntimeError(f"{response.status_code}: {response.text}")

    body = response.json()
    if not isinstance(body, dict):
        raise RuntimeError("response was not a JSON object")
    return body


def discover_oauth_metadata(server_url: str) -> tuple[dict, dict]:
    protected_resource = None
    metadata_errors: list[str] = []
    for metadata_url in _protected_resource_metadata_urls(server_url):
        try:
            protected_resource = _fetch_json(metadata_url)
            break
        except RuntimeError as exc:
            metadata_errors.append(f"{metadata_url} -> {exc}")

    if protected_resource is None:
        raise SystemExit(
            "Could not discover Notion MCP protected resource metadata:\n"
            + "\n".join(metadata_errors)
        )

    auth_servers = protected_resource.get("authorization_servers")
    if isinstance(auth_servers, list) and auth_servers:
        auth_server = str(auth_servers[0])
    else:
        auth_server = _origin(server_url)

    metadata_url = f"{auth_server.rstrip('/')}/.well-known/oauth-authorization-server"
    try:
        oauth_metadata = _fetch_json(metadata_url)
    except RuntimeError as exc:
        raise SystemExit(f"Could not discover Notion OAuth metadata: {exc}") from exc

    if not oauth_metadata.get("authorization_endpoint"):
        raise SystemExit("Notion OAuth metadata is missing authorization_endpoint")
    if not oauth_metadata.get("token_endpoint"):
        raise SystemExit("Notion OAuth metadata is missing token_endpoint")

    return protected_resource, oauth_metadata


def register_client(oauth_metadata: dict, redirect_uri: str) -> dict:
    client_id = os.getenv("NOTION_MCP_CLIENT_ID")
    if client_id and client_id.strip():
        return {
            "client_id": client_id.strip(),
            "client_secret": os.getenv("NOTION_MCP_CLIENT_SECRET"),
        }

    registration_endpoint = oauth_metadata.get("registration_endpoint")
    if not registration_endpoint:
        raise SystemExit(
            "Notion MCP OAuth metadata does not include a registration endpoint. "
            "Set NOTION_MCP_CLIENT_ID and NOTION_MCP_CLIENT_SECRET manually."
        )

    response = requests.post(
        registration_endpoint,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "TextYourMac/1.0",
        },
        json={
            "client_name": "TextYourMac Local Notion MCP",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        timeout=30,
    )
    if not response.ok:
        raise SystemExit(
            f"Notion MCP client registration failed with {response.status_code}: "
            f"{response.text}"
        )

    credentials = response.json()
    if not credentials.get("client_id"):
        raise SystemExit("Notion MCP client registration did not return client_id")
    return credentials


def base64_urlsafe(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def generate_pkce_pair() -> tuple[str, str]:
    verifier = base64_urlsafe(secrets.token_bytes(32))
    challenge = base64_urlsafe(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


def build_authorization_url(
    oauth_metadata: dict,
    *,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
) -> str:
    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "consent",
    }
    scope = os.getenv("NOTION_MCP_SCOPE")
    if scope and scope.strip():
        params["scope"] = scope.strip()

    return f"{oauth_metadata['authorization_endpoint']}?{urlencode(params)}"


class CallbackHandler(BaseHTTPRequestHandler):
    server_version = "TextYourMacNotionOAuth/1.0"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        self.server.oauth_result = {
            "code": params.get("code", [None])[0],
            "state": params.get("state", [None])[0],
            "error": params.get("error", [None])[0],
            "error_description": params.get("error_description", [None])[0],
        }
        body = (
            "Notion MCP connected. You can close this tab and return to "
            "the terminal."
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def log_message(self, format: str, *args) -> None:
        return


class OAuthHTTPServer(HTTPServer):
    oauth_result: dict


def wait_for_callback(
    auth_url: str,
    *,
    host: str,
    port: int,
    open_browser: bool,
) -> dict:
    server = OAuthHTTPServer((host, port), CallbackHandler)
    server.oauth_result = {}

    print(f"Open this URL to connect Notion MCP:\n{auth_url}\n")
    if open_browser:
        webbrowser.open(auth_url)

    server.serve_forever()
    return server.oauth_result


def exchange_code_for_tokens(
    oauth_metadata: dict,
    *,
    code: str,
    client_id: str,
    client_secret: str | None,
    redirect_uri: str,
    code_verifier: str,
) -> dict:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    if client_secret and client_secret.strip():
        data["client_secret"] = client_secret.strip()

    response = requests.post(
        oauth_metadata["token_endpoint"],
        data=data,
        headers={"Accept": "application/json", "User-Agent": "TextYourMac/1.0"},
        timeout=30,
    )
    if not response.ok:
        raise SystemExit(
            f"Notion MCP token exchange failed with {response.status_code}: "
            f"{response.text}"
        )

    tokens = response.json()
    if not tokens.get("access_token"):
        raise SystemExit("Notion MCP token exchange did not return access_token")
    return tokens


def _safe_expires_in(raw_value: object) -> int:
    try:
        expires_in = int(raw_value)
    except (TypeError, ValueError):
        return 3600
    return max(expires_in, 60)


def save_token_file(
    token_path: Path,
    *,
    tokens: dict,
    credentials: dict,
    oauth_metadata: dict,
    protected_resource: dict,
    server_url: str,
) -> dict:
    expires_in = _safe_expires_in(tokens.get("expires_in"))
    expiry = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    token_data = {
        "token": tokens["access_token"],
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token"),
        "token_type": tokens.get("token_type"),
        "scope": tokens.get("scope"),
        "expiry": expiry,
        "expires_at": expiry,
        "client_id": credentials["client_id"],
        "client_secret": credentials.get("client_secret"),
        "authorization_endpoint": oauth_metadata["authorization_endpoint"],
        "token_endpoint": oauth_metadata["token_endpoint"],
        "registration_endpoint": oauth_metadata.get("registration_endpoint"),
        "server_url": server_url,
        "resource": protected_resource.get("resource"),
        "workspace_id": tokens.get("workspace_id"),
        "user_id": tokens.get("user_id"),
        "email_domain": tokens.get("email_domain"),
    }
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(json.dumps(token_data, indent=2, sort_keys=True))
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    return token_data


def main() -> None:
    load_dotenv()
    args = parse_args()
    token_path = Path(args.token_path).expanduser()
    redirect_uri = f"http://{args.host}:{args.port}/oauth2callback"

    protected_resource, oauth_metadata = discover_oauth_metadata(args.server_url)
    credentials = register_client(oauth_metadata, redirect_uri)
    code_verifier, code_challenge = generate_pkce_pair()
    state = secrets.token_urlsafe(32)

    auth_url = build_authorization_url(
        oauth_metadata,
        client_id=credentials["client_id"],
        redirect_uri=redirect_uri,
        code_challenge=code_challenge,
        state=state,
    )
    result = wait_for_callback(
        auth_url,
        host=args.host,
        port=args.port,
        open_browser=not args.no_browser,
    )

    if result.get("error"):
        description = result.get("error_description") or "Unknown error"
        raise SystemExit(f"Notion MCP OAuth failed: {result['error']} - {description}")
    if result.get("state") != state:
        raise SystemExit("Notion MCP OAuth returned an invalid state")
    if not result.get("code"):
        raise SystemExit("Notion MCP OAuth did not return an authorization code")

    tokens = exchange_code_for_tokens(
        oauth_metadata,
        code=result["code"],
        client_id=credentials["client_id"],
        client_secret=credentials.get("client_secret"),
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
    )
    token_data = save_token_file(
        token_path,
        tokens=tokens,
        credentials=credentials,
        oauth_metadata=oauth_metadata,
        protected_resource=protected_resource,
        server_url=args.server_url,
    )

    print(f"Saved Notion MCP token to {token_path}")
    if token_data.get("workspace_id"):
        print(f"Workspace ID: {token_data['workspace_id']}")
    print("TextYourMac can now handle fuzzy text Notion tasks.")


if __name__ == "__main__":
    main()

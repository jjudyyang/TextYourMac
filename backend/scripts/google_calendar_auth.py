from __future__ import annotations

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
TOKEN_PATH = PROJECT_ROOT / "google-calendar-token.json"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
HOST = "127.0.0.1"
PORT = 8765
REDIRECT_URI = f"http://{HOST}:{PORT}/oauth2callback"


def load_dotenv() -> None:
    if not ENV_PATH.exists():
        return

    for raw_line in ENV_PATH.read_text().splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def read_client_credentials() -> tuple[str, str]:
    client_id = os.getenv("GOOGLE_CALENDAR_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CALENDAR_CLIENT_SECRET")
    if client_id and client_secret:
        return client_id.strip(), client_secret.strip()

    credentials_path = os.getenv("GOOGLE_CALENDAR_CREDENTIALS_PATH")
    if not credentials_path:
        credentials_path = str(PROJECT_ROOT / "google-calendar-credentials.json")

    path = Path(credentials_path).expanduser()
    if not path.exists():
        raise SystemExit(
            "Missing Google OAuth credentials. Set GOOGLE_CALENDAR_CLIENT_ID and "
            "GOOGLE_CALENDAR_CLIENT_SECRET, or save credentials JSON at "
            f"{path}."
        )

    body = json.loads(path.read_text())
    installed = body.get("installed") or body.get("web") or {}
    client_id = installed.get("client_id")
    client_secret = installed.get("client_secret")
    if not client_id or not client_secret:
        raise SystemExit("Credentials JSON is missing client_id/client_secret.")
    return client_id, client_secret


class CallbackHandler(BaseHTTPRequestHandler):
    server_version = "TextYourMacOAuth/1.0"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        self.server.oauth_result = {
            "code": params.get("code", [None])[0],
            "state": params.get("state", [None])[0],
            "error": params.get("error", [None])[0],
        }
        body = (
            "Google Calendar connected. You can close this tab and return to "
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


def wait_for_callback(auth_url: str) -> str:
    server = HTTPServer((HOST, PORT), CallbackHandler)
    server.oauth_result = {}

    print(f"Opening browser for Google Calendar auth:\n{auth_url}\n")
    webbrowser.open(auth_url)
    server.serve_forever()

    result = server.oauth_result
    if result.get("error"):
        raise SystemExit(f"Google OAuth failed: {result['error']}")
    code = result.get("code")
    if not code:
        raise SystemExit("Google OAuth did not return an authorization code.")
    return code


def main() -> None:
    load_dotenv()
    client_id, client_secret = read_client_credentials()
    state = secrets.token_urlsafe(24)

    auth_url = f"{AUTH_URL}?{urlencode({
        'client_id': client_id,
        'redirect_uri': REDIRECT_URI,
        'response_type': 'code',
        'scope': SCOPE,
        'access_type': 'offline',
        'prompt': 'consent',
        'state': state,
    })}"

    code = wait_for_callback(auth_url)

    response = requests.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    if not response.ok:
        raise SystemExit(
            f"Google token exchange failed with {response.status_code}: "
            f"{response.text}"
        )

    token = response.json()
    expires_in = int(token.get("expires_in", 3600))
    token_data = {
        "token": token["access_token"],
        "access_token": token["access_token"],
        "refresh_token": token.get("refresh_token"),
        "token_uri": TOKEN_URL,
        "client_id": client_id,
        "client_secret": client_secret,
        "scopes": [SCOPE],
        "expiry": (
            datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        ).isoformat(),
    }
    TOKEN_PATH.write_text(json.dumps(token_data, indent=2, sort_keys=True))
    print(f"Saved Google Calendar token to {TOKEN_PATH}")


if __name__ == "__main__":
    main()

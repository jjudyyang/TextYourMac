# TextYourMac Backend

Route ownership:

- `app/main.py` creates and runs the Flask application.
- `app/agent/routes.py` owns `/api/chat`, `/api/stop`, `/api/pause`, `/api/resume`, `/api/currentaction`, and `/api/completetask`.
- `app/audio/routes.py` owns `/api/audio/transcribe`, `/api/audio/synthesize`, and `/api/send_audio_to_call`.
- `app/calls/routes.py` owns `/api/call_started`, `/api/call_ended`, and `/api/call_status`.
- `app/imessage/routes.py` owns `/api/send_imessage` and `/api/new_imessage`.

Supporting modules:

- `app/config.py` loads `.env` and shared settings.
- `app/common/http.py` contains HTTP forwarding and trace helpers.
- `app/audio/fish_client.py` wraps fish.audio ASR/TTS.
- `app/audio/playback.py` handles local voice playback.
- `app/calls/service.py` stores FaceTime call state and the Socket.IO client.
- `app/calls/socket_handlers.py` handles audio events from the call service.
- `app/imessage/server.py` is the standalone iMessage polling/sending bridge server.

## Run

From `backend/`:

```bash
uv run -m app.main
uv run -m app.imessage.server
uv run -m app.calls.server
```

The legacy launchers still work:

```bash
uv run main.py
uv run imessage_bridge.py
uv run call.py
```

## Notion MCP

TextYourMac supports two Notion paths:

- Explicit page creation through the direct Notion API, using `NOTION_TOKEN` and
  `NOTION_PARENT_PAGE_ID`.
- Fuzzy Notion tasks through OpenAI's remote MCP tool support, using Notion's
  hosted MCP server at `https://mcp.notion.com/mcp`.

For fuzzy prompts such as "add this to my backend notes in Notion", configure:

```bash
OPENAI_API_KEY=...
```

Then run the one-time local OAuth helper:

```bash
uv run python scripts/notion_mcp_auth.py
```

This opens Notion in your browser, saves `notion-mcp-token.json` at the repo
root, and the backend refreshes that token automatically when it expires.

If you already have a Notion MCP bearer token and want to bypass the saved
OAuth token file, you can still set:

```bash
NOTION_MCP_ACCESS_TOKEN=...
```

Optional settings:

```bash
OPENAI_NOTION_MODEL=gpt-5-mini
NOTION_MCP_SERVER_URL=https://mcp.notion.com/mcp
NOTION_MCP_TOKEN_PATH=/absolute/path/to/notion-mcp-token.json
NOTION_MCP_REQUIRE_APPROVAL=never
NOTION_MCP_ALLOWED_TOOLS=search,fetch,notion-create-pages,notion-update-page,notion-get-async-task
```

The MCP path intentionally exposes only search, fetch, page creation, page
update, and async-task polling. It does not expose delete, move, duplicate,
database, view, comment, or user-management tools.

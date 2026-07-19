# TextYourMac Backend

Route ownership:

- `app/main.py` creates and runs the Flask application.
- `app/agent/routes.py` owns `/api/chat`, `/api/stop`, `/api/pause`, `/api/resume`, `/api/currentaction`, and `/api/completetask`.
- `app/imessage/routes.py` owns `/api/send_imessage` and `/api/new_imessage`.
- `app/tasks/routes.py` owns `/api/query` and `/api/query/supported`.

Supporting modules:

- `app/config.py` loads `.env` and shared settings.
- `app/common/http.py` contains HTTP forwarding and trace helpers.
- `app/imessage/server.py` is the standalone iMessage polling/sending bridge server.
- `app/intake/context_builder.py` prepares text and image attachments for routing.
- `app/tasks/` contains the Notion and Calendar task handlers.

## Run

From `backend/`:

```bash
uv run -m app.main
uv run -m app.imessage.server
```

The backend reads configuration from the repo-root `.env`. Use
`backend/.env.example` as the backend-specific checklist.

## Image Context

Incoming image attachments are understood with OpenAI multimodal calls through
`app/intake/context_builder.py`. There is no local OCR runtime in the backend.

Before OCR/image understanding runs, the backend copies incoming image
attachments into persistent app storage. By default this is:

```bash
data/attachments/
```

Override it with:

```bash
ATTACHMENT_STORAGE_DIR=/absolute/path/to/attachments
```

Set `ATTACHMENT_STORAGE_ENABLED=false` only if you want to use the original
iMessage attachment paths directly.

## Conversation Memory

General chat keeps short-term, per-sender conversation history in memory so
follow-up messages like "yes convert" can use the previous turn. Say "new chat"
to start fresh, or "bye", "thanks", or "thank you" to end the active chat.

This memory is process-local. Restarting the backend clears it.

For iMessage tester sessions, the backend also keeps a paste-ready transcript
of processed messages and replies:

```bash
curl -s "http://127.0.0.1:8003/api/imessage/transcript?limit=50" | python3 -m json.tool
curl -s "http://127.0.0.1:8003/api/imessage/transcript?sender_id=+15551234567" | python3 -m json.tool
```

The response includes `text` for pasting into Codex and appends local JSONL to
`data/imessage-transcript.jsonl` by default. Set `IMESSAGE_TRANSCRIPT_PATH` to
change that file.

## User Context

General chat can use non-secret profile context from `.env` before asking
clarifying questions. For example, if `USER_HOME_CITY=Toronto`, weather or
"near me" style questions can default to Toronto instead of asking where you
are.

Optional settings:

```bash
USER_DISPLAY_NAME=Judy
USER_HOME_CITY=Toronto
USER_HOME_REGION=Ontario
USER_HOME_COUNTRY=Canada
USER_TIMEZONE=America/Toronto
USER_HOME_ADDRESS="optional exact address"
USER_DEFAULT_LOCATION="Toronto, Ontario"
USER_CURRENT_LOCATION="optional current/default origin"
USER_TRANSIT_ORIGIN="optional default transit origin"
USER_PREFERENCES="short casual replies"
USER_FOOD_PREFERENCES="optional food preferences"
USER_NOTION_PREFERENCES="optional Notion organization preferences"
```

Only put values here that you are comfortable sending to OpenAI as prompt
context.

The backend loads the repo root `.env` first, then `backend/.env` with override.
That means values in `backend/.env` win when both files define the same key.

## Notion MCP

TextYourMac supports two Notion paths:

- Explicit page creation through the direct Notion API, using `NOTION_TOKEN` and
  `NOTION_PARENT_PAGE_ID`.
- Fuzzy Notion tasks through OpenAI's remote MCP tool support, using Notion's
  hosted MCP server at `https://mcp.notion.com/mcp`.

Researched page creation tries the direct Notion API first, then falls back to
Notion MCP page creation when the direct Notion token/page id is missing.

For fuzzy prompts such as "add this to my backend notes in Notion", configure:

```bash
OPENAI_API_KEY=...
```

Then run the one-time local OAuth helper:

```bash
uv run python scripts/notion/mcp_auth.py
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

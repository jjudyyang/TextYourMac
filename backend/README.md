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

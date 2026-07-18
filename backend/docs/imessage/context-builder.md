# iMessage Context Builder

The Context Builder runs before intent routing. Its job is not to decide the
final action. Its job is to turn messy incoming material into useful context:
raw text, attachment metadata, OCR, extracted facts, and compact media summaries.

## Flow

```mermaid
flowchart LR
    A["iMessage text + attachments"] --> B["Bridge intake"]
    B --> C["Context Builder"]
    C --> D["Context extraction"]
    D --> E["Tool hints + content_items"]
    E --> F["Command router"]
    F --> G["Tool agent draft"]
    G --> H["User confirmation"]
    H --> I["Tool execution"]
```

## Responsibility Split

- `app.imessage.server`: reads Messages rows and attachment metadata, then
  forwards text plus attachment paths to the backend.
- `app.imessage.service`: receives the payload, records sender context, and
  asks the Context Builder to prepare the command.
- `app.intake.context_builder`: normalizes attachment references, runs image
  understanding when needed, emits `content_items`, and adds `tool_hints`.
- `app.commands.service`: routes based on user text plus `tool_hints`.
- Tool-specific agents, like Calendar, still own drafting, confirmation, and
  execution.

## Event Poster Example

Incoming payload:

```json
{
  "text": "add this event to my calendar",
  "attachments": [
    {
      "path": "/path/poster.jpg",
      "mime_type": "image/jpeg"
    }
  ]
}
```

Prepared context:

```json
{
  "user_text": "add this event to my calendar",
  "tool_hints": ["calendar"],
  "content_items": [
    {
      "type": "image",
      "path": "/path/poster.jpg",
      "mime_type": "image/jpeg",
      "extracted": {
        "kind": "event_poster",
        "title": "Summer Networking Night",
        "date": "2026-07-24",
        "start_time": "18:00",
        "location": "Toronto Reference Library",
        "confidence": "medium",
        "tool_hints": ["calendar"]
      }
    }
  ]
}
```

The Calendar agent receives the enriched text and creates a draft only. The
existing confirmation step still gates the actual Google Calendar write.

## Naming

Use **Context Builder** as the app-facing name. The implementation package still
lives under `app.intake` because it belongs to the inbound-message path, but the
module name is `context_builder`.

Use **context extraction** for the operation inside the layer. Media
understanding, OCR, link unfurling, PDF parsing, and video summarization can all
be individual extractors that feed the same `content_items` shape.

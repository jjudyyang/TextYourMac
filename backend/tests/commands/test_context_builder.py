import unittest
from unittest.mock import patch

from app.intake.context_builder import prepare_command_context


class ContextBuilderTest(unittest.TestCase):
    @patch("app.intake.context_builder._extract_image_context")
    def test_event_poster_enriches_query_and_tool_hint(self, mock_extract_image):
        mock_extract_image.return_value = {
            "kind": "event_poster",
            "summary": "Poster for Summer Networking Night.",
            "text": "Summer Networking Night\nJuly 24, 2026\n6:00 PM",
            "title": "Summer Networking Night",
            "date": "2026-07-24",
            "start_time": "18:00",
            "end_time": None,
            "duration_minutes": None,
            "location": "Toronto Reference Library",
            "url": None,
            "confidence": "medium",
            "tool_hints": [],
            "reason": "The image contains event-poster fields.",
        }

        prepared = prepare_command_context(
            user_text="add this event to my calendar",
            attachments=[
                {
                    "path": "/tmp/poster.jpg",
                    "mime_type": "image/jpeg",
                }
            ],
        )

        self.assertIn("calendar", prepared.tool_hints)
        self.assertIn("Attached image appears to be an event poster", prepared.query_text)
        self.assertIn("Title: Summer Networking Night", prepared.query_text)
        self.assertIn("Date: 2026-07-24", prepared.query_text)
        self.assertIn("Start time: 18:00", prepared.query_text)
        self.assertIn("Location: Toronto Reference Library", prepared.query_text)


if __name__ == "__main__":
    unittest.main()

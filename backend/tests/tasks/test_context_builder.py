import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.intake.context_builder import prepare_command_context


class ContextBuilderTest(unittest.TestCase):
    @patch("app.intake.context_builder._extract_image_context")
    def test_event_poster_enriches_query_and_tool_hint(self, mock_extract_image):
        mock_extract_image.return_value = {
            "kind": "event_poster",
            "summary": "Poster for Summer Networking Night.",
            "text": "Summer Networking Night\nJuly 24, 2026\n6:00 PM",
            "details": [
                "Hosted at Toronto Reference Library.",
                "Networking and snacks are included.",
            ],
            "menu_items": [
                {
                    "name": "Tea service",
                    "description": "Assorted teas",
                    "price": None,
                    "category": "refreshments",
                }
            ],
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

        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "poster.jpg"
            source_path.write_bytes(b"fake image bytes")
            storage_dir = Path(tempdir) / "stored"

            with patch.dict(os.environ, {"ATTACHMENT_STORAGE_DIR": str(storage_dir)}):
                prepared = prepare_command_context(
                    user_text="add this event to my calendar",
                    attachments=[
                        {
                            "path": str(source_path),
                            "mime_type": "image/jpeg",
                        }
                    ],
                )

            self.assertIn("calendar", prepared.tool_hints)
            self.assertIn(
                "Attached image appears to be an event poster",
                prepared.query_text,
            )
            self.assertIn("Title: Summer Networking Night", prepared.query_text)
            self.assertIn("Date: 2026-07-24", prepared.query_text)
            self.assertIn("Start time: 18:00", prepared.query_text)
            self.assertIn("Location: Toronto Reference Library", prepared.query_text)
            self.assertIn("Networking and snacks are included.", prepared.query_text)
            self.assertIn("Tea service", prepared.query_text)

            item = prepared.content_items[0]
            self.assertTrue(item["stored"])
            self.assertEqual(item["original_path"], str(source_path))
            Path(item["path"]).resolve().relative_to(storage_dir.resolve())
            self.assertEqual(Path(item["path"]).read_bytes(), b"fake image bytes")
            persisted_attachment = mock_extract_image.call_args.args[0]
            self.assertEqual(persisted_attachment.path, item["path"])

    @patch("app.intake.context_builder.subprocess.run")
    @patch("app.intake.context_builder._extract_image_context")
    def test_heic_image_converts_to_jpeg_before_openai(
        self,
        mock_extract_image,
        mock_subprocess_run,
    ):
        mock_extract_image.return_value = {
            "kind": "document",
            "summary": "A photographed book page.",
            "text": "Visible page text.",
            "details": [],
            "menu_items": [],
            "title": "Book page",
            "date": None,
            "start_time": None,
            "end_time": None,
            "duration_minutes": None,
            "location": None,
            "url": None,
            "confidence": "medium",
            "tool_hints": [],
            "reason": "The image contains a page of text.",
        }

        def fake_sips(args, **kwargs):
            output_path = Path(args[args.index("--out") + 1])
            output_path.write_bytes(b"converted jpeg bytes")
            return subprocess.CompletedProcess(args=args, returncode=0)

        mock_subprocess_run.side_effect = fake_sips

        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "book-page.heic"
            source_path.write_bytes(b"fake heic bytes")
            storage_dir = Path(tempdir) / "stored"

            with patch.dict(os.environ, {"ATTACHMENT_STORAGE_DIR": str(storage_dir)}):
                prepared = prepare_command_context(
                    user_text="What book is this?",
                    attachments=[
                        {
                            "path": str(source_path),
                            "mime_type": "image/heic",
                        }
                    ],
                )

        item = prepared.content_items[0]
        self.assertTrue(item["stored"])
        self.assertEqual(item["mime_type"], "image/jpeg")
        self.assertTrue(item["path"].endswith("_openai.jpg"))
        self.assertEqual(item["original_path"], str(source_path))
        self.assertIn("Book page", prepared.query_text)
        openai_attachment = mock_extract_image.call_args.args[0]
        self.assertEqual(openai_attachment.mime_type, "image/jpeg")
        self.assertTrue(openai_attachment.path.endswith("_openai.jpg"))

    def test_image_persists_even_when_context_builder_is_disabled(self):
        with tempfile.TemporaryDirectory() as tempdir:
            source_path = Path(tempdir) / "menu.png"
            source_path.write_bytes(b"fake menu bytes")
            storage_dir = Path(tempdir) / "stored"

            with patch.dict(
                os.environ,
                {
                    "ATTACHMENT_STORAGE_DIR": str(storage_dir),
                    "CONTEXT_BUILDER_ENABLED": "false",
                },
            ):
                prepared = prepare_command_context(
                    user_text="save this",
                    attachments=[
                        {
                            "path": str(source_path),
                            "mime_type": "image/png",
                        }
                    ],
                )

            item = prepared.content_items[0]
            self.assertEqual(item["error"], "context_builder_disabled")
            self.assertTrue(item["stored"])
            self.assertEqual(item["original_path"], str(source_path))
            Path(item["path"]).resolve().relative_to(storage_dir.resolve())


if __name__ == "__main__":
    unittest.main()

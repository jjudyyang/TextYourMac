import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("AGENT_HOST", "127.0.0.1")
os.environ.setdefault("AGENT_PORT", "8001")
os.environ.setdefault("UI_HOST", "127.0.0.1")
os.environ.setdefault("UI_PORT", "3000")
os.environ.setdefault("IMESSAGE_BRIDGE_HOST", "127.0.0.1")
os.environ.setdefault("IMESSAGE_BRIDGE_PORT", "8100")
os.environ.setdefault("SERVER_HOST", "127.0.0.1")
os.environ.setdefault("SERVER_PORT", "8003")

from flask import Flask

from app.tasks.service import UnsupportedQuery
from app.imessage.routes import imessage_bp
from app.imessage.service import reset_imessage_runtime_state


class IMessageRoutesTest(unittest.TestCase):
    def setUp(self):
        reset_imessage_runtime_state()
        app = Flask(__name__)
        app.register_blueprint(imessage_bp)
        self.client = app.test_client()

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.safe_post")
    @patch("app.imessage.service.handle_query")
    def test_new_imessage_runs_query_without_reply(
        self,
        mock_handle_query,
        mock_safe_post,
    ):
        mock_handle_query.return_value = {
            "ok": True,
            "intent": "calendar_count_events",
            "answer": "You have 0 meetings on 2026-07-19.",
        }

        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-123",
                "rowid": 123,
                "text": "How many meetings do I have tomorrow?",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["intent"], "calendar_count_events")
        self.assertFalse(payload["reply"]["sent"])
        mock_handle_query.assert_called_once_with(
            "How many meetings do I have tomorrow?",
            content=None,
            sender_id="+15551234567",
        )
        mock_safe_post.assert_not_called()

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.handle_query")
    def test_status_returns_latest_processed_message(self, mock_handle_query):
        mock_handle_query.return_value = {
            "ok": True,
            "intent": "calendar_next_event",
            "answer": "Your next event is Demo at 1:00 PM. Want the rest of the day?",
        }
        self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-456",
                "rowid": 456,
                "text": "When is my next event?",
                "phone_number": "+15551234567",
            },
        )

        response = self.client.get("/api/imessage/status")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["latest"]["trace_id"], "imsg-456")
        self.assertEqual(payload["latest"]["intent"], "calendar_next_event")
        self.assertFalse(payload["latest"]["reply_sent"])

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.handle_query")
    def test_transcript_endpoint_returns_pasteable_session_text(
        self,
        mock_handle_query,
    ):
        mock_handle_query.return_value = {
            "ok": True,
            "intent": "general_chat",
            "answer": "costco near york is usually open late.",
        }

        with tempfile.TemporaryDirectory() as tempdir:
            transcript_path = Path(tempdir) / "imessage-transcript.jsonl"
            with patch.dict(
                os.environ,
                {"IMESSAGE_TRANSCRIPT_PATH": str(transcript_path)},
                clear=False,
            ):
                self.client.post(
                    "/api/new_imessage",
                    json={
                        "trace_id": "imsg-transcript",
                        "rowid": 457,
                        "text": "Check Costco hours close to me",
                        "contact_label": "jessica 2",
                        "phone_number": "+15551234567",
                    },
                )
                response = self.client.get(
                    "/api/imessage/transcript",
                    query_string={"sender_id": "+15551234567"},
                )

            self.assertTrue(transcript_path.exists())

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 1)
        self.assertIn("Check Costco hours close to me", payload["text"])
        self.assertIn("costco near york", payload["text"])
        self.assertEqual(payload["entries"][0]["sender_id"], "+15551234567")

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.handle_query")
    def test_unsupported_command_is_processed_without_server_error(
        self,
        mock_handle_query,
    ):
        mock_handle_query.side_effect = UnsupportedQuery("Unsupported query: dance")

        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-789",
                "rowid": 789,
                "text": "dance",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["status"], "processed")
        self.assertIn("Unsupported query", payload["result"]["error"])

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "imessage"})
    @patch("app.imessage.service.safe_post")
    @patch("app.imessage.service.handle_query")
    def test_reply_mode_imessage_sends_short_answer(
        self,
        mock_handle_query,
        mock_safe_post,
    ):
        mock_handle_query.return_value = {
            "ok": True,
            "intent": "calendar_next_event",
            "answer": "Your next event is Demo at 1:00 PM.",
        }
        bridge_response = Mock()
        bridge_response.ok = True
        bridge_response.status_code = 200
        mock_safe_post.return_value = bridge_response

        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-321",
                "rowid": 321,
                "text": "When is my next event?",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["reply"]["sent"])
        _, path, forward_payload = mock_safe_post.call_args.args
        self.assertEqual(path, "/api/send_imessage")
        self.assertEqual(forward_payload["target"], "+15551234567")
        self.assertEqual(
            forward_payload["text"],
            "Your next event is Demo at 1:00 PM.",
        )

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.handle_query")
    def test_notion_prefix_maps_to_supplied_content(self, mock_handle_query):
        mock_handle_query.return_value = {
            "ok": True,
            "intent": "create_notion_page",
            "answer": "Created Notion page: TextYourMac Note.",
        }

        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-654",
                "rowid": 654,
                "text": "notion: Build the small loop first.",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        mock_handle_query.assert_called_once_with(
            "Create a Notion page from this supplied content.",
            content="Build the small loop first.",
            sender_id="+15551234567",
        )

    def test_missing_text_returns_400(self):
        response = self.client.post(
            "/api/new_imessage",
            json={"trace_id": "imsg-empty", "rowid": 1},
        )

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "text or attachments are required")

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.prepare_command_context")
    @patch("app.imessage.service.handle_query")
    def test_new_imessage_passes_media_context_to_query(
        self,
        mock_handle_query,
        mock_prepare_command_context,
    ):
        mock_prepare_command_context.return_value = Mock(
            query_text=(
                "User asked: add this event to my calendar\n\n"
                "Extracted event fields:\n"
                "Title: Summer Networking Night\n"
                "Date: 2026-07-24\n"
                "Start time: 18:00"
            ),
            content=None,
            content_items=[
                {
                    "type": "image",
                    "path": "/tmp/poster.jpg",
                    "mime_type": "image/jpeg",
                    "extracted": {"kind": "event_poster"},
                    "error": None,
                }
            ],
            tool_hints=["calendar"],
        )
        mock_handle_query.return_value = {
            "ok": True,
            "intent": "calendar_create_event_confirmation",
            "answer": "Create Summer Networking Night?",
        }

        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-media",
                "rowid": 987,
                "text": "add this event to my calendar",
                "phone_number": "+15551234567",
                "attachments": [
                    {
                        "path": "/tmp/poster.jpg",
                        "mime_type": "image/jpeg",
                    }
                ],
            },
        )

        self.assertEqual(response.status_code, 200)
        mock_prepare_command_context.assert_called_once()
        mock_handle_query.assert_called_once_with(
            mock_prepare_command_context.return_value.query_text,
            content=None,
            sender_id="+15551234567",
            content_items=mock_prepare_command_context.return_value.content_items,
            tool_hints=["calendar"],
        )

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.prepare_command_context")
    @patch("app.imessage.service.handle_query")
    def test_image_context_error_blocks_task_routing(
        self,
        mock_handle_query,
        mock_prepare_command_context,
    ):
        mock_prepare_command_context.return_value = Mock(
            query_text=(
                "User asked: Add this to my calendar\n\n"
                "Attached content item 1: image (image/png)\n"
                "Extraction error: OpenAI API returned 401: invalid_api_key. "
                "Check OPENAI_API_KEY."
            ),
            content=None,
            content_items=[
                {
                    "type": "image",
                    "path": "/tmp/poster.png",
                    "mime_type": "image/png",
                    "extracted": None,
                    "error": (
                        "OpenAI API returned 401: invalid_api_key. "
                        "Check OPENAI_API_KEY."
                    ),
                }
            ],
            tool_hints=[],
        )

        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-image-error",
                "rowid": 988,
                "text": "Add this to my calendar",
                "phone_number": "+15551234567",
                "attachments": [
                    {
                        "path": "/tmp/poster.png",
                        "mime_type": "image/png",
                    }
                ],
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["result"]["intent"], "image_context_error")
        self.assertEqual(
            payload["result"]["error"],
            "OpenAI rejected OPENAI_API_KEY while reading the image.",
        )
        mock_handle_query.assert_not_called()

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.prepare_command_context")
    @patch("app.imessage.service.handle_query")
    def test_failed_image_context_is_remembered_for_followup(
        self,
        mock_handle_query,
        mock_prepare_command_context,
    ):
        image_error = {
            "type": "image",
            "path": "/tmp/book-page.png",
            "mime_type": "image/png",
            "extracted": None,
            "error": "OpenAI API returned 401: invalid_api_key. Check OPENAI_API_KEY.",
        }
        mock_prepare_command_context.side_effect = [
            Mock(
                query_text=(
                    "User asked: Please handle the attached content.\n\n"
                    "Attached content item 1: image (image/png)\n"
                    "Extraction error: OpenAI API returned 401: invalid_api_key."
                ),
                content=None,
                content_items=[image_error],
                tool_hints=[],
            ),
            Mock(
                query_text="What book is this?",
                content=None,
                content_items=[],
                tool_hints=[],
            ),
        ]

        self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-image-first",
                "rowid": 1001,
                "text": "",
                "phone_number": "+15551234567",
                "attachments": [{"path": "/tmp/book-page.png", "mime_type": "image/png"}],
            },
        )
        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-image-followup",
                "rowid": 1002,
                "text": "What book is this?",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["result"]["intent"], "image_context_error")
        self.assertIn("OCR key", payload["result"]["answer"])
        self.assertEqual(
            payload["result"]["error"],
            "OpenAI rejected OPENAI_API_KEY while reading the image.",
        )
        mock_handle_query.assert_not_called()

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.prepare_command_context")
    @patch("app.imessage.service.handle_query")
    def test_previous_image_context_is_reused_for_followup(
        self,
        mock_handle_query,
        mock_prepare_command_context,
    ):
        image_item = {
            "type": "image",
            "path": "/tmp/book-page.png",
            "mime_type": "image/png",
            "extracted": {
                "kind": "document",
                "title": "Book page",
                "summary": "A photographed book page.",
                "text": "Visible book page text.",
                "confidence": "medium",
                "tool_hints": ["notion"],
            },
            "error": None,
        }
        mock_prepare_command_context.side_effect = [
            Mock(
                query_text=(
                    "User asked: Please handle the attached content.\n\n"
                    "Attached content item 1: image (image/png)"
                ),
                content=None,
                content_items=[image_item],
                tool_hints=["notion"],
            ),
            Mock(
                query_text="What book is this?",
                content=None,
                content_items=[],
                tool_hints=[],
            ),
        ]
        mock_handle_query.side_effect = [
            {
                "ok": True,
                "intent": "image_action_clarification",
                "answer": "what should i do with it?",
            },
            {
                "ok": True,
                "intent": "image_question",
                "answer": "looks like a book page, but i can't confirm the title",
            },
        ]

        self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-image-first",
                "rowid": 1003,
                "text": "",
                "phone_number": "+15551234567",
                "attachments": [{"path": "/tmp/book-page.png", "mime_type": "image/png"}],
            },
        )
        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-image-followup",
                "rowid": 1004,
                "text": "\ufffcWhat book is this?",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["intent"], "image_question")
        second_call = mock_handle_query.call_args_list[1]
        self.assertIn("User asked: What book is this?", second_call.args[0])
        self.assertNotIn("\ufffc", second_call.args[0])
        self.assertIn("Previous attached content item", second_call.args[0])
        self.assertEqual(second_call.kwargs["content_items"], [image_item])
        self.assertEqual(second_call.kwargs["tool_hints"], ["notion"])

    @patch.dict(os.environ, {"IMESSAGE_REPLY_MODE": "none"})
    @patch("app.imessage.service.prepare_command_context")
    @patch("app.imessage.service.handle_query")
    def test_unrelated_book_question_does_not_reuse_previous_image(
        self,
        mock_handle_query,
        mock_prepare_command_context,
    ):
        image_item = {
            "type": "image",
            "path": "/tmp/book-page.png",
            "mime_type": "image/png",
            "extracted": {
                "kind": "document",
                "summary": "A photographed book page.",
                "text": "Visible book page text.",
                "confidence": "medium",
                "tool_hints": [],
            },
            "error": None,
        }
        mock_prepare_command_context.side_effect = [
            Mock(
                query_text="User asked: Please handle the attached content.",
                content=None,
                content_items=[image_item],
                tool_hints=[],
            ),
            Mock(
                query_text="what book should i read next?",
                content=None,
                content_items=[],
                tool_hints=[],
            ),
        ]
        mock_handle_query.side_effect = [
            {
                "ok": True,
                "intent": "image_action_clarification",
                "answer": "what should i do with it?",
            },
            {
                "ok": True,
                "intent": "general_chat",
                "answer": "try something short and fun next",
            },
        ]

        self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-image-first",
                "rowid": 1005,
                "text": "",
                "phone_number": "+15551234567",
                "attachments": [{"path": "/tmp/book-page.png", "mime_type": "image/png"}],
            },
        )
        response = self.client.post(
            "/api/new_imessage",
            json={
                "trace_id": "imsg-general-book-question",
                "rowid": 1006,
                "text": "what book should i read next?",
                "phone_number": "+15551234567",
            },
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["result"]["intent"], "general_chat")
        second_call = mock_handle_query.call_args_list[1]
        self.assertEqual(second_call.args[0], "what book should i read next?")
        self.assertNotIn("content_items", second_call.kwargs)
        self.assertNotIn("tool_hints", second_call.kwargs)


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import patch

from flask import Flask

from app.commands.routes import commands_bp


class QueryRouteTest(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(commands_bp)
        self.client = app.test_client()

    def post_query(self, payload):
        return self.client.post("/api/query", json=payload)

    @patch("app.commands.service.count_tmux_processes")
    def test_tmux_process_count(self, mock_count_tmux_processes):
        mock_count_tmux_processes.return_value = {
            "count": 2,
            "processes": ["123 tmux", "456 tmux: server"],
        }

        response = self.post_query(
            {"text": "How many tmux processes are running?"}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "tmux_process_count")
        self.assertEqual(payload["data"]["count"], 2)

    @patch("app.commands.service.answer_calendar_query")
    def test_calendar_two_weeks_from_now(self, mock_answer_calendar_query):
        mock_answer_calendar_query.return_value = {
            "ok": True,
            "intent": "calendar_list_events",
            "answer": "You have nothing on your calendar on 2026-08-01.",
            "data": {
                "date": "2026-08-01",
                "events": [],
            },
        }

        response = self.post_query(
            {"text": "What is on my calendar two weeks from now?"}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "calendar_list_events")
        self.assertEqual(payload["data"]["date"], "2026-08-01")

    @patch("app.commands.service.answer_calendar_query")
    def test_calendar_next_event(self, mock_answer_calendar_query):
        mock_answer_calendar_query.return_value = {
            "ok": True,
            "intent": "calendar_next_event",
            "answer": "Your next event is Design review at 10:00 AM.",
            "data": {
                "event": {"title": "Design review", "start": "10:00 AM"},
                "events": [],
            },
        }

        response = self.post_query({"text": "When is my next event?"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "calendar_next_event")

    def test_supported_queries(self):
        response = self.client.get("/api/query/supported")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        intents = {query["intent"] for query in payload["queries"]}
        self.assertIn("calendar_next_event", intents)
        self.assertIn("calendar_count_events", intents)

    @patch("app.commands.service.create_page_from_content")
    def test_create_notion_page_from_content(self, mock_create_page):
        mock_create_page.return_value = {
            "title": "TextYourMac Note",
            "created_at": "2026-07-18T04:30:00",
            "content_preview": "Build the small loop first.",
            "url": None,
            "fake": True,
        }

        response = self.post_query(
            {
                "text": "Create a Notion page from this supplied content.",
                "content": "Build the small loop first.",
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        mock_create_page.assert_called_once_with("Build the small loop first.")

    @patch("app.commands.service.answer_notion_mcp_query")
    @patch("app.commands.service.notion_mcp_configured")
    def test_fuzzy_notion_query_uses_mcp(
        self,
        mock_notion_mcp_configured,
        mock_answer_notion_mcp_query,
    ):
        mock_notion_mcp_configured.return_value = True
        mock_answer_notion_mcp_query.return_value = {
            "ok": True,
            "intent": "notion_update_page",
            "answer": "Updated Backend Notes.",
            "data": {
                "page_url": "https://notion.so/backend-notes",
            },
        }

        response = self.post_query(
            {
                "text": "Add this to my backend notes in Notion.",
                "content": "The MCP path should search first.",
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "notion_update_page")
        mock_answer_notion_mcp_query.assert_called_once_with(
            "Add this to my backend notes in Notion.",
            content="The MCP path should search first.",
        )

    @patch("app.commands.service.notion_mcp_configured")
    def test_fuzzy_notion_query_requires_mcp_config(
        self,
        mock_notion_mcp_configured,
    ):
        mock_notion_mcp_configured.return_value = False

        response = self.post_query(
            {
                "text": "Add this to my backend notes in Notion.",
                "content": "This should not use the direct API fallback.",
            }
        )

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["intent"], "notion_mcp")
        self.assertEqual(payload["error"], "notion_mcp_config_required")

    def test_create_notion_page_requires_content(self):
        response = self.post_query(
            {"text": "Create a Notion page from this supplied content."}
        )

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        self.assertEqual(payload["error"], "content is required")

    def test_missing_text_returns_400(self):
        response = self.post_query({})

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"], "text is required")

    def test_unsupported_query_returns_400(self):
        response = self.post_query({"text": "Please do a random thing."})

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertIn("Unsupported query", payload["error"])


if __name__ == "__main__":
    unittest.main()

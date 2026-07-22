import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from app.tasks.notion.mcp import (
    DEFAULT_NOTION_MAX_OUTPUT_TOKENS,
    DEFAULT_NOTION_MCP_SERVER_URL,
    DEFAULT_NOTION_MCP_TOKEN_URL,
    NotionMcpConfigError,
    looks_like_notion_query,
    notion_mcp_configured,
    run_notion_mcp_task,
)


class NotionMcpTest(unittest.TestCase):
    def test_looks_like_notion_query(self):
        self.assertTrue(
            looks_like_notion_query("Add this to my backend notes in Notion.")
        )
        self.assertTrue(looks_like_notion_query("Save this to my project docs."))
        self.assertFalse(looks_like_notion_query("Create a meeting tomorrow."))

    def test_requires_notion_mcp_token(self):
        with tempfile.TemporaryDirectory() as tempdir:
            token_path = Path(tempdir) / "missing-notion-token.json"
            with patch.dict(
                "os.environ",
                {"NOTION_MCP_TOKEN_PATH": str(token_path)},
                clear=True,
            ):
                self.assertFalse(notion_mcp_configured())
                with self.assertRaises(NotionMcpConfigError):
                    run_notion_mcp_task("Add this to my notes.")

    def test_configured_with_saved_token_file(self):
        with tempfile.TemporaryDirectory() as tempdir:
            token_path = Path(tempdir) / "notion-mcp-token.json"
            token_path.write_text(json.dumps({"access_token": "saved-token"}))

            with patch.dict(
                "os.environ",
                {"NOTION_MCP_TOKEN_PATH": str(token_path)},
                clear=True,
            ):
                self.assertTrue(notion_mcp_configured())

    @patch.dict(
        "os.environ",
        {
            "OPENAI_API_KEY": "sk-test",
            "NOTION_MCP_ACCESS_TOKEN": "notion-oauth-token",
            "OPENAI_NOTION_MODEL": "gpt-test",
            "USER_CURRENT_LOCATION": "Bahen Centre, University of Toronto",
        },
        clear=True,
    )
    @patch("app.tasks.notion.mcp.requests.post")
    def test_run_notion_mcp_task_posts_openai_mcp_payload(self, mock_post):
        mock_response = Mock()
        mock_response.ok = True
        mock_response.json.return_value = {
            "output_text": (
                '{"action":"updated_page","answer":"Updated Backend Notes.",'
                '"title":"Backend Notes","page_url":"https://notion.so/backend",'
                '"page_id":"page-123","target":"backend notes",'
                '"confidence":"high","tool_calls":[]}'
            ),
            "output": [
                {"type": "mcp_call", "name": "search"},
                {"type": "mcp_call", "name": "notion-update-page"},
            ],
        }
        mock_post.return_value = mock_response

        result = run_notion_mcp_task(
            "Add this to my backend notes in Notion.",
            content="Ship the fuzzy task loop first.",
        )

        self.assertEqual(result["action"], "updated_page")
        self.assertEqual(result["page_url"], "https://notion.so/backend")
        self.assertEqual(result["tool_calls"], ["search", "notion-update-page"])

        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer sk-test")
        payload = kwargs["json"]
        self.assertEqual(payload["model"], "gpt-test")
        self.assertEqual(payload["max_output_tokens"], DEFAULT_NOTION_MAX_OUTPUT_TOKENS)
        self.assertFalse(payload["store"])
        self.assertIn("Ship the fuzzy task loop first.", payload["input"])
        self.assertIn("Configured user context", payload["input"])
        self.assertIn("Bahen Centre", payload["input"])

        notion_tool = payload["tools"][0]
        self.assertEqual(notion_tool["type"], "mcp")
        self.assertEqual(notion_tool["server_url"], DEFAULT_NOTION_MCP_SERVER_URL)
        self.assertEqual(notion_tool["authorization"], "notion-oauth-token")
        self.assertIn("search", notion_tool["allowed_tools"])
        self.assertIn("notion-update-page", notion_tool["allowed_tools"])
        self.assertEqual(payload["tools"][1]["type"], "web_search")

    @patch("app.tasks.notion.mcp.requests.post")
    def test_expired_saved_token_refreshes_before_openai_call(self, mock_post):
        with tempfile.TemporaryDirectory() as tempdir:
            token_path = Path(tempdir) / "notion-mcp-token.json"
            token_path.write_text(
                json.dumps(
                    {
                        "access_token": "expired-token",
                        "refresh_token": "refresh-token",
                        "client_id": "client-123",
                        "token_endpoint": DEFAULT_NOTION_MCP_TOKEN_URL,
                        "expiry": (
                            datetime.now(timezone.utc) - timedelta(minutes=5)
                        ).isoformat(),
                    }
                )
            )

            refresh_response = Mock()
            refresh_response.ok = True
            refresh_response.json.return_value = {
                "access_token": "fresh-token",
                "refresh_token": "rotated-refresh-token",
                "expires_in": 3600,
            }
            openai_response = Mock()
            openai_response.ok = True
            openai_response.json.return_value = {
                "output_text": (
                    '{"action":"created_page","answer":"Created Project Notes.",'
                    '"title":"Project Notes","page_url":"https://notion.so/project",'
                    '"page_id":"page-456","target":"project notes",'
                    '"confidence":"high","tool_calls":[]}'
                ),
                "output": [{"type": "mcp_call", "name": "notion-create-pages"}],
            }
            mock_post.side_effect = [refresh_response, openai_response]

            with patch.dict(
                "os.environ",
                {
                    "OPENAI_API_KEY": "sk-test",
                    "NOTION_MCP_TOKEN_PATH": str(token_path),
                },
                clear=True,
            ):
                result = run_notion_mcp_task("Create project notes in Notion.")

            self.assertEqual(result["action"], "created_page")
            self.assertEqual(mock_post.call_count, 2)

            refresh_call = mock_post.call_args_list[0]
            self.assertEqual(refresh_call.args[0], DEFAULT_NOTION_MCP_TOKEN_URL)
            self.assertEqual(refresh_call.kwargs["data"]["grant_type"], "refresh_token")
            self.assertEqual(refresh_call.kwargs["data"]["client_id"], "client-123")

            openai_call = mock_post.call_args_list[1]
            notion_tool = openai_call.kwargs["json"]["tools"][0]
            self.assertEqual(notion_tool["authorization"], "fresh-token")

            saved_token = json.loads(token_path.read_text())
            self.assertEqual(saved_token["access_token"], "fresh-token")
            self.assertEqual(saved_token["refresh_token"], "rotated-refresh-token")


if __name__ == "__main__":
    unittest.main()

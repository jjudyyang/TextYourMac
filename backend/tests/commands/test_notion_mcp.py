import unittest
from unittest.mock import Mock, patch

from app.commands.notion_mcp import (
    DEFAULT_NOTION_MCP_SERVER_URL,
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

    @patch.dict("os.environ", {}, clear=True)
    def test_requires_notion_mcp_token(self):
        self.assertFalse(notion_mcp_configured())
        with self.assertRaises(NotionMcpConfigError):
            run_notion_mcp_task("Add this to my notes.")

    @patch.dict(
        "os.environ",
        {
            "OPENAI_API_KEY": "sk-test",
            "NOTION_MCP_ACCESS_TOKEN": "notion-oauth-token",
            "OPENAI_NOTION_MODEL": "gpt-test",
        },
        clear=True,
    )
    @patch("app.commands.notion_mcp.requests.post")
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
        self.assertFalse(payload["store"])
        self.assertIn("Ship the fuzzy task loop first.", payload["input"])

        notion_tool = payload["tools"][0]
        self.assertEqual(notion_tool["type"], "mcp")
        self.assertEqual(notion_tool["server_url"], DEFAULT_NOTION_MCP_SERVER_URL)
        self.assertEqual(notion_tool["authorization"], "notion-oauth-token")
        self.assertIn("search", notion_tool["allowed_tools"])
        self.assertIn("notion-update-page", notion_tool["allowed_tools"])


if __name__ == "__main__":
    unittest.main()

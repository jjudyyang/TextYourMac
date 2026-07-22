import unittest
from unittest.mock import Mock, patch

from app.tasks.notion.client import (
    NotionConfigError,
    _content_blocks,
    create_page_from_content,
)


class NotionClientTest(unittest.TestCase):
    @patch.dict(
        "os.environ",
        {
            "NOTION_TOKEN": "secret_test",
            "NOTION_PARENT_PAGE_ID": "parent-page-id",
        },
        clear=False,
    )
    @patch("app.tasks.notion.client.requests.post")
    def test_create_page_from_content_posts_to_notion(self, mock_post):
        mock_response = Mock()
        mock_response.ok = True
        mock_response.json.return_value = {
            "id": "new-page-id",
            "created_time": "2026-07-18T12:00:00.000Z",
            "url": "https://notion.so/new-page",
        }
        mock_post.return_value = mock_response

        result = create_page_from_content("Build the small loop first.")

        self.assertEqual(result["title"], "Build the small loop first.")
        self.assertEqual(result["page_id"], "new-page-id")
        self.assertEqual(result["url"], "https://notion.so/new-page")
        self.assertFalse(result["fake"])

        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer secret_test")
        self.assertEqual(kwargs["json"]["parent"]["page_id"], "parent-page-id")
        self.assertEqual(
            kwargs["json"]["properties"]["title"]["title"][0]["text"]["content"],
            "Build the small loop first.",
        )
        self.assertEqual(
            kwargs["json"]["children"][0]["paragraph"]["rich_text"][0]["text"][
                "content"
            ],
            "Build the small loop first.",
        )

    @patch.dict(
        "os.environ",
        {
            "NOTION_TOKEN": "secret_test",
            "NOTION_PARENT_PAGE_ID": "parent-page-id",
        },
        clear=False,
    )
    @patch("app.tasks.notion.client.requests.post")
    def test_create_page_from_content_accepts_explicit_title(self, mock_post):
        mock_response = Mock()
        mock_response.ok = True
        mock_response.json.return_value = {
            "id": "new-page-id",
            "created_time": "2026-07-18T12:00:00.000Z",
            "url": "https://notion.so/new-page",
        }
        mock_post.return_value = mock_response

        result = create_page_from_content(
            "Screenshot of a video call.",
            title="Pookie",
        )

        self.assertEqual(result["title"], "Pookie")
        _, kwargs = mock_post.call_args
        self.assertEqual(
            kwargs["json"]["properties"]["title"]["title"][0]["text"]["content"],
            "Pookie",
        )
        self.assertEqual(
            kwargs["json"]["children"][0]["paragraph"]["rich_text"][0]["text"][
                "content"
            ],
            "Screenshot of a video call.",
        )

    @patch.dict("os.environ", {}, clear=True)
    def test_create_page_from_content_requires_env(self):
        with self.assertRaises(NotionConfigError):
            create_page_from_content("Missing config should fail clearly.")

    def test_content_blocks_use_native_notion_blocks(self):
        blocks = _content_blocks(
            "\n".join(
                [
                    "# Toronto Picnic Plan",
                    "",
                    "## Spots",
                    "- High Park",
                    "- Trinity Bellwoods",
                    "- [x] Check next week's weather",
                    "- [ ] Book a picnic window",
                    "",
                    "1. Pick the park",
                    "2. Invite Jessica",
                    "",
                    "> bring a blanket",
                    "---",
                    "https://example.com/details",
                    "",
                    "```python",
                    "print('picnic')",
                    "```",
                ]
            )
        )

        block_types = [block["type"] for block in blocks]
        self.assertEqual(block_types[0], "heading_1")
        self.assertIn("heading_2", block_types)
        self.assertIn("bulleted_list_item", block_types)
        self.assertIn("to_do", block_types)
        self.assertIn("numbered_list_item", block_types)
        self.assertIn("quote", block_types)
        self.assertIn("divider", block_types)
        self.assertIn("bookmark", block_types)
        self.assertIn("code", block_types)
        self.assertEqual(
            blocks[0]["heading_1"]["rich_text"][0]["text"]["content"],
            "Toronto Picnic Plan",
        )
        todos = [block for block in blocks if block["type"] == "to_do"]
        self.assertTrue(todos[0]["to_do"]["checked"])
        self.assertFalse(todos[1]["to_do"]["checked"])
        code = next(block for block in blocks if block["type"] == "code")
        self.assertEqual(code["code"]["language"], "python")

    def test_content_blocks_turn_markdown_links_into_rich_links(self):
        blocks = _content_blocks(
            "Read [Pilot Coffee](https://pilotcoffeeroasters.com/) before going."
        )

        rich_text = blocks[0]["paragraph"]["rich_text"]
        linked = rich_text[1]
        self.assertEqual(linked["text"]["content"], "Pilot Coffee")
        self.assertEqual(
            linked["text"]["link"],
            {"url": "https://pilotcoffeeroasters.com/"},
        )

    def test_content_blocks_convert_markdown_table(self):
        blocks = _content_blocks(
            "\n".join(
                [
                    "| Place | Why |",
                    "| --- | --- |",
                    "| High Park | picnic tables |",
                    "| Riverdale Park | skyline |",
                ]
            )
        )

        self.assertEqual(blocks[0]["type"], "table")
        table = blocks[0]["table"]
        self.assertTrue(table["has_column_header"])
        self.assertEqual(table["table_width"], 2)
        self.assertEqual(len(table["children"]), 3)
        self.assertEqual(
            table["children"][0]["table_row"]["cells"][0][0]["text"]["content"],
            "Place",
        )


if __name__ == "__main__":
    unittest.main()

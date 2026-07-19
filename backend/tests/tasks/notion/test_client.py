import unittest
from unittest.mock import Mock, patch

from app.tasks.notion.client import NotionConfigError, create_page_from_content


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


if __name__ == "__main__":
    unittest.main()

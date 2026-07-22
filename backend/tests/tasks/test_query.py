import unittest
from unittest.mock import patch
import os
import tempfile

from flask import Flask

from app.tasks.calendar.service import CalendarUnsupportedQuery
from app.tasks.calendar.session import clear_all_calendar_sessions
from app.tasks.conversation.session import clear_all_conversation_histories
from app.tasks.notion.client import NotionError
from app.tasks.notion.mcp import NotionMcpApiError
from app.tasks.routes import tasks_bp


class QueryRouteTest(unittest.TestCase):
    def setUp(self):
        clear_all_calendar_sessions()
        clear_all_conversation_histories()
        app = Flask(__name__)
        app.register_blueprint(tasks_bp)
        self.client = app.test_client()

    def post_query(self, payload):
        return self.client.post("/api/query", json=payload)

    @patch("app.tasks.service.answer_calendar_query")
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

    @patch("app.tasks.service.answer_calendar_query")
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
        self.assertIn("general_chat", intents)
        self.assertIn("conversation_start", intents)
        self.assertIn("conversation_end", intents)

    def test_image_summary_request_returns_rich_media_context(self):
        response = self.post_query(
            {
                "text": "Parse this image and tell me what is on the menu",
                "content_items": [_menu_image_item()],
                "tool_hints": ["calendar"],
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "image_context")
        self.assertIn("SEOULICIOUS LUNCH SPECIALS", payload["answer"])
        self.assertIn("Bibimbap", payload["answer"])
        self.assertIn("$12.99", payload["answer"])

    @patch("app.tasks.service.create_multimodal_text_response")
    def test_image_question_uses_actual_image_when_available(
        self,
        mock_create_multimodal_text_response,
    ):
        mock_create_multimodal_text_response.return_value = (
            "looks like a book page, but i can't confirm the title from this crop"
        )
        image_item = _menu_image_item()
        with tempfile.NamedTemporaryFile(suffix=".png") as image_file:
            image_file.write(b"fake image bytes")
            image_file.flush()
            image_item["path"] = image_file.name

            response = self.post_query(
                {
                    "text": "What book is this?",
                    "content_items": [image_item],
                    "tool_hints": ["notion"],
                }
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "image_question")
        self.assertIn("can't confirm", payload["answer"])
        mock_create_multimodal_text_response.assert_called_once()
        kwargs = mock_create_multimodal_text_response.call_args.kwargs
        self.assertIn("What book is this?", kwargs["user_text"])
        self.assertTrue(kwargs["image_urls"][0].startswith("data:image/png;base64,"))

    @patch("app.tasks.service.answer_calendar_query")
    def test_unclear_image_request_lists_available_actions_without_question(
        self,
        mock_answer_calendar_query,
    ):
        response = self.post_query(
            {
                "text": "Here is an image",
                "content_items": [_menu_image_item()],
                "tool_hints": ["calendar"],
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "image_action_clarification")
        self.assertNotIn("?", payload["answer"])
        self.assertIn("I can summarize it", payload["answer"])
        self.assertIn("save it to Notion", payload["answer"])
        self.assertIn("create a calendar event", payload["answer"])
        self.assertIn("media_context", payload["data"])
        self.assertIn("create_calendar_event", payload["data"]["suggested_actions"])
        mock_answer_calendar_query.assert_not_called()

    @patch("app.tasks.service.answer_calendar_query")
    def test_calendar_result_keeps_image_menu_details(
        self,
        mock_answer_calendar_query,
    ):
        mock_answer_calendar_query.return_value = {
            "ok": True,
            "intent": "calendar_create_event_pending",
            "answer": "i need the day before i can schedule SEOULICIOUS LUNCH SPECIALS",
            "data": {
                "draft": {
                    "title": "SEOULICIOUS LUNCH SPECIALS",
                    "date": None,
                    "start_time": "11:30",
                },
                "missing_fields": ["date"],
            },
        }

        response = self.post_query(
            {
                "text": "Add this event to my calendar",
                "content_items": [_menu_image_item()],
                "tool_hints": ["calendar"],
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "calendar_create_event_pending")
        self.assertNotIn("?", payload["answer"])
        self.assertIn("Visible items include", payload["answer"])
        self.assertIn("Bibimbap", payload["answer"])
        self.assertIn("media_context", payload["data"])

    @patch("app.tasks.service.create_page_from_content")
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

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.create_page_from_content")
    @patch("app.tasks.service.create_text_response")
    def test_hey_notion_research_request_creates_page_without_clarifying(
        self,
        mock_create_text_response,
        mock_create_page,
        mock_answer_notion_mcp_query,
    ):
        mock_create_text_response.return_value = (
            "Oscar Best Picture Watchlist\n\n"
            "- 2026: Anora, The Brutalist, A Complete Unknown\n"
            "- 2025: Oppenheimer, Anatomy of a Fall, The Holdovers"
        )
        mock_create_page.return_value = {
            "title": "Oscar Best Picture Watchlist",
            "created_at": "2026-07-19T04:30:00",
            "content_preview": "Oscar Best Picture Watchlist",
            "url": "https://notion.so/oscar-watchlist",
            "fake": False,
            "page_id": "page-id",
        }

        response = self.post_query(
            {
                "text": (
                    "Hey Notion can you make me a list of all of the Oscar movies "
                    "from the past 4 years? I want to be a more educated movie "
                    "watcher. put this in a notion page."
                )
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        self.assertIn("here's the Notion link", payload["answer"])
        self.assertIn("https://notion.so/oscar-watchlist", payload["answer"])
        self.assertNotIn("?", payload["answer"])
        mock_answer_notion_mcp_query.assert_not_called()
        mock_create_text_response.assert_called_once()
        kwargs = mock_create_text_response.call_args.kwargs
        self.assertTrue(kwargs["use_web_search"])
        self.assertTrue(kwargs["force_web_search"])
        self.assertFalse(kwargs["use_file_search"])
        self.assertIn("Oscar movies from the past 4 years", kwargs["user_text"])
        self.assertIn("last four Academy Awards", kwargs["instructions"])
        mock_create_page.assert_called_once_with(
            mock_create_text_response.return_value,
            title="Oscar Best Picture Watchlist",
        )

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.create_page_from_content")
    @patch("app.tasks.service.create_text_response")
    def test_hey_notion_research_without_page_word_creates_page_with_profile(
        self,
        mock_create_text_response,
        mock_create_page,
        mock_answer_notion_mcp_query,
    ):
        mock_create_text_response.return_value = (
            "Toronto Picnic Plan\n\n- High Park\n- Trinity Bellwoods"
        )
        mock_create_page.return_value = {
            "title": "Toronto Picnic Plan",
            "created_at": "2026-07-19T04:30:00",
            "content_preview": "Toronto Picnic Plan",
            "url": "https://notion.so/picnic-plan",
            "fake": False,
            "page_id": "page-id",
        }

        with patch.dict(
            os.environ,
            {
                "USER_CURRENT_LOCATION": "Bahen Centre, University of Toronto",
                "USER_FOOD_PREFERENCES": "good picnic snacks",
            },
            clear=False,
        ):
            response = self.post_query(
                {
                    "text": (
                        "Hey Notion, make a list of the best park and picnic spots "
                        "in toronto and also whats the weather in the next week"
                    )
                }
            )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        self.assertIn("https://notion.so/picnic-plan", payload["answer"])
        mock_answer_notion_mcp_query.assert_not_called()
        prompt = mock_create_text_response.call_args.kwargs["user_text"]
        self.assertIn("Configured user context", prompt)
        self.assertIn("Bahen Centre", prompt)
        self.assertTrue(mock_create_text_response.call_args.kwargs["force_web_search"])

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.notion_mcp_configured")
    @patch("app.tasks.service.create_page_from_content")
    @patch("app.tasks.service.create_text_response")
    def test_notion_research_page_falls_back_to_mcp_when_direct_api_missing(
        self,
        mock_create_text_response,
        mock_create_page,
        mock_notion_mcp_configured,
        mock_answer_notion_mcp_query,
    ):
        mock_create_text_response.return_value = "Oscar Watchlist\n\n- Anora"
        mock_create_page.side_effect = NotionError("NOTION_TOKEN is required")
        mock_notion_mcp_configured.return_value = True
        mock_answer_notion_mcp_query.return_value = {
            "ok": True,
            "intent": "notion_create_page",
            "answer": "created it",
            "data": {
                "title": "Oscar Watchlist",
                "page_url": "https://notion.so/oscar-mcp",
                "page_id": "mcp-page-id",
            },
        }

        response = self.post_query(
            {"text": "Hey Notion make me a list of Oscar movies from the past 4 years"}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        self.assertEqual(payload["data"]["via"], "notion_mcp")
        self.assertIn("https://notion.so/oscar-mcp", payload["answer"])
        mock_answer_notion_mcp_query.assert_called_once()

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.notion_mcp_configured")
    @patch("app.tasks.service.create_page_from_content")
    @patch("app.tasks.service.create_text_response")
    def test_notion_reference_request_uses_recent_conversation_context(
        self,
        mock_create_text_response,
        mock_create_page,
        mock_notion_mcp_configured,
        mock_answer_notion_mcp_query,
    ):
        mock_create_text_response.side_effect = [
            "pilot coffee, dineen coffee, and fika cafe.",
            "Toronto Coffee Shops\n\n- Pilot Coffee\n- Dineen Coffee\n- Fika Cafe",
        ]
        mock_create_page.return_value = {
            "title": "Toronto Coffee Shops",
            "created_at": "2026-07-19T06:30:00",
            "content_preview": "Toronto Coffee Shops",
            "url": "https://notion.so/coffee-shops",
            "fake": False,
            "page_id": "page-id",
        }

        self.post_query(
            {
                "text": "what are the coffee places near me?",
                "sender_id": "jessica",
            }
        )
        response = self.post_query(
            {
                "text": "Make me a notion list of these coffee shops",
                "sender_id": "jessica",
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        prompt = mock_create_text_response.call_args_list[1].kwargs["user_text"]
        self.assertIn("Recent conversation with this sender", prompt)
        self.assertIn("pilot coffee, dineen coffee, and fika cafe", prompt)
        self.assertIn("Current user request", prompt)
        mock_answer_notion_mcp_query.assert_not_called()

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.notion_mcp_configured")
    @patch("app.tasks.service.create_page_from_content")
    @patch("app.tasks.service.create_text_response")
    def test_notion_page_failure_reports_direct_and_mcp_causes(
        self,
        mock_create_text_response,
        mock_create_page,
        mock_notion_mcp_configured,
        mock_answer_notion_mcp_query,
    ):
        mock_create_text_response.return_value = "Coffee Shops\n\n- Pilot Coffee"
        mock_create_page.side_effect = NotionError("NOTION_TOKEN is required")
        mock_notion_mcp_configured.return_value = True
        mock_answer_notion_mcp_query.side_effect = NotionMcpApiError(
            "OpenAI Notion MCP request returned 401: invalid_api_key"
        )

        response = self.post_query(
            {"text": "Make me a notion list of these coffee shops"}
        )

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        self.assertIn("direct Notion keys are missing", payload["answer"])
        self.assertIn("OpenAI key for Notion MCP is invalid", payload["answer"])
        self.assertIn("NOTION_TOKEN is required", payload["error"])
        self.assertIn("invalid_api_key", payload["error"])

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.create_page_from_content")
    def test_image_notion_page_request_creates_page_without_clarifying(
        self,
        mock_create_page,
        mock_answer_notion_mcp_query,
    ):
        mock_create_page.return_value = {
            "title": "Pookie",
            "created_at": "2026-07-18T04:30:00",
            "content_preview": "Screenshot of a video call showing Sebastian Tia.",
            "url": "https://notion.so/pookie",
            "fake": False,
            "page_id": "page-id",
        }

        response = self.post_query(
            {
                "text": "Add this to a new notion page called Pookie",
                "content_items": [_video_call_image_item()],
                "tool_hints": ["notion"],
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "create_notion_page")
        self.assertEqual(payload["answer"], "made the Notion page: Pookie")
        mock_answer_notion_mcp_query.assert_not_called()
        mock_create_page.assert_called_once()
        args, kwargs = mock_create_page.call_args
        self.assertEqual(kwargs["title"], "Pookie")
        self.assertIn("Screenshot of a video call", args[0])
        self.assertIn("Sebastian Tia", args[0])
        self.assertIn("reaction hearts", args[0])

    @patch("app.tasks.service.answer_calendar_query")
    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.notion_mcp_configured")
    def test_hey_notion_add_to_existing_destination_uses_mcp(
        self,
        mock_notion_mcp_configured,
        mock_answer_notion_mcp_query,
        mock_answer_calendar_query,
    ):
        mock_notion_mcp_configured.return_value = True
        mock_answer_notion_mcp_query.return_value = {
            "ok": True,
            "intent": "notion_update_page",
            "answer": "added it to places to try.",
            "data": {"page_url": "https://notion.so/places"},
        }

        response = self.post_query(
            {"text": "Hey Notion, add this restaurant to where i want to go"}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "notion_update_page")
        mock_answer_notion_mcp_query.assert_called_once_with(
            "In Notion, add this restaurant to where i want to go",
            content=None,
        )
        mock_answer_calendar_query.assert_not_called()

    @patch("app.tasks.service.answer_calendar_query")
    def test_hey_calendar_addresses_calendar_tool(self, mock_answer_calendar_query):
        mock_answer_calendar_query.return_value = {
            "ok": True,
            "intent": "calendar_create_event_confirmation",
            "answer": "ready to create Demo on Monday, July 20 at 3:00 PM for 30 minutes. k or okay confirms. no cancels.",
            "data": {"awaiting_confirmation": True},
        }

        response = self.post_query(
            {"text": "Hey Calendar can you create a meeting called Demo tomorrow at 3pm"}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "calendar_create_event_confirmation")
        mock_answer_calendar_query.assert_called_once_with(
            "create a meeting called Demo tomorrow at 3pm",
            sender_id=None,
        )

    @patch("app.tasks.service.answer_calendar_query")
    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.notion_mcp_configured")
    def test_add_to_destination_defaults_to_notion(
        self,
        mock_notion_mcp_configured,
        mock_answer_notion_mcp_query,
        mock_answer_calendar_query,
    ):
        mock_notion_mcp_configured.return_value = True
        mock_answer_notion_mcp_query.return_value = {
            "ok": True,
            "intent": "notion_update_page",
            "answer": "added it to Movie Watchlist.",
            "data": {"page_url": "https://notion.so/movie-watchlist"},
        }

        response = self.post_query({"text": "add Dune to my movie watchlist"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "notion_update_page")
        mock_answer_notion_mcp_query.assert_called_once_with(
            "In Notion, add Dune to my movie watchlist",
            content=None,
        )
        mock_answer_calendar_query.assert_not_called()

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.answer_calendar_query")
    def test_add_to_calendar_still_uses_calendar(
        self,
        mock_answer_calendar_query,
        mock_answer_notion_mcp_query,
    ):
        mock_answer_calendar_query.return_value = {
            "ok": True,
            "intent": "calendar_create_event_pending",
            "answer": "i need the day before i can schedule it",
            "data": {"missing_fields": ["date"]},
        }

        response = self.post_query({"text": "add this event to my calendar"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "calendar_create_event_pending")
        mock_answer_calendar_query.assert_called_once_with(
            "add this event to my calendar",
            sender_id=None,
        )
        mock_answer_notion_mcp_query.assert_not_called()

    @patch("app.tasks.service.answer_notion_mcp_query")
    @patch("app.tasks.service.notion_mcp_configured")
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

    @patch("app.tasks.service.notion_mcp_configured")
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

    @patch("app.tasks.service.create_text_response")
    def test_general_question_uses_chat_fallback(self, mock_create_text_response):
        mock_create_text_response.return_value = (
            "Cold water can help with soreness, while warmth may feel better later. Want a recovery plan?"
        )

        response = self.post_query(
            {"text": "Should I take a hot or cold bath after I run a marathon?"}
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "general_chat")
        self.assertIn("Cold water", payload["answer"])
        self.assertNotIn("Want a recovery plan", payload["answer"])
        self.assertNotIn("?", payload["answer"])
        mock_create_text_response.assert_called_once()
        instructions = mock_create_text_response.call_args.kwargs["instructions"]
        self.assertIn("personal text message", instructions)
        self.assertIn("fast, informal, and highly context-driven", instructions)
        self.assertIn("Match the user's pace", instructions)
        self.assertIn("mirror their tone", instructions)
        self.assertIn("Never ask follow-up questions", instructions)
        self.assertIn("Do not end with a question", instructions)
        self.assertIn("160 GSM-7", instructions)
        self.assertIn("70 characters", instructions)
        self.assertIn("customer-support phrasing", instructions)
        self.assertIn("toronto rn: mostly cloudy, 23c", instructions)
        self.assertIn("Currently mostly cloudy and 23", instructions)
        self.assertIn("23c", instructions)
        self.assertTrue(mock_create_text_response.call_args.kwargs["use_web_search"])
        self.assertFalse(mock_create_text_response.call_args.kwargs["force_web_search"])
        prompt = mock_create_text_response.call_args.kwargs["user_text"]
        self.assertIn("start of a fresh chat", prompt)

    @patch("app.tasks.service.create_text_response")
    def test_live_general_question_requires_web_search(self, mock_create_text_response):
        mock_create_text_response.return_value = (
            "Toronto is about 23 C and mostly cloudy right now."
        )

        response = self.post_query({"text": "What's the weather in Toronto today?"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "general_chat")
        self.assertTrue(mock_create_text_response.call_args.kwargs["use_web_search"])
        self.assertTrue(mock_create_text_response.call_args.kwargs["force_web_search"])
        self.assertFalse(
            mock_create_text_response.call_args.kwargs["use_code_interpreter"]
        )

    @patch("app.tasks.service.create_text_response")
    def test_unrelated_message_does_not_get_stuck_in_calendar_draft(
        self,
        mock_create_text_response,
    ):
        mock_create_text_response.return_value = "costco near york is usually open late."

        self.post_query(
            {
                "text": "Create a meeting with Alex tomorrow",
                "sender_id": "jessica",
            }
        )
        response = self.post_query(
            {
                "text": "Check the Costco hours close to me",
                "sender_id": "jessica",
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["intent"], "general_chat")
        self.assertIn("costco", payload["answer"])
        self.assertTrue(mock_create_text_response.call_args.kwargs["force_web_search"])

    @patch("app.tasks.service.create_text_response")
    def test_general_chat_uses_configured_user_context(
        self,
        mock_create_text_response,
    ):
        mock_create_text_response.return_value = "Looks rainy in Toronto today."

        with patch.dict(
            os.environ,
            {
                "USER_HOME_CITY": "Toronto",
                "USER_HOME_REGION": "Ontario",
                "USER_TIMEZONE": "America/Toronto",
            },
            clear=False,
        ):
            response = self.post_query({"text": "what's the weather today?"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["intent"], "general_chat")
        prompt = mock_create_text_response.call_args.kwargs["user_text"]
        self.assertIn("Configured user context:", prompt)
        self.assertIn("Home city: Toronto", prompt)
        self.assertIn("Home region: Ontario", prompt)
        self.assertIn("Timezone: America/Toronto", prompt)
        self.assertIn("default to the configured home/default location", prompt)
        self.assertTrue(mock_create_text_response.call_args.kwargs["force_web_search"])

    @patch("app.tasks.service.create_text_response")
    def test_general_chat_keeps_exact_address_as_needed_only(
        self,
        mock_create_text_response,
    ):
        mock_create_text_response.return_value = "I'll use your city unless we need the exact address."

        with patch.dict(
            os.environ,
            {
                "USER_HOME_ADDRESS": "123 Example St, Toronto, ON",
                "USER_HOME_CITY": "Toronto",
            },
            clear=False,
        ):
            response = self.post_query({"text": "find coffee near me"})

        self.assertEqual(response.status_code, 200)
        prompt = mock_create_text_response.call_args.kwargs["user_text"]
        self.assertIn("Home address: 123 Example St, Toronto, ON", prompt)
        self.assertIn(
            "Only mention or use an exact street address when it is needed",
            prompt,
        )
        self.assertTrue(mock_create_text_response.call_args.kwargs["force_web_search"])

    @patch("app.tasks.service.create_text_response")
    def test_math_question_enables_code_interpreter(self, mock_create_text_response):
        mock_create_text_response.return_value = "20% tip on $42 is $8.40."

        response = self.post_query({"text": "Calculate a 20% tip on $42"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["intent"], "general_chat")
        self.assertTrue(mock_create_text_response.call_args.kwargs["use_web_search"])
        self.assertFalse(mock_create_text_response.call_args.kwargs["force_web_search"])
        self.assertTrue(
            mock_create_text_response.call_args.kwargs["use_code_interpreter"]
        )

    @patch("app.tasks.service.create_text_response")
    def test_general_followup_includes_recent_conversation(
        self,
        mock_create_text_response,
    ):
        mock_create_text_response.side_effect = [
            "Yes, I mean Celsius.",
            "20 C is 68 F.",
        ]

        self.post_query(
            {
                "text": "yes celsius",
                "sender_id": "judy",
            }
        )
        response = self.post_query(
            {
                "text": "yes convert 20",
                "sender_id": "judy",
            }
        )

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["intent"], "general_chat")
        self.assertEqual(payload["answer"], "20 C is 68 F.")
        second_prompt = mock_create_text_response.call_args_list[1].kwargs["user_text"]
        self.assertIn("continuing an active chat", second_prompt)
        self.assertIn("User: yes celsius", second_prompt)
        self.assertIn("Assistant: Yes, I mean Celsius.", second_prompt)
        self.assertIn("Current user message:\nyes convert 20", second_prompt)

    @patch("app.tasks.service.create_text_response")
    def test_conversation_end_clears_memory(self, mock_create_text_response):
        mock_create_text_response.side_effect = [
            "Celsius context saved.",
            "Fresh answer.",
        ]

        self.post_query({"text": "we are talking about Celsius", "sender_id": "judy"})
        response = self.post_query({"text": "thank you", "sender_id": "judy"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["intent"], "conversation_end")
        self.assertIn("next message starts fresh", payload["answer"])
        self.assertEqual(mock_create_text_response.call_count, 1)

        self.post_query({"text": "yes convert 20", "sender_id": "judy"})
        fresh_prompt = mock_create_text_response.call_args.kwargs["user_text"]
        self.assertIn("start of a fresh chat", fresh_prompt)
        self.assertNotIn("Celsius context saved", fresh_prompt)

    @patch("app.tasks.service.create_text_response")
    def test_conversation_start_resets_memory(self, mock_create_text_response):
        mock_create_text_response.return_value = "Remembering temperature context."

        self.post_query({"text": "we are talking about Celsius", "sender_id": "judy"})
        response = self.post_query({"text": "new chat", "sender_id": "judy"})

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["intent"], "conversation_start")
        self.assertIn("fresh chat", payload["answer"])

    @patch("app.tasks.service.answer_calendar_query")
    @patch("app.tasks.service.create_text_response")
    def test_action_handler_failure_does_not_fall_back_to_chat(
        self,
        mock_create_text_response,
        mock_answer_calendar_query,
    ):
        mock_answer_calendar_query.side_effect = CalendarUnsupportedQuery("nope")

        response = self.post_query(
            {"text": "What is on my calendar someday-ish?"}
        )

        self.assertEqual(response.status_code, 400)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertIn("Unsupported query", payload["error"])
        mock_create_text_response.assert_not_called()

def _menu_image_item():
    return {
        "type": "image",
        "path": "/tmp/lunch.png",
        "mime_type": "image/png",
        "extracted": {
            "kind": "event_poster",
            "summary": "Lunch specials flyer for a Korean restaurant.",
            "text": "SEOULICIOUS LUNCH SPECIALS\nBibimbap $12.99",
            "details": ["Available 11:30 AM to 3:30 PM."],
            "menu_items": [
                {
                    "name": "Bibimbap",
                    "description": "Rice bowl with vegetables",
                    "price": "$12.99",
                    "category": "lunch special",
                },
                {
                    "name": "Kimchi Fried Rice",
                    "description": None,
                    "price": "$11.99",
                    "category": "lunch special",
                },
            ],
            "title": "SEOULICIOUS LUNCH SPECIALS",
            "date": None,
            "start_time": "11:30",
            "end_time": "15:30",
            "duration_minutes": 240,
            "location": None,
            "url": None,
            "confidence": "high",
            "tool_hints": ["calendar"],
            "reason": "The flyer has lunch-special hours and menu items.",
        },
        "error": None,
    }


def _video_call_image_item():
    return {
        "type": "image",
        "path": "/tmp/video-call.png",
        "mime_type": "image/png",
        "extracted": {
            "kind": "screenshot",
            "summary": "Screenshot of a video call showing Sebastian Tia.",
            "text": "Sebastian Tia\njudy",
            "details": [
                "Large participant labeled Sebastian Tia.",
                "Small participant tile labeled judy in the top right.",
                "Visible reaction hearts and meeting toolbar.",
            ],
            "menu_items": [],
            "title": "Video call screenshot",
            "date": None,
            "start_time": None,
            "end_time": None,
            "duration_minutes": None,
            "location": None,
            "url": None,
            "confidence": "high",
            "tool_hints": ["notion"],
            "reason": "The image is a screenshot with visible call details.",
        },
        "error": None,
    }


if __name__ == "__main__":
    unittest.main()

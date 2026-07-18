from datetime import date
from unittest.mock import patch
import unittest

from app.commands.calendar.service import (
    CalendarUnsupportedQuery,
    answer_calendar_query,
)
from app.commands.calendar.agent import _parse_common_calendar_action
from app.commands.calendar.session import clear_all_calendar_sessions


class CalendarServiceTest(unittest.TestCase):
    def setUp(self):
        clear_all_calendar_sessions()

    def tearDown(self):
        clear_all_calendar_sessions()

    @patch("app.commands.calendar.service.parse_calendar_action")
    @patch("app.commands.calendar.service.get_next_event")
    def test_next_event_query(self, mock_get_next_event, mock_parse_action):
        mock_parse_action.return_value = {
            "action": "next_event",
            "date": None,
            "reason": "User asked for next calendar event.",
        }
        mock_get_next_event.return_value = {
            "event": {
                "title": "Design review",
                "start": "10:00 AM",
                "end": "10:30 AM",
            },
            "events": [],
        }

        result = answer_calendar_query("When is my next event?")

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_next_event")
        self.assertIn("Design review", result["answer"])

    @patch("app.commands.calendar.service.parse_calendar_action")
    @patch("app.commands.calendar.service.get_events_for_day")
    def test_how_many_meetings_tomorrow(
        self,
        mock_get_events_for_day,
        mock_parse_action,
    ):
        mock_parse_action.return_value = {
            "action": "count_events_on_date",
            "date": "2026-07-19",
            "reason": "User asked how many meetings are tomorrow.",
        }
        mock_get_events_for_day.return_value = {
            "date": "2026-07-19",
            "events": [
                {"title": "Standup", "start": "9:00 AM", "end": "9:15 AM"},
                {"title": "Planning", "start": "1:00 PM", "end": "2:00 PM"},
            ],
        }

        result = answer_calendar_query("How many meetings do I have tomorrow?")

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_count_events")
        self.assertEqual(result["data"]["count"], 2)

    @patch("app.commands.calendar.service.parse_calendar_action")
    @patch("app.commands.calendar.service.get_events_for_day")
    def test_calendar_two_weeks_from_now(
        self,
        mock_get_events_for_day,
        mock_parse_action,
    ):
        mock_parse_action.return_value = {
            "action": "events_on_date",
            "date": "2026-08-01",
            "reason": "User asked what is on their calendar two weeks from now.",
        }
        mock_get_events_for_day.return_value = {
            "date": "2026-08-01",
            "events": [],
        }

        result = answer_calendar_query("What is on my calendar two weeks from now?")

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_list_events")
        mock_get_events_for_day.assert_called_once_with(date(2026, 8, 1))

    @patch("app.commands.calendar.service.parse_calendar_action")
    @patch("app.commands.calendar.service.get_events_between_dates")
    def test_how_many_meetings_this_month(
        self,
        mock_get_events_between_dates,
        mock_parse_action,
    ):
        mock_parse_action.return_value = {
            "action": "count_events_between",
            "date": None,
            "start_date": "2026-07-01",
            "end_date": "2026-08-01",
            "period_label": "July 2026",
            "reason": "User asked how many meetings are this month.",
        }
        mock_get_events_between_dates.return_value = {
            "start_date": "2026-07-01",
            "end_date": "2026-08-01",
            "events": [
                {"title": "Demo", "start": "1:00 PM", "end": "1:30 PM"},
                {"title": "Planning", "start": "3:00 PM", "end": "4:00 PM"},
            ],
        }

        result = answer_calendar_query("How many meetings do I have this month?")

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_count_events")
        self.assertEqual(result["answer"], "You have 2 meetings in July 2026.")
        self.assertEqual(result["data"]["count"], 2)
        mock_get_events_between_dates.assert_called_once_with(
            date(2026, 7, 1),
            date(2026, 8, 1),
        )

    def test_this_month_is_parsed_without_llm(self):
        action = _parse_common_calendar_action(
            "How many meetings do I have this month?",
            today=date(2026, 7, 18),
        )

        self.assertEqual(action["action"], "count_events_between")
        self.assertEqual(action["start_date"], "2026-07-01")
        self.assertEqual(action["end_date"], "2026-08-01")
        self.assertEqual(action["period_label"], "July 2026")

    def test_create_meeting_with_missing_time_asks_followup(self):
        result = answer_calendar_query(
            "Create a meeting with Alex tomorrow",
            sender_id="demo-user",
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_create_event_pending")
        self.assertIn("What time", result["answer"])
        self.assertEqual(result["data"]["missing_fields"], ["start_time"])

    def test_create_meeting_followup_time_asks_for_confirmation(self):
        answer_calendar_query(
            "Create a meeting with Alex tomorrow",
            sender_id="demo-user",
        )

        result = answer_calendar_query("3pm", sender_id="demo-user")

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_create_event_confirmation")
        self.assertIn("Reply yes", result["answer"])
        self.assertTrue(result["data"]["awaiting_confirmation"])

    @patch("app.commands.calendar.service.create_event")
    def test_create_meeting_confirmation_creates_event(self, mock_create_event):
        mock_create_event.return_value = {
            "id": "event-123",
            "title": "Demo Prep",
            "start": "3:00 PM",
            "end": "3:30 PM",
            "all_day": False,
            "html_link": "https://calendar.example/event-123",
        }
        first = answer_calendar_query(
            "Create a meeting called Demo Prep tomorrow at 3pm",
            sender_id="demo-user",
        )

        result = answer_calendar_query("yes", sender_id="demo-user")

        self.assertEqual(first["intent"], "calendar_create_event_confirmation")
        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_create_event")
        self.assertIn("Created Demo Prep", result["answer"])
        mock_create_event.assert_called_once()

    @patch("app.commands.calendar.service.create_event")
    def test_create_meeting_no_cancels_without_write(self, mock_create_event):
        answer_calendar_query(
            "Create a meeting called Demo Prep tomorrow at 3pm",
            sender_id="demo-user",
        )

        result = answer_calendar_query("no", sender_id="demo-user")

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_create_event_cancelled")
        mock_create_event.assert_not_called()

    def test_create_event_from_extracted_poster_context(self):
        result = answer_calendar_query(
            "\n\n".join(
                [
                    "User asked: add this event to my calendar",
                    "Attached image appears to be an event poster.",
                    "Extracted event fields:",
                    "Title: Summer Networking Night",
                    "Date: 2026-07-24",
                    "Start time: 18:00",
                    "End time: unknown",
                    "Duration minutes: unknown",
                    "Location: Toronto Reference Library",
                    "Confidence: medium",
                ]
            ),
            sender_id="poster-user",
        )

        self.assertTrue(result["ok"])
        self.assertEqual(result["intent"], "calendar_create_event_confirmation")
        self.assertEqual(result["data"]["draft"]["title"], "Summer Networking Night")
        self.assertEqual(result["data"]["draft"]["date"], "2026-07-24")
        self.assertEqual(result["data"]["draft"]["start_time"], "18:00")
        self.assertEqual(
            result["data"]["draft"]["location"],
            "Toronto Reference Library",
        )

    @patch("app.commands.calendar.service.parse_calendar_action")
    def test_unsupported_calendar_query(self, mock_parse_action):
        mock_parse_action.return_value = {
            "action": "unsupported",
            "date": None,
            "reason": "Not a supported calendar lookup.",
        }

        with self.assertRaises(CalendarUnsupportedQuery):
            answer_calendar_query("What color is my calendar?")


if __name__ == "__main__":
    unittest.main()

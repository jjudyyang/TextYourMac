import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock

os.environ.setdefault("SERVER_HOST", "127.0.0.1")
os.environ.setdefault("SERVER_PORT", "8003")
os.environ.setdefault("IMESSAGE_BRIDGE_HOST", "127.0.0.1")
os.environ.setdefault("IMESSAGE_BRIDGE_PORT", "8100")

from app.imessage.server import (
    BridgeConfig,
    IMessagesPoller,
    IncomingMessage,
    _make_message_handler,
    _recent_outbound_messages,
    _record_outbound_text,
    digits_only,
    app,
)


class IMessageServerTest(unittest.TestCase):
    def tearDown(self):
        _recent_outbound_messages.clear()

    def test_digits_only_normalizes_phone_number(self):
        self.assertEqual(digits_only("+1 (587) 429-2424"), "15874292424")

    def test_contact_filter_matches_normalized_handle_digits(self):
        poller = object.__new__(IMessagesPoller)
        poller.contact_name = "15874292424"

        clause, params = poller._contact_filter_clause()

        self.assertIn("REPLACE", clause)
        self.assertEqual(params[-1], "15874292424")

    def test_sender_filter_excludes_from_me_by_default(self):
        poller = object.__new__(IMessagesPoller)
        poller.include_from_me = False

        self.assertIn("message.is_from_me = 0", poller._sender_filter_clause())

    def test_sender_filter_can_include_self_messages(self):
        poller = object.__new__(IMessagesPoller)
        poller.include_from_me = True

        self.assertEqual(poller._sender_filter_clause(), "")

    def test_handler_ignores_recent_textyourmac_reply_echo_from_me(self):
        _record_outbound_text("Your next event is Demo at 1:00 PM.")
        client = Mock()
        handler = _make_message_handler(_bridge_config(), client)

        handler(
            _message(
                text="Your next event is Demo at 1:00 PM.",
                is_from_me=True,
            )
        )

        client.deliver_message.assert_not_called()

    def test_handler_ignores_recent_textyourmac_reply_mirrored_as_incoming(self):
        _record_outbound_text("I do not know how to do that yet.")
        client = Mock()
        handler = _make_message_handler(_bridge_config(), client)

        handler(
            _message(
                text="I do not know how to do that yet.",
                is_from_me=False,
            )
        )

        client.deliver_message.assert_not_called()

    def test_handler_processes_self_message_not_sent_by_bridge(self):
        client = Mock()
        handler = _make_message_handler(_bridge_config(), client)

        handler(
            _message(
                text="How many meetings do I have tomorrow?",
                is_from_me=True,
            )
        )

        client.deliver_message.assert_called_once()

    def test_handler_processes_attachment_only_message(self):
        client = Mock()
        handler = _make_message_handler(_bridge_config(), client)

        handler(
            _message(
                text="",
                attachments=[
                    {
                        "path": "/tmp/poster.jpg",
                        "mime_type": "image/jpeg",
                    }
                ],
            )
        )

        client.deliver_message.assert_called_once()
        payload = client.deliver_message.call_args.args[0]
        self.assertEqual(payload["text"], "")
        self.assertEqual(payload["attachments"][0]["path"], "/tmp/poster.jpg")

    def test_health_reports_messages_db_state(self):
        with app.test_client() as client:
            response = client.get("/health")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIn(payload["status"], {"ok", "degraded"})
        self.assertIn("messages_db", payload)
        self.assertIn("accessible", payload["messages_db"])


def _bridge_config() -> BridgeConfig:
    return BridgeConfig(
        backend_base_url="http://127.0.0.1:8003",
        contact_filter="15874292424",
        poll_interval=5.0,
        include_from_me=True,
        listen_host="127.0.0.1",
        listen_port=8100,
        log_level="INFO",
    )


def _message(
    text: str,
    is_from_me: bool = False,
    attachments: list[dict] | None = None,
) -> IncomingMessage:
    return IncomingMessage(
        rowid=123,
        text=text,
        received_at=datetime.now(timezone.utc),
        display_name="judy",
        phone_number="15874292424",
        conversation="judy",
        is_group=False,
        is_from_me=is_from_me,
        attachments=attachments or [],
    )


if __name__ == "__main__":
    unittest.main()

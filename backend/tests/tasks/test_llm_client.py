import os
import unittest
from unittest.mock import Mock, patch

from app.tasks.llm_client import (
    DEFAULT_CHAT_MAX_OUTPUT_TOKENS,
    DEFAULT_MEDIA_MAX_OUTPUT_TOKENS,
    LLMParseError,
    _extract_output_text,
    create_multimodal_text_response,
    create_text_response,
)


class _FakeResponse:
    output_text = "Done."


class LlmClientTest(unittest.TestCase):
    def test_chat_response_uses_high_default_token_budget(self):
        with (
            patch.dict(os.environ, {"OPENAI_CHAT_MODEL": "gpt-5-mini"}, clear=True),
            patch("app.tasks.llm_client._openai_client") as mock_openai_client,
        ):
            mock_client = Mock()
            mock_client.responses.create.return_value = _FakeResponse()
            mock_openai_client.return_value = mock_client

            result = create_text_response(
                instructions="Answer briefly.",
                user_text="hello",
            )

        self.assertEqual(result, "Done.")
        kwargs = mock_client.responses.create.call_args.kwargs
        self.assertEqual(kwargs["max_output_tokens"], DEFAULT_CHAT_MAX_OUTPUT_TOKENS)
        self.assertEqual(kwargs["reasoning"], {"effort": "low"})
        self.assertNotIn("tools", kwargs)

    def test_chat_response_allows_env_token_and_reasoning_overrides(self):
        with (
            patch.dict(
                os.environ,
                {
                    "OPENAI_CHAT_MODEL": "gpt-5-mini",
                    "OPENAI_CHAT_MAX_OUTPUT_TOKENS": "30000",
                    "OPENAI_CHAT_REASONING_EFFORT": "minimal",
                },
                clear=True,
            ),
            patch("app.tasks.llm_client._openai_client") as mock_openai_client,
        ):
            mock_client = Mock()
            mock_client.responses.create.return_value = _FakeResponse()
            mock_openai_client.return_value = mock_client

            create_text_response(
                instructions="Answer briefly.",
                user_text="hello",
            )

        kwargs = mock_client.responses.create.call_args.kwargs
        self.assertEqual(kwargs["max_output_tokens"], 30000)
        self.assertEqual(kwargs["reasoning"], {"effort": "minimal"})

    def test_chat_response_can_require_web_search(self):
        with (
            patch.dict(os.environ, {"OPENAI_CHAT_MODEL": "gpt-5-mini"}, clear=True),
            patch("app.tasks.llm_client._openai_client") as mock_openai_client,
        ):
            mock_client = Mock()
            mock_client.responses.create.return_value = _FakeResponse()
            mock_openai_client.return_value = mock_client

            create_text_response(
                instructions="Answer briefly.",
                user_text="weather today",
                use_web_search=True,
                force_web_search=True,
            )

        kwargs = mock_client.responses.create.call_args.kwargs
        self.assertEqual(kwargs["tool_choice"], "required")
        self.assertEqual(
            kwargs["tools"],
            [{"type": "web_search", "search_context_size": "low"}],
        )

    def test_multimodal_text_response_sends_image_input(self):
        with (
            patch.dict(os.environ, {"OPENAI_MEDIA_MODEL": "gpt-5-mini"}, clear=True),
            patch("app.tasks.llm_client._openai_client") as mock_openai_client,
        ):
            mock_client = Mock()
            mock_client.responses.create.return_value = _FakeResponse()
            mock_openai_client.return_value = mock_client

            result = create_multimodal_text_response(
                instructions="Answer from the image.",
                user_text="what book is this?",
                image_urls=["data:image/png;base64,abc"],
            )

        self.assertEqual(result, "Done.")
        kwargs = mock_client.responses.create.call_args.kwargs
        self.assertEqual(kwargs["max_output_tokens"], DEFAULT_MEDIA_MAX_OUTPUT_TOKENS)
        content = kwargs["input"][0]["content"]
        self.assertEqual(content[0], {"type": "input_text", "text": "what book is this?"})
        self.assertEqual(
            content[1],
            {
                "type": "input_image",
                "image_url": "data:image/png;base64,abc",
                "detail": "auto",
            },
        )

    def test_chat_response_can_use_code_and_file_search_tools(self):
        with (
            patch.dict(
                os.environ,
                {
                    "OPENAI_CHAT_MODEL": "gpt-5-mini",
                    "OPENAI_FILE_SEARCH_VECTOR_STORE_IDS": "vs_one, vs_two",
                },
                clear=True,
            ),
            patch("app.tasks.llm_client._openai_client") as mock_openai_client,
        ):
            mock_client = Mock()
            mock_client.responses.create.return_value = _FakeResponse()
            mock_openai_client.return_value = mock_client

            create_text_response(
                instructions="Answer briefly.",
                user_text="calculate this from my docs",
                use_code_interpreter=True,
                use_file_search=True,
            )

        kwargs = mock_client.responses.create.call_args.kwargs
        self.assertEqual(kwargs["tool_choice"], "auto")
        self.assertEqual(
            kwargs["tools"],
            [
                {
                    "type": "code_interpreter",
                    "container": {"type": "auto", "memory_limit": "1g"},
                },
                {
                    "type": "file_search",
                    "vector_store_ids": ["vs_one", "vs_two"],
                    "max_num_results": 3,
                },
            ],
        )

    def test_extract_output_text_accepts_text_content_items(self):
        text = _extract_output_text(
            {
                "output": [
                    {
                        "content": [
                            {
                                "type": "text",
                                "text": "Visible answer.",
                            }
                        ]
                    }
                ]
            }
        )

        self.assertEqual(text, "Visible answer.")

    def test_extract_output_text_explains_incomplete_token_budget(self):
        with self.assertRaisesRegex(LLMParseError, "max_output_tokens"):
            _extract_output_text(
                {
                    "status": "incomplete",
                    "incomplete_details": {"reason": "max_output_tokens"},
                    "output": [{"type": "reasoning", "content": []}],
                }
            )


if __name__ == "__main__":
    unittest.main()

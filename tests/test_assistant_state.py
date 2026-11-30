import json
import unittest
from datetime import date
from unittest.mock import patch

from src.t5_assistant import parse_request, process_request


class AssistantStateTests(unittest.TestCase):
    @patch("src.t5_assistant.chat")
    def test_fallback_parses_number_words_and_yearless_future_date(self, chat):
        chat.side_effect = RuntimeError("Missing API key for groq")

        parsed = parse_request(
            "Cheapest hotel in Seattle for two nights from 14 December, "
            "two adults, under $150 a night.",
            {},
            today=date(2026, 11, 30),
            persist=False,
        )

        self.assertEqual(parsed["check_in"], "2026-12-14")
        self.assertEqual(parsed["nights"], 2)
        self.assertEqual(parsed["guests"], 2)
        self.assertEqual(parsed["max_price_per_night"], 150)
        self.assertIsNone(parsed.get("month"))

    @patch("src.t5_assistant.chat")
    def test_fallback_resolves_next_friday_and_typo_city(self, chat):
        chat.side_effect = RuntimeError("Missing API key for groq")

        parsed = parse_request(
            "hotels in seattel next Friday for 2 nights",
            {},
            today=date(2026, 11, 30),
            persist=False,
        )

        self.assertEqual(parsed["city"], "Seattle")
        self.assertEqual(parsed["check_in"], "2026-12-04")
        self.assertEqual(parsed["nights"], 2)

    @patch("src.t5_assistant.chat")
    def test_declined_request_does_not_merge_fields(self, chat):
        chat.return_value = json.dumps({
            "city": "Miami",
            "check_in": "2026-12-14",
            "nights": 2,
            "guests": 2,
            "max_price_per_night": 180,
            "month": None,
            "preferences": "safest",
            "intent": "hotels",
        })
        state = {
            "city": "Seattle",
            "intent": "hotels",
            "preferences": "quiet",
        }
        original_state = dict(state)

        result = process_request(
            "What's the safest hotel in Miami?",
            state=state,
            today=date(2026, 11, 30),
        )

        self.assertIn("Seattle travel requests only", result["answer"])
        self.assertEqual(state, original_state)

    @patch("src.t5_assistant.chat")
    def test_safety_superlative_is_not_saved_as_a_preference(self, chat):
        chat.return_value = json.dumps({
            "city": "Seattle",
            "check_in": None,
            "nights": None,
            "guests": None,
            "max_price_per_night": None,
            "month": None,
            "preferences": "safest",
            "intent": "hotels",
        })
        state = {
            "city": "Seattle",
            "intent": "hotels",
            "preferences": "quiet",
        }

        process_request(
            "Find the safest hotel in Seattle.",
            state=state,
            today=date(2026, 11, 30),
        )

        self.assertIsNone(state["preferences"])


if __name__ == "__main__":
    unittest.main()

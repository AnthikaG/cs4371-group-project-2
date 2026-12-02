import json
import unittest
from datetime import date
from unittest.mock import patch

from src.t5_assistant import parse_request, process_request


class AssistantStateTests(unittest.TestCase):
    def test_parser_prompt_definitions_cover_the_five_examples(self):
        examples = (
            (
                "I'm visiting Seattle in July. Which areas had the most reported incidents that month?",
                {
                    "city": None,
                    "check_in": None,
                    "nights": None,
                    "guests": None,
                    "max_price_per_night": None,
                    "month": 7,
                    "preferences": None,
                    "intent": "outlook",
                },
                "outlook",
                7,
                None,
            ),
            (
                "Find me a hotel near Pike Place Market for three nights from 2027-01-08 for 2 guests under $200 and show cheaper ones nearby.",
                {
                    "city": None,
                    "check_in": "2027-01-08",
                    "nights": 3,
                    "guests": 2,
                    "max_price_per_night": 200,
                    "month": None,
                    "preferences": "Pike Place Market",
                    "intent": "nearby",
                },
                "nearby",
                None,
                "Pike Place Market",
            ),
            (
                "Compare Booking.com and Agoda prices for the cheapest three hotels in Seattle from 2026-12-20 for 1 night, 1 guest, under $200.",
                {
                    "city": "Seattle",
                    "check_in": "2026-12-20",
                    "nights": 1,
                    "guests": 1,
                    "max_price_per_night": 200,
                    "month": None,
                    "preferences": "compare booking sites",
                    "intent": "hotels",
                },
                "hotels",
                None,
                "compare booking sites",
            ),
            (
                "Which neighbourhoods saw incidents rise the most in December?",
                {
                    "city": None,
                    "check_in": None,
                    "nights": None,
                    "guests": None,
                    "max_price_per_night": None,
                    "month": 12,
                    "preferences": None,
                    "intent": "outlook",
                },
                "outlook",
                12,
                None,
            ),
            (
                "What's the weather in Seattle in July?",
                {
                    "city": "Seattle",
                    "check_in": None,
                    "nights": None,
                    "guests": None,
                    "max_price_per_night": None,
                    "month": 7,
                    "preferences": None,
                    "intent": "places",
                },
                "other",
                7,
                None,
            ),
        )

        for request, llm_result, expected_intent, expected_month, expected_preferences in examples:
            with self.subTest(request=request):
                with patch(
                    "src.t5_assistant.chat",
                    return_value=json.dumps(llm_result),
                ) as chat:
                    result = parse_request(
                        request,
                        {},
                        today=date(2026, 11, 30),
                        persist=False,
                    )

                self.assertEqual(result["intent"], expected_intent)
                self.assertEqual(result.get("month"), expected_month)
                self.assertEqual(result.get("preferences"), expected_preferences)
                if expected_intent != "other":
                    self.assertEqual(result["city"], "Seattle")
                system = chat.call_args.args[0]
                self.assertIn("Set month from the request.", system)
                self.assertIn('preferences "Pike Place Market"', system)
                self.assertIn('"compare booking sites"', system)

    @patch("src.t5_assistant.chat")
    def test_unsupported_request_guard_declines_without_changing_state(self, chat):
        chat.return_value = json.dumps({
            "city": "Seattle",
            "check_in": None,
            "nights": None,
            "guests": None,
            "max_price_per_night": None,
            "month": 7,
            "preferences": None,
            "intent": "places",
        })
        state = {
            "city": "Seattle",
            "intent": "hotels",
            "check_in": "2026-12-14",
            "nights": 2,
            "guests": 2,
            "max_price_per_night": 150,
        }
        original_state = dict(state)

        result = process_request(
            "What's the weather in Seattle in July?",
            state=state,
            today=date(2026, 11, 30),
        )

        self.assertIn("Sorry", result["answer"])
        self.assertEqual(state, original_state)

        parse_request(
            "What's the weather in Seattle in July?",
            state=state,
            today=date(2026, 11, 30),
            persist=True,
        )
        self.assertEqual(state, original_state)

    @patch("src.t5_assistant.chat")
    def test_temperature_is_allowed_only_for_best_months(self, chat):
        best_months_json = json.dumps({
            "city": None,
            "check_in": None,
            "nights": None,
            "guests": None,
            "max_price_per_night": None,
            "month": None,
            "preferences": None,
            "intent": "best_months",
        })
        chat.return_value = best_months_json

        result = parse_request(
            "Which month has the best temperature for visiting Seattle?",
            {},
            today=date(2026, 11, 30),
            persist=False,
        )
        self.assertEqual(result["intent"], "best_months")

        chat.return_value = best_months_json
        forecast_result = parse_request(
            "What's the temperature forecast in Seattle?",
            {},
            today=date(2026, 11, 30),
            persist=False,
        )
        self.assertEqual(forecast_result["intent"], "other")

    @patch("src.t5_assistant.chat")
    def test_explicit_cities_and_relative_check_in_override_llm_values(self, chat):
        parsed_hotels = {
            "city": "Seattle",
            "check_in": "2026-12-06",
            "nights": 2,
            "guests": None,
            "max_price_per_night": None,
            "month": None,
            "preferences": None,
            "intent": "hotels",
        }
        cases = (
            (
                "What's the safest hotel in Miami?",
                {**parsed_hotels, "city": None},
                "Miami",
                "other",
                "2026-12-06",
            ),
            (
                "Hotel in New York for 2 nights from 2026-12-14.",
                parsed_hotels,
                "New York",
                "other",
                "2026-12-14",
            ),
            (
                "Cheapest hotel next Friday for 2 nights.",
                parsed_hotels,
                "Seattle",
                "hotels",
                "2026-12-04",
            ),
        )

        for request, llm_result, expected_city, expected_intent, expected_date in cases:
            with self.subTest(request=request):
                chat.return_value = json.dumps(llm_result)
                result = parse_request(
                    request,
                    {},
                    today=date(2026, 11, 30),
                    persist=False,
                )
                self.assertEqual(result["city"], expected_city)
                self.assertEqual(result["intent"], expected_intent)
                self.assertEqual(result.get("check_in"), expected_date)

    @patch("src.t5_assistant.chat")
    def test_month_only_followups_keep_the_previous_intent(self, chat):
        cases = (
            ("In July, please.", "places", 7),
            ("December.", "outlook", 12),
        )
        for request, intent, month in cases:
            with self.subTest(request=request):
                chat.return_value = json.dumps({
                    "city": "Seattle",
                    "check_in": None,
                    "nights": None,
                    "guests": None,
                    "max_price_per_night": None,
                    "month": month,
                    "preferences": None,
                    "intent": "best_months",
                })
                result = parse_request(
                    request,
                    {"city": "Seattle", "intent": intent},
                    today=date(2026, 11, 30),
                    persist=False,
                )
                self.assertEqual(result["intent"], intent)
                self.assertEqual(result["month"], month)

    @patch("src.t5_assistant.chat")
    def test_missing_api_key_is_not_swallowed_by_parser(self, chat):
        chat.side_effect = RuntimeError("Missing API key for groq")

        with self.assertRaisesRegex(RuntimeError, "Missing API key"):
            parse_request("Find Seattle hotels.", {}, persist=False)
        chat.assert_called_once()
        self.assertEqual(chat.call_args.kwargs["max_tokens"], 600)

    @patch("src.t5_assistant.chat")
    def test_invalid_json_retries_with_correction_then_raises(self, chat):
        chat.return_value = "not JSON"

        with self.assertRaisesRegex(ValueError, "invalid request JSON"):
            parse_request("Find Seattle hotels.", {}, persist=False)

        self.assertEqual(chat.call_count, 2)
        self.assertNotEqual(
            chat.call_args_list[0].args[1],
            chat.call_args_list[1].args[1],
        )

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

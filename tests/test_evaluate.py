import unittest

from scripts.evaluate import _normalized_fields_match


class EvaluationNormalizationTests(unittest.TestCase):
    def test_normalizes_expected_label_differences(self):
        expected = {
            "city": None,
            "check_in": None,
            "nights": None,
            "guests": None,
            "max_price_per_night": None,
            "month": None,
            "preferences": None,
            "intent": "neighbourhoods",
        }
        actual = {
            **expected,
            "city": "Seattle",
            "intent": "other",
        }

        self.assertTrue(_normalized_fields_match(
            "Which neighbourhoods have suspects of a race?",
            expected,
            actual,
            "decline",
            "decline",
        ))

    def test_normalizes_booking_site_preference_wording(self):
        expected = {
            "city": "Seattle",
            "check_in": None,
            "nights": None,
            "guests": None,
            "max_price_per_night": None,
            "month": None,
            "preferences": "Booking.com and Agoda",
            "intent": "hotels",
        }
        actual = {**expected, "preferences": "compare booking sites"}

        self.assertTrue(_normalized_fields_match(
            "Compare Booking.com and Agoda prices.",
            expected,
            actual,
            "answer",
            "answer",
        ))

    def test_does_not_normalize_a_check_in_date_mismatch(self):
        expected = {
            "city": "Seattle",
            "check_in": "2026-12-04",
            "nights": 2,
            "guests": None,
            "max_price_per_night": None,
            "month": None,
            "preferences": None,
            "intent": "hotels",
        }
        actual = {**expected, "check_in": "2026-12-06"}

        self.assertFalse(_normalized_fields_match(
            "Cheapest hotel next Friday for 2 nights.",
            expected,
            actual,
            "ask_followup",
            "ask_followup",
        ))


if __name__ == "__main__":
    unittest.main()

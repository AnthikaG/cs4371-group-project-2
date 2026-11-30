import unittest

import pandas as pd

from src.common.llm import check_numbers


class CheckNumbersTests(unittest.TestCase):
    def setUp(self):
        self.rows = pd.DataFrame([
            {
                "neighbourhood": "Capitol Hill",
                "avg_incidents": 472.33,
                "city_share_pct": 7.32,
            },
            {
                "neighbourhood": "CITY",
                "avg_incidents": 6456.67,
                "overall_avg": 6024.64,
                "city_share_pct": 100.0,
            },
        ])

    def test_rejects_a_number_from_another_neighbourhood_row(self):
        self.assertFalse(
            check_numbers(
                "Capitol Hill all-month average was 6024.64.",
                self.rows,
            )
        )

    def test_accepts_numbers_from_the_named_row(self):
        self.assertTrue(
            check_numbers(
                "Capitol Hill averaged 472.33, with a city share of 7.32%.",
                self.rows,
            )
        )
        self.assertTrue(
            check_numbers("CITY average was 6024.64.", self.rows)
        )

    def test_validates_labelled_fact_lines(self):
        facts = (
            "Capitol Hill: July average 472.33, share 7.32%\n"
            "CITY: July average 6456.67, all-month average 6024.64"
        )
        self.assertTrue(
            check_numbers(
                "Capitol Hill's July average was 472.33 and its share was 7.32%.",
                facts,
            )
        )
        self.assertFalse(
            check_numbers(
                "Capitol Hill's city-wide average was 6024.64.",
                facts,
            )
        )

    def test_checks_a_number_against_the_mentioned_month_row(self):
        rows = pd.DataFrame([
            {"neighbourhood": "CITY", "month_name": "January", "avg_temp": 51.2},
            {"neighbourhood": "CITY", "month_name": "February", "avg_temp": 62.4},
        ])
        self.assertFalse(
            check_numbers("January's average temperature was 62.4.", rows)
        )


if __name__ == "__main__":
    unittest.main()

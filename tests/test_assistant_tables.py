import unittest
from datetime import date
from io import StringIO
from unittest.mock import patch

import pandas as pd

from src.t5_assistant import (
    BEST_MONTHS_SYSTEM_PROMPT,
    DEFAULT_SUMMARY_SYSTEM_PROMPT,
    HOTELS_SYSTEM_PROMPT,
    NEIGHBOURHOODS_SYSTEM_PROMPT,
    NEARBY_SYSTEM_PROMPT,
    OUTLOOK_SYSTEM_PROMPT,
    PLACES_SYSTEM_PROMPT,
    SUMMARY_COMMON_RULES,
    process_request,
)


def _parsed(intent, **overrides):
    parsed = {
        "city": "Seattle",
        "check_in": "2026-12-14",
        "nights": 2,
        "guests": 2,
        "max_price_per_night": 105,
        "month": 7,
        "preferences": None,
        "intent": intent,
    }
    parsed.update(overrides)
    return parsed


class AssistantTableTests(unittest.TestCase):
    def test_declines_are_marked_for_the_ui(self):
        with patch(
            "src.t5_assistant.parse_request",
            return_value=_parsed("hotels", city="Miami"),
        ):
            result = process_request(
                "What's the safest hotel in Miami?",
                today=date(2026, 11, 30),
            )

        self.assertTrue(result["declined"])
        self.assertFalse(result["tables"])

    def test_hotel_service_notices_are_exposed_for_the_ui(self):
        notices = ["Xotelo unavailable. Using matching cached prices."]
        with (
            patch("src.t5_assistant.parse_request", return_value=_parsed("hotels")),
            patch(
                "src.t5_assistant.search_hotels",
                return_value={"hotels": [], "notices": notices},
            ),
            patch("src.t5_assistant._narrate", return_value="Hotel summary"),
        ):
            result = process_request(
                "Find Seattle hotels for two nights under $105.",
                today=date(2026, 11, 30),
            )

        self.assertEqual(result["notices"], notices)

    def test_hotels_are_budget_filtered_capped_and_projected(self):
        hotels = []
        for index in range(7):
            hotels.append({
                "hotel_key": f"hotel-{index}",
                "name": f"Hotel {index}",
                "neighbourhood": "DOWNTOWN COMMERCIAL",
                "price_per_night": 100 + index,
                "total": (100 + index) * 2,
                "cheapest_site": "Example",
                "retrieved_at": "2026-11-30T18:00:00+00:00",
                "cache_age_seconds": 1800 * (index + 1),
                "price_status": "live" if index == 1 else "cached",
                "live": index == 1,
                "provider_timestamp": "not for the summary table",
            })
        hotels.append({
            "hotel_key": "unpriced-hotel",
            "name": "Unpriced Hotel",
            "neighbourhood": "BELLTOWN",
            "price_per_night": None,
            "retrieved_at": None,
            "provider_timestamp": None,
            "live": None,
            "cache_age_seconds": None,
        })

        with (
            patch("src.t5_assistant.parse_request", return_value=_parsed("hotels")),
            patch(
                "src.t5_assistant.search_hotels",
                return_value={"hotels": hotels},
            ),
            patch("src.t5_assistant._narrate", return_value="Hotel summary") as narrate,
        ):
            result = process_request(
                "Find Seattle hotels for 2 nights under $105.",
                today=date(2026, 11, 30),
            )

        ui_table = pd.read_csv(StringIO(result["tables"]["hotels"]))
        self.assertEqual(len(ui_table), 7)
        self.assertTrue(ui_table["price_per_night"].notna().all())
        for column in (
            "hotel_key",
            "retrieved_at",
            "provider_timestamp",
            "live",
            "cache_age_seconds",
        ):
            self.assertIn(column, ui_table.columns)

        user_text = narrate.call_args.kwargs["user_text"]
        self.assertEqual(user_text.count("Prices retrieved about"), 1)
        self.assertIn("Prices retrieved about 2.5 hours ago.", user_text)
        self.assertIn("Stay length: 2 nights.", user_text)
        sent_csv = user_text.split("Hotel options:\n", 1)[1]
        llm_table = pd.read_csv(StringIO(sent_csv))
        self.assertEqual(list(llm_table.columns), [
            "name",
            "neighbourhood",
            "price_per_night",
            "total",
            "cheapest_site",
            "source_kind",
        ])
        self.assertEqual(llm_table["name"].tolist(), [
            "Hotel 0",
            "Hotel 1",
            "Hotel 2",
            "Hotel 3",
            "Hotel 4",
        ])
        self.assertTrue(llm_table["price_per_night"].le(105).all())
        self.assertEqual(llm_table.loc[1, "source_kind"], "live")
        self.assertNotIn("2026-11-30T18:00:00", user_text)
        self.assertIs(narrate.call_args.kwargs["system"], HOTELS_SYSTEM_PROMPT)
        self.assertIn("retrieved about H hours ago", HOTELS_SYSTEM_PROMPT)
        self.assertIn("Do not include timestamps", HOTELS_SYSTEM_PROMPT)
        self.assertIn("$TOTAL total for N nights", HOTELS_SYSTEM_PROMPT)
        self.assertIn("source status", HOTELS_SYSTEM_PROMPT)

    def test_places_tables_include_snapshot_dates_and_prompt(self):
        places = pd.DataFrame([{
            "name": "Example Attraction",
            "neighbourhood": "DOWNTOWN COMMERCIAL",
            "has_wikipedia": True,
            "avg_incidents": 10.0,
            "hotels_within_1km": 2,
            "cheapest_nearby_hotel": "Example Hotel",
            "cheapest_nearby_price": 99.0,
            "hotel_price_retrieved_at": "2026-11-30T18:00:00+00:00",
            "hotel_check_in": "2026-12-14",
            "hotel_check_out": "2026-12-16",
            "month": "July",
        }])
        neighbourhoods = pd.DataFrame([{
            "neighbourhood": "DOWNTOWN COMMERCIAL",
            "attraction_count": 3,
            "avg_incidents": 10.0,
            "hotels_within_budget": 2,
            "median_nightly_price": 99.0,
            "budget": 200,
            "hotel_prices_latest_retrieval": "2026-11-30T18:00:00+00:00",
            "hotel_price_max_age_seconds": 60,
            "hotel_price_status": "cached",
            "hotel_check_in": "2026-12-14",
            "hotel_check_out": "2026-12-16",
            "month": "July",
        }])

        with (
            patch("src.t5_assistant.parse_request", return_value=_parsed("places")),
            patch("src.t5_assistant.attractions", return_value=places),
            patch("src.t5_assistant.best_neighbourhoods", return_value=neighbourhoods),
            patch("src.t5_assistant._narrate", return_value="Places summary") as narrate,
        ):
            result = process_request(
                "What places should I visit in Seattle in July?",
                today=date(2026, 11, 30),
            )

        for table_name in ("places", "neighbourhoods"):
            table = pd.read_csv(StringIO(result["tables"][table_name]))
            self.assertEqual(table.loc[0, "snapshot_check_in"], "2026-12-14")
            self.assertEqual(table.loc[0, "snapshot_check_out"], "2026-12-16")
        self.assertIn("snapshot_check_in", result["tables"]["places"])
        self.assertIn("snapshot_check_out", result["tables"]["neighbourhoods"])
        self.assertIs(narrate.call_args.kwargs["system"], PLACES_SYSTEM_PROMPT)
        self.assertIn("cached snapshot", PLACES_SYSTEM_PROMPT)
        self.assertIn("check-in date to the supplied check-out date", PLACES_SYSTEM_PROMPT)

    def test_outlook_prompt_requires_each_group_and_metric(self):
        self.assertIn("copy every name exactly as given", OUTLOOK_SYSTEM_PROMPT)
        self.assertIn(
            "The most reported incidents in MONTH were in A (x on average), "
            "B (y) and C (z).",
            OUTLOOK_SYSTEM_PROMPT,
        )
        self.assertIn(
            "The largest seasonal increases were in D (ratio r times its "
            "yearly average), E (ratio s times its yearly average) and F "
            "(ratio t times its yearly average).",
            OUTLOOK_SYSTEM_PROMPT,
        )
        self.assertIn(
            "The fewest reported incidents were in G (a on average), H (b) "
            "and I (c).",
            OUTLOOK_SYSTEM_PROMPT,
        )
        self.assertIn("never call a ratio incidents", OUTLOOK_SYSTEM_PROMPT)
        self.assertIn("supplied monthly averages", OUTLOOK_SYSTEM_PROMPT)

    def test_summary_prompts_require_plain_sentences_without_field_names(self):
        prompts = (
            SUMMARY_COMMON_RULES,
            HOTELS_SYSTEM_PROMPT,
            OUTLOOK_SYSTEM_PROMPT,
            PLACES_SYSTEM_PROMPT,
            BEST_MONTHS_SYSTEM_PROMPT,
            NEARBY_SYSTEM_PROMPT,
            NEIGHBOURHOODS_SYSTEM_PROMPT,
            DEFAULT_SUMMARY_SYSTEM_PROMPT,
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt[:30]):
                self.assertIn("two to five short sentences", prompt)
                self.assertIn("plain English", prompt)
                self.assertIn("Never output field names", prompt)
        for field_name in ("avg_temp_f", "has_wikipedia", "hotels_within_1km"):
            self.assertTrue(all(field_name not in prompt for prompt in prompts))

    def test_best_month_prompt_limits_output_to_three_abbreviated_months(self):
        self.assertIn("exactly two sentences", BEST_MONTHS_SYSTEM_PROMPT)
        self.assertIn("three-letter month names", BEST_MONTHS_SYSTEM_PROMPT)
        self.assertIn("Do not name any other months", BEST_MONTHS_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()

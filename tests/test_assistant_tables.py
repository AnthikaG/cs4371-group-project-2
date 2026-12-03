import json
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
    parse_request,
    process_request,
)
from src.t4_hotels import search_flexible_hotels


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
    def test_flexible_december_query_uses_person_prices_without_a_date_followup(self):
        quote = {
            "hotel_key": "hotel-one", "name": "First Hotel", "neighbourhood": "BELLTOWN",
            "check_in": "2026-12-17", "check_out": "2026-12-19", "nights": 2, "guests": 2,
            "price_per_night": 74, "total": 148, "cheapest_site": "Example",
            "price_status": "cached", "retrieved_at": "2026-12-01T18:00:00+00:00",
            "cache_age_seconds": 3600, "live": False,
        }
        with (
            patch("src.t5_assistant.chat", return_value=json.dumps({
                "intent": "hotels", "month": 12, "max_price_per_night": 50,
            })),
            patch("src.t4_hotels.cached_xotelo_stays", return_value=[(date(2026, 12, 17), 2, 2)]),
            patch("src.t4_hotels.search_hotels", return_value={
                "hotels": [quote, {**quote, "hotel_key": "at-limit", "price_per_night": 100, "total": 200}],
                "notices": [],
            }) as search,
        ):
            result = process_request(
                "are there any hotels avaibale in december for under 50$ of any date per person",
                today=date(2026, 12, 2),
            )

        self.assertEqual(result["behavior"], "answer")
        search.assert_called_once()
        self.assertEqual(search.call_args.args[-1], 100)
        self.assertEqual(search.call_args.kwargs["mode"], "cached")
        hotels = pd.read_csv(StringIO(result["tables"]["flexible_hotels"]))
        self.assertEqual(hotels["price_per_person_per_night"].tolist(), [37])
        self.assertEqual(hotels["total_per_person"].tolist(), [74])
        self.assertIn("2 guests sharing", result["answer"])

    def test_model_can_interpret_a_paraphrased_flexible_search_for_one_guest(self):
        state = {"intent": "flexible_hotels", "month": 12, "guests": 2}
        with (
            patch("src.t5_assistant.chat", return_value=json.dumps({
                "city": "Seattle", "intent": "flexible_hotels", "month": 12, "guests": 1,
                "max_price_per_night": 50, "per_person": True, "strictly_under": True,
            })),
            patch("src.t5_assistant.search_flexible_hotels", return_value={
                "period": "December 2026", "bookable": True, "hotels": [],
                "sampled_dates": ["2026-12-10"], "notices": [],
            }) as search,
        ):
            result = process_request(
                "I can travel throughout the twelfth month. Can you pick a Seattle lodging deal "
                "that costs a solo traveler less than fifty dollars a night?",
                state=state,
                today=date(2026, 12, 2),
            )

        self.assertEqual(result["behavior"], "answer")
        search.assert_called_once_with(
            12, 50, year=None, nights=None, guests=1, per_person=True,
            strictly_under=True, today=date(2026, 12, 2),
        )

    def test_flexible_hotel_followup_keeps_a_previously_set_price_unit(self):
        state = {"intent": "flexible_hotels", "month": 12, "guests": 2, "per_person": True}
        with patch("src.t5_assistant.chat", return_value=json.dumps({
            "intent": "flexible_hotels", "month": 12, "guests": 2, "max_price_per_night": 80,
        })):
            result = parse_request("What if I raise that to eighty bucks?", state)

        self.assertIs(result["per_person"], True)
        self.assertEqual(result["max_price_per_night"], 80)

    def test_flexible_date_search_samples_future_dates_when_cache_is_empty(self):
        with (
            patch("src.t4_hotels.cached_xotelo_stays", return_value=[]),
            patch("src.t4_hotels.search_hotels", return_value={"hotels": [], "notices": []}) as search,
        ):
            result = search_flexible_hotels(12, 50, per_person=True, today=date(2026, 12, 2))

        self.assertTrue(result["bookable"])
        self.assertFalse(result["within_budget"])
        self.assertEqual(len(result["sampled_dates"]), 3)
        for call in search.call_args_list:
            self.assertGreater(call.args[0], date(2026, 12, 2))
            self.assertEqual(call.args[1:], (1, 2, 100))
            self.assertEqual(call.kwargs, {"mode": "auto", "limit": 3})

    def test_safest_neighbourhood_defaults_to_fewest_reported_incidents_overall(self):
        rows = pd.DataFrame([
            ("CAPITOL HILL", 2023, 1, 6, 1, 5, 0),
            ("CAPITOL HILL", 2023, 7, 0, 0, 0, 0),
            ("COMMERCIAL HARBOR ISLAND", 2023, 1, 0, 0, 0, 0),
            ("COMMERCIAL HARBOR ISLAND", 2023, 7, 5, 1, 3, 1),
        ], columns=["neighbourhood", "year", "month", "total", "persons", "property", "other"])
        state = {"intent": "incidents", "month": 7, "incident_year": 2023}
        with (
            patch("src.t5_assistant.chat", return_value=json.dumps({
                "intent": "neighbourhoods", "month": 7,
            })),
            patch("src.incident_reports.read_parquet", return_value=rows),
        ):
            overall = process_request("What is the safest neighborhood?", state=state)
            july = process_request("July.", state=state)

        self.assertEqual(overall["behavior"], "answer")
        self.assertIsNone(overall["parsed"]["month"])
        self.assertIsNone(overall["parsed"]["incident_year"])
        self.assertIn("Commercial Harbor Island", overall["answer"])
        self.assertIn("2022–2024", overall["answer"])
        self.assertIn("Capitol Hill", july["answer"])
        self.assertIn("July", july["answer"])
        self.assertNotIn("safest", overall["answer"].lower())

    def test_incident_details_filter_neighbourhood_month_and_year(self):
        rows = pd.DataFrame([
            ("CAPITOL HILL", 2023, 7, "persons", "Simple Assault", 3),
            ("CAPITOL HILL", 2023, 7, "property", "Theft", 5),
            ("CAPITOL HILL", 2023, 7, "property", "Burglary", 2),
            ("CAPITOL HILL", 2022, 7, "persons", "Simple Assault", 4),
            ("CAPITOL HILL", 2023, 8, "other", "Unspecified", 1),
            ("QUEEN ANNE", 2023, 7, "property", "Theft", 99),
        ], columns=[
            "neighbourhood", "year", "month", "category", "offence", "reported_incidents",
        ])
        state = {}
        with (
            patch("src.t5_assistant.chat", return_value=json.dumps({"intent": "outlook"})) as chat,
            patch("src.incident_reports._counts", return_value=rows),
        ):
            original = process_request("What incident reports are there in Capitol Hill?", state=state)
            july = process_request("What about July 2023?", state=state)
        self.assertEqual(chat.call_count, 2, "only the two parsing calls should use Groq")
        self.assertIn("15 reported incidents", original["answer"])
        self.assertIn("CAPITOL HILL · July 2023", july["answer"])
        categories = pd.read_csv(StringIO(july["tables"]["incident_categories"]))
        self.assertEqual(categories["reported_incidents"].tolist(), [3, 7, 0])
        offences = pd.read_csv(StringIO(july["tables"]["offence_breakdown"]))
        self.assertEqual(offences.set_index("offence")["reported_incidents"].to_dict(), {
            "Simple Assault": 3, "Theft": 5, "Burglary": 2,
        })
        self.assertNotIn("outlook", july["tables"])

    def test_unknown_incident_neighbourhood_asks_for_a_location(self):
        with patch("src.t5_assistant.chat", return_value=json.dumps({
            "intent": "incidents", "incident_neighbourhood": "Example Area",
        })):
            result = process_request("Show the incident reports in Example Area.")
        self.assertEqual(result["behavior"], "ask_followup")
        self.assertFalse(result["tables"])

    def test_combined_request_reuses_one_hotel_search_for_both_picks_and_nearby(self):
        included = {
            "hotel_key": "one", "name": "First Hotel", "neighbourhood": "CAPITOL HILL",
            "lat": 47.61, "lon": -122.33, "price_per_night": 100, "total": 200,
            "cheapest_site": "Example", "retrieved_at": "2026-11-30T18:00:00+00:00",
            "price_status": "cached", "live": False, "cache_age_seconds": 3600,
        }
        outside = {
            **included, "hotel_key": "two", "name": "Second Hotel", "neighbourhood": "FIRST HILL",
            "lat": 47.60, "price_per_night": 105, "total": 210,
        }
        ranked = pd.DataFrame([
            {"group": "Most reported incidents", "neighbourhood": "CAPITOL HILL"},
        ])
        with (
            patch("src.t5_assistant.parse_request", return_value=_parsed(
                "hotels", actions=["outlook", "hotels", "nearby"],
            )),
            patch("src.t5_assistant.outlook", return_value=ranked) as outlook,
            patch("src.t5_assistant._outlook_facts", return_value=("Outlook facts", None)),
            patch("src.t5_assistant.search_hotels", return_value={
                "hotels": [included, outside],
                "cheapest": included,
                "cheapest_outside_exclusions": outside,
            }) as search,
            patch("src.t5_assistant._narrate", return_value=""),
        ):
            result = process_request("Show the outlook, cheapest hotels, and options nearby.")

        outlook.assert_called_once_with(7)
        search.assert_called_once()
        self.assertEqual(search.call_args.kwargs["exclude_neighbourhoods"], ["CAPITOL HILL"])
        picks = pd.read_csv(StringIO(result["tables"]["hotel_picks"]))
        self.assertEqual(picks["name"].tolist(), ["First Hotel", "Second Hotel"])
        nearby_rows = pd.read_csv(StringIO(result["tables"]["nearby"]))
        self.assertEqual(nearby_rows["anchor_hotel"].tolist(), ["Second Hotel"])
        self.assertEqual(nearby_rows["name"].tolist(), ["First Hotel"])
        self.assertEqual(result["number_check"], "fail")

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

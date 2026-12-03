import os
import tempfile
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import pandas as pd

import src.common.llm as llm
from src.common.llm import check_numbers, extract_numbers, number_check_diagnostics
from src.t5_assistant import _narrate


class CheckNumbersTests(unittest.TestCase):
    def setUp(self):
        llm.GROQ_TOKEN_USAGE.clear()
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

    def test_wrong_row_is_a_warning_not_a_blocking_failure(self):
        with self.assertLogs("src.common.llm", level="WARNING"):
            self.assertTrue(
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
        self.assertTrue(
            check_numbers(
                "Capitol Hill's city-wide average was 6024.64.",
                facts,
            )
        )
        self.assertFalse(
            check_numbers(
                "The city-wide average was 472.33.",
                facts,
            )
        )

    def test_checks_a_number_against_the_mentioned_month_row(self):
        rows = pd.DataFrame([
            {"neighbourhood": "CITY", "month_name": "January", "avg_temp": 51.2},
            {"neighbourhood": "CITY", "month_name": "February", "avg_temp": 62.4},
        ])
        with self.assertLogs("src.common.llm", level="WARNING"):
            self.assertTrue(
                check_numbers("January's average temperature was 62.4.", rows)
            )

    def test_longest_label_mismatch_is_a_warning_not_a_block(self):
        rows = pd.DataFrame([
            {
                "neighbourhood": "HILLMAN CITY",
                "Rank": 1,
                "avg_incidents": 31.0,
                "city_share_pct": 0.48,
            },
            {
                "neighbourhood": "CITY",
                "Rank": 2,
                "avg_incidents": 6456.67,
                "city_share_pct": 100.0,
            },
        ])

        self.assertTrue(check_numbers(
            "HILLMAN CITY 31.00 0.48 %.",
            rows,
        ))
        with self.assertLogs("src.common.llm", level="WARNING"):
            self.assertTrue(check_numbers("HILLMAN CITY 6456.67.", rows))

    def test_ignores_ordinal_top_counts_and_markdown_rank_columns(self):
        rows = pd.DataFrame([
            {
                "neighbourhood": "HILLMAN CITY",
                "Rank": 1,
                "avg_incidents": 31.0,
                "city_share_pct": 0.48,
            },
        ])

        self.assertTrue(check_numbers(
            "| Neighbourhood | Rank | Average | Share |\n"
            "| :--- | ---: | ---: | ---: |\n"
            "| **HILLMAN CITY** | 1 | 31.00 | 0.48% |\n"
            "\n"
            "HILLMAN CITY is an early 20th-century area; top 5 and top 10 listed.",
            rows,
        ))
        self.assertEqual(
            extract_numbers("| --- | ---: | :---: |"),
            set(),
        )

    def test_ignores_ordinals_without_accepting_unbacked_numbers(self):
        rows = {"avg_incidents": [31.0]}
        self.assertTrue(check_numbers("An early 20th-century building.", rows))
        self.assertFalse(check_numbers("July 2024.", rows))
        self.assertTrue(check_numbers("The data covers 2022-2024.", rows))

    def test_ranked_csv_keeps_adjacent_price_and_hotel_count_separate(self):
        rows = (
            "neighbourhood,hotels_within_budget,median_nightly_price,rank\n"
            "SLU/CASCADE,11,150.0,1\n"
            "QUEEN ANNE,5,144.0,2\n"
        )
        self.assertTrue(check_numbers(
            "SLU/CASCADE has 11 hotels within budget and a median price of $150.",
            rows,
        ))
        self.assertFalse(check_numbers("SLU/CASCADE has 11,150 hotels.", rows))
        self.assertNotIn(Decimal("2"), extract_numbers(rows))

    def test_extracts_decimal_values_next_to_units(self):
        examples = (
            ("61.72 F", Decimal("61.72")),
            ("67.50 F", Decimal("67.5")),
            ("$76.0/night", Decimal("76")),
            ("5.3 hours old", Decimal("5.3")),
        )
        for text, expected in examples:
            with self.subTest(text=text):
                self.assertEqual(extract_numbers(text), {expected})

    def test_month_name_does_not_strip_a_decimal_as_a_date(self):
        self.assertEqual(
            extract_numbers("Jun 61.72 F 5780.67"),
            {Decimal("61.72"), Decimal("5780.67")},
        )

    def test_incomplete_summaries_fail_as_truncated(self):
        rows = {"avg_incidents": [61.72]}
        self.assertEqual(
            extract_numbers("The average was 61.72"),
            {Decimal("61.72")},
        )
        for summary in (
            "The average was 61.72",
            "The average was 61.72:",
            "The average was (61.72",
        ):
            with self.subTest(summary=summary):
                self.assertFalse(check_numbers(summary, rows))
                diagnostics = number_check_diagnostics(summary, rows)
                self.assertTrue(diagnostics["truncated"])
                self.assertIn(
                    {"number": "(truncated)", "reason": "summary is truncated"},
                    diagnostics["failures"],
                )
        self.assertTrue(check_numbers("The average was 61.72.", rows))

    def test_summary_numbers_must_exist_in_sent_rows(self):
        rows = (
            "Downtown Commercial: July average 397.67\n"
            "Queen Anne: July average 352.00"
        )
        self.assertTrue(check_numbers(
            "Downtown Commercial 397.67, Queen Anne 352.00.",
            rows,
        ))

    def test_citywide_claims_must_use_the_exact_city_row(self):
        rows = (
            "Capitol Hill: average 472.33\n"
            "CITY: average 6024.64"
        )
        for phrase in ("city-wide", "citywide", "overall", "all of Seattle"):
            with self.subTest(phrase=phrase):
                self.assertFalse(
                    check_numbers(f"{phrase} average 472.33.", rows)
                )
                self.assertTrue(
                    check_numbers(f"{phrase} average 6024.64.", rows)
                )

    def test_outlook_coverage_requires_top_three_names_per_group(self):
        rows = "\n".join([
            "Downtown Commercial: July average 397.67; outlook group Most reported incidents",
            "Queen Anne: July average 352.00; outlook group Most reported incidents",
            "Eastlake East: July average 200.00; outlook group Most reported incidents",
            "Downtown Commercial: July average 397.67; outlook group Largest seasonal increase",
            "Queen Anne: July average 352.00; outlook group Largest seasonal increase",
            "Eastlake East: July average 200.00; outlook group Largest seasonal increase",
            "Downtown Commercial: July average 397.67; outlook group Fewest reported incidents",
            "Queen Anne: July average 352.00; outlook group Fewest reported incidents",
            "Eastlake East: July average 200.00; outlook group Fewest reported incidents",
            "CITY: July average 6456.67",
        ])
        missing = (
            "Downtown Commercial 397.67, Queen Anne 352.00."
        )
        complete = (
            "Downtown Commercial 397.67, Queen Anne 352.00, "
            "Eastlake East 200.00."
        )
        self.assertFalse(check_numbers(
            missing,
            rows,
            require_outlook_coverage=True,
        ))
        self.assertTrue(check_numbers(
            complete,
            rows,
            require_outlook_coverage=True,
        ))

    def test_hotel_name_is_removed_before_number_extraction(self):
        rows = (
            "hotel_key,name,neighbourhood,price_per_night\n"
            "citizenm,citizenM Seattle Pioneer Square,DOWNTOWN COMMERCIAL,82"
        )
        self.assertTrue(check_numbers(
            "citizenM Seattle Pioneer Square $82.",
            rows,
        ))
        self.assertEqual(
            extract_numbers("Hotel 1000", hotel_names=["Hotel 1000"]),
            set(),
        )

    def test_iso_dates_and_timestamps_do_not_contribute_numbers(self):
        rows = (
            "neighbourhood,avg_incidents,retrieved_at\n"
            "CITY,2024,2026-11-30T18:43:59.641-06:00"
        )
        self.assertTrue(check_numbers(
            "2024 at 2026-11-30T18:43:59.641-06:00.",
            rows,
        ))
        self.assertFalse(check_numbers(
            "2025 at 2026-11-30T18:43:59.641-06:00.",
            rows,
        ))

    def test_hotel_summary_without_numbers_is_rejected(self):
        rows = pd.DataFrame([{
            "neighbourhood": "HILLMAN CITY",
            "price_per_night": 150.0,
        }])
        with patch(
            "src.t5_assistant.chat",
            return_value="A comfortable hotel in Hillman City.",
        ) as chat:
            answer = _narrate({"hotels": rows})
        self.assertEqual(answer, "")
        self.assertEqual(chat.call_count, 2)

    def test_summary_llm_errors_propagate(self):
        rows = pd.DataFrame([{
            "neighbourhood": "HILLMAN CITY",
            "price_per_night": 150.0,
        }])
        with patch(
            "src.t5_assistant.chat",
            side_effect=RuntimeError("provider unavailable"),
        ):
            with self.assertRaisesRegex(RuntimeError, "provider unavailable"):
                _narrate({"hotels": rows})

    def test_summary_retry_includes_failures_and_prints_sent_table_text(self):
        first_answer = "Capitol Hill average was 999."
        second_answer = "Capitol Hill July average was 472.33."
        output = StringIO()
        with patch(
            "src.t5_assistant.chat",
            side_effect=[first_answer, second_answer],
        ) as chat:
            with patch.dict(os.environ, {"SAFESTAY_DEBUG": "1"}):
                with redirect_stdout(output):
                    answer = _narrate({"outlook": self.rows})

        first_message = chat.call_args_list[0].args[1]
        second_message = chat.call_args_list[1].args[1]
        self.assertEqual(answer, second_answer)
        self.assertEqual(
            second_message,
            first_message.rstrip()
            + "\n\nFailing numbers: [999]\n"
            "Rewrite using only numbers that appear in the data, "
            "do not mention any year, and do not add new numbers.",
        )
        self.assertIn(first_message, output.getvalue())
        self.assertIn(second_message, output.getvalue())

    def test_places_summary_checks_numbers_from_all_sent_tables(self):
        tables = {
            "places": pd.DataFrame([{
                "name": "Pike Place Market",
                "hotels_within_1km": 4,
            }]),
            "neighbourhoods": pd.DataFrame([{
                "neighbourhood": "DOWNTOWN COMMERCIAL",
                "attraction_count": 28,
                "median_nightly_price": 198.5,
            }]),
        }
        answer = (
            "Downtown Commercial has 28 attractions and a median nightly "
            "price of $198.5."
        )
        with (
            patch("src.t5_assistant.chat", return_value=answer),
            patch(
                "src.t5_assistant.check_numbers",
                wraps=check_numbers,
            ) as validator,
        ):
            result = _narrate(tables)

        checked_rows = validator.call_args.args[1]
        self.assertEqual(result, answer)
        self.assertIn("places:", checked_rows)
        self.assertIn("neighbourhoods:", checked_rows)
        self.assertIn("28", checked_rows)
        self.assertIn("198.5", checked_rows)

    def test_combined_csv_tables_keep_numbers_when_extracting_hotel_names(self):
        source = (
            "places:\n"
            "name,neighbourhood,cheapest_nearby_hotel,cheapest_nearby_price\n"
            "Frye Art Museum,FIRST HILL,Inn at Virginia Mason,106.0\n"
            "\n"
            "neighbourhoods:\n"
            "neighbourhood,attraction_count,hotels_within_budget,"
            "median_nightly_price,budget\n"
            "SLU/CASCADE,28,14,150.0,200.0\n"
            "DOWNTOWN COMMERCIAL,31,11,198.5,200.0\n"
        )
        answer = (
            "SLU/CASCADE has 28 attractions and 14 hotels within budget, "
            "with a median nightly price of $150.0. Downtown Commercial has "
            "31 attractions and 11 hotels within budget, with a median "
            "nightly price of $198.5."
        )

        diagnostics = number_check_diagnostics(
            answer,
            source,
            require_numbers=True,
        )

        self.assertEqual(diagnostics["failures"], [])
        self.assertTrue(check_numbers(answer, source, require_numbers=True))

    def test_retry_lists_only_numbers_absent_from_every_sent_table(self):
        tables = {
            "places": pd.DataFrame([{
                "name": "Pike Place Market",
                "hotels_within_1km": 4,
            }]),
            "neighbourhoods": pd.DataFrame([{
                "neighbourhood": "DOWNTOWN COMMERCIAL",
                "attraction_count": 28,
                "median_nightly_price": 198.5,
            }]),
        }
        with patch(
            "src.t5_assistant.chat",
            side_effect=[
                "Downtown Commercial has 28 attractions and $198.5, plus 999.",
                "Downtown Commercial has 28 attractions and $198.5.",
            ],
        ) as chat:
            result = _narrate(tables)

        self.assertIn("28 attractions", result)
        retry_message = chat.call_args_list[1].args[1]
        retry_feedback = retry_message.split("\n\nFailing numbers:", 1)[1]
        retry_feedback = retry_feedback.split("\nRewrite", 1)[0]
        self.assertEqual(retry_feedback, " [999]")
        self.assertNotIn("28", retry_feedback)
        self.assertNotIn("198.5", retry_feedback)

    def test_refusal_is_retried_then_falls_back_to_tables_only(self):
        rows = pd.DataFrame([{
            "neighbourhood": "DOWNTOWN COMMERCIAL",
            "attraction_count": 28,
        }])
        refusal = (
            "I'm sorry, I can't fulfill this request, but the count is 28."
        )
        with patch(
            "src.t5_assistant.chat",
            return_value=refusal,
        ) as chat:
            result = _narrate({"neighbourhoods": rows})

        self.assertEqual(result, "")
        self.assertEqual(chat.call_count, 2)
        retry_message = chat.call_args_list[1].args[1]
        self.assertIn("The previous reply was a refusal", retry_message)

    def test_summary_sends_and_checks_the_same_frozen_csv_rows(self):
        hotels = pd.DataFrame([{
            "hotel_key": "hotel-1",
            "name": "Hotel 1000",
            "neighbourhood": "DOWNTOWN COMMERCIAL",
            "price_per_night": 82,
            "retrieved_at": "2026-11-30T18:00:00+00:00",
            "cache_age_seconds": 123,
        }])
        with (
            patch(
                "src.t5_assistant.chat",
                return_value="Hotel 1000 costs $82.",
            ) as chat,
            patch(
                "src.t5_assistant.check_numbers",
                wraps=check_numbers,
            ) as validator,
        ):
            answer = _narrate({"hotels": hotels})

        sent_message = chat.call_args.args[1]
        checked_rows = validator.call_args.args[1]
        self.assertEqual(answer, "Hotel 1000 costs $82.")
        self.assertEqual(chat.call_args.kwargs["max_tokens"], 700)
        self.assertEqual(checked_rows, sent_message)
        self.assertIn("2026-11-30T18:00:00+00:00", checked_rows)
        self.assertIn(",123", checked_rows)

    def test_llm_cache_key_changes_with_full_user_message(self):
        responses = [
            self._groq_response(f"answer {index}")
            for index in range(5)
        ]
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}),
                patch("src.common.llm.time.sleep"),
                patch(
                    "src.common.llm.requests.post",
                    side_effect=responses,
                ) as request,
            ):
                calls = [
                    ("system", "user", llm.MAIN_MODEL, 0),
                    ("changed system", "user", llm.MAIN_MODEL, 0),
                    ("system", "changed user", llm.MAIN_MODEL, 0),
                    ("system", "user", llm.MAIN_MODEL, 0.25),
                    ("system", "user", "openai/other-model", 0),
                ]
                for index, (system, user, model, temperature) in enumerate(calls):
                    self.assertEqual(
                        llm.chat(system, user, model, temperature),
                        f"answer {index}",
                    )

        self.assertEqual(request.call_count, len(calls))

    def test_no_cache_bypasses_reads_but_keeps_writing_successful_responses(self):
        responses = [
            self._groq_response("cached"),
            self._groq_response("fresh"),
        ]
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}),
                patch("src.common.llm.time.sleep"),
                patch(
                    "src.common.llm.requests.post",
                    side_effect=responses,
                ) as request,
            ):
                self.assertEqual(llm.chat("system", "user"), "cached")
                with patch.dict(os.environ, {"SAFESTAY_NO_CACHE": "1"}):
                    self.assertEqual(llm.chat("system", "user"), "fresh")

            self.assertEqual(len(list(Path(cache_dir).glob("*.json"))), 1)

        self.assertEqual(request.call_count, 2)

    def test_cache_key_does_not_change_with_max_tokens(self):
        response = self._groq_response("same cached response")
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-key",
                    "SAFESTAY_NO_CACHE": "",
                }),
                patch("src.common.llm.time.sleep"),
                patch(
                    "src.common.llm.requests.post",
                    return_value=response,
                ) as request,
            ):
                self.assertEqual(
                    llm.chat("system", "user", max_tokens=600),
                    "same cached response",
                )
                self.assertEqual(
                    llm.chat("system", "user", max_tokens=700),
                    "same cached response",
                )

        self.assertEqual(request.call_count, 1)

    def test_rate_limit_retries_after_header_and_logs_response(self):
        limited = Mock(
            status_code=429,
            ok=False,
            text="rate limit detail",
            headers={"Retry-After": "7"},
        )
        output = StringIO()
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-key",
                    "SAFESTAY_DEBUG": "1",
                }),
                patch("src.common.llm.time.sleep") as sleep,
                patch(
                    "src.common.llm.requests.post",
                    side_effect=[limited, self._groq_response("recovered")],
                ) as request,
                redirect_stdout(output),
            ):
                answer = llm.chat("system", "user text")

        self.assertEqual(answer, "recovered")
        self.assertEqual(request.call_count, 2)
        sleep.assert_any_call(7.0)
        self.assertIn("exception type=HTTPError", output.getvalue())
        self.assertIn("HTTP status=429", output.getvalue())
        self.assertIn("response body=rate limit detail", output.getvalue())
        self.assertIn("Approximate user-message token count: 2.25", output.getvalue())
        self.assertIn("finish_reason='stop'", output.getvalue())
        self.assertIn("prompt_tokens=10, completion_tokens=4", output.getvalue())
        self.assertIn("reasoning_tokens=2", output.getvalue())

    def test_rate_limit_message_delays_support_seconds_and_milliseconds(self):
        for message, expected in (
            ("try again in 5.45s", 6.45),
            ("try again in 750ms", 1.75),
            ("try again in 52.5ms", 1.0525),
        ):
            with self.subTest(message=message):
                response = Mock(text=message, headers={})
                self.assertAlmostEqual(
                    llm._rate_limit_retry_delay(response),
                    expected,
                )

    def test_groq_token_budget_waits_until_old_usage_ages_out(self):
        llm.GROQ_TOKEN_USAGE.append((100.0, 6000.0))
        with (
            patch("src.common.llm.time.monotonic", side_effect=[150.0, 160.0]),
            patch("src.common.llm.time.sleep") as sleep,
        ):
            llm._reserve_groq_tokens(1000.0)

        sleep.assert_called_once_with(10.0)
        self.assertEqual(list(llm.GROQ_TOKEN_USAGE), [(160.0, 1000.0)])

    def test_gpt_oss_uses_low_reasoning_and_retries_length_with_double_tokens(self):
        responses = [
            self._groq_response("truncated", finish_reason="length"),
            self._groq_response("complete"),
        ]
        requested = []

        def post(url, headers, json, timeout):
            requested.append((
                json["max_tokens"],
                json.get("reasoning_effort"),
            ))
            return responses.pop(0)

        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}),
                patch("src.common.llm.time.sleep"),
                patch("src.common.llm.requests.post", side_effect=post),
            ):
                answer = llm.chat("system", "user", max_tokens=600)
            self.assertEqual(len(list(Path(cache_dir).glob("*.json"))), 1)

        self.assertEqual(answer, "complete")
        self.assertEqual(requested, [(600, "low"), (1200, "low")])

    def test_repeated_truncated_responses_raise_without_caching(self):
        responses = [
            self._groq_response("truncated one", finish_reason="length"),
            self._groq_response("truncated two", finish_reason="length"),
        ]
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}),
                patch("src.common.llm.time.sleep"),
                patch(
                    "src.common.llm.requests.post",
                    side_effect=responses,
                ) as request,
            ):
                with self.assertRaisesRegex(RuntimeError, "response was truncated"):
                    llm.chat("system", "user", max_tokens=600)

            self.assertEqual(request.call_count, 2)
            self.assertEqual(list(Path(cache_dir).glob("*.json")), [])

    def test_non_rate_limit_errors_propagate_and_log_debug_details(self):
        failed = Mock(
            status_code=503,
            ok=False,
            text="provider unavailable",
            headers={},
        )
        output = StringIO()
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-key",
                    "SAFESTAY_DEBUG": "1",
                }),
                patch("src.common.llm.time.sleep"),
                patch("src.common.llm.requests.post", return_value=failed),
                redirect_stdout(output),
            ):
                with self.assertRaises(llm.requests.HTTPError):
                    llm.chat("system", "user")

        self.assertIn("exception type=HTTPError", output.getvalue())
        self.assertIn("HTTP status=503", output.getvalue())
        self.assertIn("response body=provider unavailable", output.getvalue())

    def test_network_errors_propagate_and_log_unavailable_http_details(self):
        output = StringIO()
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-key",
                    "SAFESTAY_DEBUG": "1",
                }),
                patch("src.common.llm.requests.post", side_effect=llm.requests.ConnectionError("offline")),
                redirect_stdout(output),
            ):
                with self.assertRaises(llm.requests.ConnectionError):
                    llm.chat("system", "user")

        self.assertIn("exception type=ConnectionError", output.getvalue())
        self.assertIn("HTTP status=unavailable", output.getvalue())
        self.assertIn("response body=unavailable", output.getvalue())

    def test_rate_limit_without_header_retries_five_times_then_raises(self):
        limited = Mock(
            status_code=429,
            ok=False,
            text="still limited",
            headers={},
        )
        output = StringIO()
        with tempfile.TemporaryDirectory() as cache_dir:
            with (
                patch.object(llm, "CACHE_DIR", Path(cache_dir)),
                patch.object(llm, "LAST_CALL", {}),
                patch.dict(os.environ, {
                    "GROQ_API_KEY": "test-key",
                    "SAFESTAY_DEBUG": "1",
                }),
                patch("src.common.llm.time.sleep") as sleep,
                patch(
                    "src.common.llm.requests.post",
                    return_value=limited,
                ) as request,
                redirect_stdout(output),
            ):
                with self.assertRaises(llm.requests.HTTPError):
                    llm.chat("system", "user")

        self.assertEqual(request.call_count, 6)
        self.assertEqual(output.getvalue().count("LLM call failed"), 6)
        self.assertEqual(
            sum(call.args == (20,) for call in sleep.call_args_list),
            5,
        )
        self.assertIn("HTTP status=429", output.getvalue())

    @staticmethod
    def _groq_response(answer, finish_reason="stop"):
        return Mock(
            status_code=200,
            ok=True,
            text="",
            json=Mock(return_value={
                "choices": [{
                    "message": {"content": answer},
                    "finish_reason": finish_reason,
                }],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 4,
                    "completion_tokens_details": {"reasoning_tokens": 2},
                },
            }),
        )

    def test_diagnostics_distinguish_missing_and_wrong_row_numbers(self):
        missing = number_check_diagnostics(
            "Capitol Hill average was 999.",
            self.rows,
        )
        wrong_row = number_check_diagnostics(
            "Capitol Hill all-month average was 6024.64.",
            self.rows,
        )

        self.assertEqual(
            missing["failures"],
            [{"number": "999", "reason": "not found in rows"}],
        )
        self.assertEqual(wrong_row["failures"], [])
        self.assertEqual(
            wrong_row["warnings"],
            [{
                "number": "6024.64",
                "reason": "found in wrong row",
                "nearest_label": "Capitol Hill",
                "rows_with_number": ["CITY"],
            }],
        )

    @patch("src.t5_assistant.chat", return_value="Capitol Hill average was 999.")
    def test_debug_flag_prints_summary_and_number_failure_details(self, chat):
        output = StringIO()
        with patch.dict(os.environ, {"SAFESTAY_DEBUG": "1"}):
            with redirect_stdout(output):
                answer = _narrate({"outlook": self.rows})

        self.assertEqual(answer, "")
        self.assertEqual(chat.call_count, 2)
        self.assertIn("LLM summary attempt 1/2", output.getvalue())
        self.assertIn("Raw LLM summary reply:", output.getvalue())
        self.assertIn("Extracted numbers: ['999']", output.getvalue())
        self.assertIn("not found in rows", output.getvalue())


if __name__ == "__main__":
    unittest.main()

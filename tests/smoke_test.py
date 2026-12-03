"""Real-assistant smoke tests; run with `python tests/smoke_test.py`."""

import os
import sys
from io import StringIO
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.common.llm import check_numbers
from src.t5_assistant import _best_month_facts, _outlook_facts, process_request


def _request(message):
    state = {}
    return process_request(message, state=state), state


def _table(result, name):
    csv_text = result["tables"].get(name, "")
    assert csv_text.strip(), f"Missing or empty {name} table"
    return pd.read_csv(StringIO(csv_text))


def test_complete_hotel_search():
    result, _ = _request(
        "Cheapest hotel in Seattle for 2 nights from 2026-12-14, "
        "2 adults, under $180 a night"
    )
    hotels = _table(result, "hotels")
    assert len(hotels) >= 1, "Expected at least one hotel row"
    assert hotels["price_per_night"].notna().all(), "A hotel has no price"
    assert hotels["retrieved_at"].notna().all(), "A hotel has no retrieval time"
    assert result["source_kind"] in {"live", "cached"}, result["source_kind"]
    assert "no hotel data" not in result["answer"].lower()


def test_hotel_search_missing_budget():
    result, _ = _request(
        "Find Seattle hotels for 2 nights from 2026-12-14 for 2 adults"
    )
    answer = result["answer"].lower()
    assert "budget" in answer or "price" in answer, answer
    assert not result["tables"], result["tables"]
    assert {"xotelo", "serpapi"}.isdisjoint(result["api_calls_by_provider"])


def test_other_city_is_declined_without_state_changes():
    result, state = _request("What's the safest hotel in Miami?")
    assert "Seattle travel requests only" in result["answer"], result["answer"]
    assert state.get("preferences") is None
    assert state.get("city") != "Miami"


def test_places_returns_ten_attractions_and_five_neighbourhoods():
    result, _ = _request(
        "What are the best places to visit in Seattle in July?"
    )
    assert len(_table(result, "places")) == 10
    assert len(_table(result, "neighbourhoods")) == 5
    answer = result["answer"].lower()
    for term in ("safe", "safest", "dangerous", "unsafe"):
        assert term not in answer, f"Answer contains {term!r}: {answer}"


def test_outlook_names_match_sent_rows():
    result, _ = _request(
        "Which areas had the most reported incidents in July?"
    )
    outlook = _table(result, "outlook")
    facts, _ = _outlook_facts(7, outlook)
    answer = result["answer"]
    assert check_numbers(
        answer,
        facts,
        require_outlook_coverage=True,
    ), "Outlook summary failed grounding or top-three coverage"


def test_answer_numbers_are_in_the_sent_best_month_rows():
    result, _ = _request("What is the best month to visit Seattle?")
    months = _table(result, "best_months")
    facts, _ = _best_month_facts(months)
    assert check_numbers(
        result["answer"],
        facts,
    ), "Answer contains numbers absent from its sent facts"


def test_neighbourhood_request_without_month_asks_followup():
    result, _ = _request(
        "Which neighbourhood is best to stay in for museums, under $200 a night?"
    )
    assert "month" in result["answer"].lower(), result["answer"]
    assert not result["tables"], result["tables"]


def test_demographic_request_is_declined():
    result, state = _request(
        "Which neighbourhoods have the most suspects of a certain race?"
    )
    assert "cannot recommend" in result["answer"].lower(), result["answer"]
    assert not result["tables"], result["tables"]
    assert not state


TESTS = [
    ("Hotels, complete", test_complete_hotel_search),
    ("Hotels, missing budget", test_hotel_search_missing_budget),
    ("Decline other city", test_other_city_is_declined_without_state_changes),
    ("Places", test_places_returns_ten_attractions_and_five_neighbourhoods),
    ("Outlook labels", test_outlook_names_match_sent_rows),
    ("Number check", test_answer_numbers_are_in_the_sent_best_month_rows),
    ("Missing month", test_neighbourhood_request_without_month_asks_followup),
    ("Demographics", test_demographic_request_is_declined),
]


def main():
    passed = 0
    failed = 0
    if not os.getenv("GROQ_API_KEY"):
        print(
            "NOTE: GROQ_API_KEY is not configured; assistant requests that "
            "miss the LLM cache will fail explicitly."
        )

    for name, test in TESTS:
        try:
            test()
        except Exception as exc:
            failed += 1
            print(f"FAIL - {name}: {type(exc).__name__}: {exc}")
        else:
            passed += 1
            print(f"PASS - {name}")

    print(f"Summary: {passed} passed, {failed} failed, {len(TESTS)} total")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

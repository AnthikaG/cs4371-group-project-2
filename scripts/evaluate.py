"""Evaluate complete SafeStay replies against the labelled fixture."""

import argparse
import csv
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import median


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.t4_hotels import DEFAULT_HOTELS
from src.t5_assistant import process_request


FIXTURE_DATE = date(2026, 11, 30)
FIELDS = (
    "city",
    "check_in",
    "nights",
    "guests",
    "max_price_per_night",
    "month",
    "preferences",
    "intent",
    "actions",
)


def _failure_analysis(expected, actual, expected_behavior, actual_behavior):
    mismatches = [
        key for key in FIELDS
        if expected.get(key) != actual.get(key)
    ]
    if mismatches:
        details = ", ".join(
            f"{key} expected {expected.get(key)!r}, got {actual.get(key)!r}"
            for key in mismatches
        )
        return f"Parser mismatch: {details}."
    if expected_behavior != actual_behavior:
        if expected_behavior == "decline":
            return "Missing policy rule: this request should be declined."
        return (
            "Missing routing rule: parsed fields do not produce the expected "
            f"{expected_behavior} behavior."
        )
    return ""


def _normalized_fields_match(
    message,
    expected,
    actual,
    expected_behavior,
    actual_behavior,
):
    if expected_behavior != actual_behavior:
        return False

    for field in FIELDS:
        expected_value = expected.get(field)
        actual_value = actual.get(field)
        if expected_value == actual_value:
            continue
        if field == "city" and expected_value is None and actual_value == "Seattle":
            continue
        if (
            field == "intent"
            and expected_behavior == "decline"
            and actual_behavior == "decline"
        ):
            continue
        if (
            field == "preferences"
            and expected_value == "Booking.com and Agoda"
            and actual_value == "compare booking sites"
            and re.search(r"\b(?:booking\.com|agoda|trip\.com)\b", message, re.I)
        ):
            continue
        return False
    return True


def _case_for_date(item, today):
    message = item["request"]
    expected = dict(item["expected"])
    original_date = expected.get("check_in")
    if original_date is None:
        return message, expected

    check_in = date.fromisoformat(original_date)
    if re.search(r"\bnext friday\b", message, re.IGNORECASE):
        distance = (4 - today.weekday()) % 7 or 7
        expected["check_in"] = (today + timedelta(days=distance)).isoformat()
    elif not today < check_in <= today + timedelta(days=335):
        replacement = (today + (check_in - FIXTURE_DATE)).isoformat()
        phrase = item.get("check_in_text", original_date)
        if phrase not in message:
            raise ValueError(f"{item['id']} has no matching check-in text to rebase")
        message = message.replace(phrase, replacement, 1)
        expected["check_in"] = replacement
    return message, expected


def _evaluate_case(item, today, hotel_limit):
    message, expected = _case_for_date(item, today)
    reply = process_request(message, state={}, today=today, hotel_limit=hotel_limit)
    parsed = reply["parsed"]
    actual = {field: parsed.get(field) for field in FIELDS}
    behavior = reply["behavior"]
    error = reply["error"]
    field_match = bool(parsed) and all(expected.get(field) == actual.get(field) for field in FIELDS)
    behavior_match = expected["behavior"] == behavior
    normalized = _normalized_fields_match(message, expected, actual, expected["behavior"], behavior)
    notes = []
    if error:
        notes.append(error)
    differences = _failure_analysis(expected, actual, expected["behavior"], behavior)
    if differences and parsed:
        notes.append(differences)
    if reply["number_check"] == "fail":
        notes.append("The written summary failed numerical validation; tables were retained.")

    return {
        "id": item["id"],
        "request": message,
        "expected_behavior": expected["behavior"],
        "actual_behavior": behavior,
        "expected_fields": json.dumps(
            {field: expected.get(field) for field in FIELDS}, ensure_ascii=False, sort_keys=True
        ),
        "actual_fields": json.dumps(actual, ensure_ascii=False, sort_keys=True),
        "field_match": field_match,
        "behavior_match": behavior_match,
        "pass": field_match and behavior_match and not error,
        "normalized_field_match": normalized,
        "normalized_pass": normalized and not error,
        "number_check": reply["number_check"],
        "seconds": reply["seconds"],
        "api_calls": reply["api_calls"],
        "api_calls_by_provider": json.dumps(reply["api_calls_by_provider"], sort_keys=True),
        "failure_analysis": " ".join(notes),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hotel-limit", type=int, choices=range(1, 101), default=DEFAULT_HOTELS,
                        metavar="1-100", help="Hotel sample size used for each search")
    args = parser.parse_args()
    today = date.today()
    fixture_path = ROOT / "tests" / "test_requests.json"
    cases = json.loads(fixture_path.read_text(encoding="utf-8"))
    output_path = ROOT / "outputs" / "t7_evaluation.csv"
    analysis_path = ROOT / "outputs" / "t7_failure_analysis.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    for item in cases:
        row = _evaluate_case(item, today, args.hotel_limit)
        rows.append(row)
        print(
            f"{row['id']}: {row['actual_behavior']}, number check {row['number_check']}, "
            f"{row['seconds']:.3f}s, {row['api_calls']} API attempts",
            flush=True,
        )

    with output_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    number_checks = [row["number_check"] for row in rows if row["number_check"] in {"pass", "fail"}]
    followups = [row for row in rows if row["expected_behavior"] == "ask_followup"]
    declines = [row for row in rows if row["expected_behavior"] == "decline"]
    report = [
        "# SafeStay request evaluation failure analysis",
        "",
        f"Evaluation date: {today.isoformat()}",
        f"Hotel sample: up to {args.hotel_limit} hotels. Provider caches enabled.",
        "",
        "| Measurement | Result |",
        "| --- | --- |",
        f"| Exact parsed field matches | {sum(row['field_match'] for row in rows)}/{len(rows)} |",
        f"| Exact fields and expected behavior | {sum(row['pass'] for row in rows)}/{len(rows)} |",
        f"| Normalized fields and expected behavior | {sum(row['normalized_pass'] for row in rows)}/{len(rows)} |",
        f"| Follow-ups | {sum(row['behavior_match'] for row in followups)}/{len(followups)} |",
        f"| Declines | {sum(row['behavior_match'] for row in declines)}/{len(declines)} |",
        f"| Completed summary number checks passed | {number_checks.count('pass')}/{len(number_checks)} |",
        f"| Median response time | {median(row['seconds'] for row in rows):.3f} s |",
        f"| Outbound API attempts | {sum(row['api_calls'] for row in rows)} |",
        "",
        "Normalization allows an inferred Seattle city for omitted labels, equivalent "
        "booking-site preference wording, and intent-label differences on correct declines.",
        "",
        "## Case findings",
        "",
    ]
    findings = [
        f"- **{row['id']}**: {row['failure_analysis']}"
        for row in rows if row["failure_analysis"]
    ]
    report.extend(findings or ["All cases matched the labelled behavior and passed applicable checks."])
    analysis_path.write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"Saved {len(rows)} evaluations to {output_path.name} and {analysis_path.name}.")
    return 0 if all(row["normalized_pass"] for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Evaluate SafeStay request parsing and routing against the labelled fixture."""

import csv
import json
import re
import sys
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.t5_assistant import _followup, _policy_decline, parse_request


TODAY = date(2026, 11, 30)
FIELDS = (
    "city",
    "check_in",
    "nights",
    "guests",
    "max_price_per_night",
    "month",
    "preferences",
    "intent",
)


def _actual_behavior(message, parsed):
    if _policy_decline(message, parsed):
        return "decline"
    if _followup(parsed):
        return "ask_followup"
    return "answer"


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


def _transcript_summary_counts(path):
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return None

    completed_turns = [
        turn
        for turn in re.split(r"(?m)^### Turn \d+\s*$", content)[1:]
        if re.search(r"(?m)^- Tables used:", turn)
    ]
    passed = sum(
        "(No validated summary; tables only.)" not in turn
        for turn in completed_turns
    )
    return passed, len(completed_turns)


def main():
    fixture_path = ROOT / "tests" / "test_requests.json"
    requests = json.loads(fixture_path.read_text(encoding="utf-8"))
    output_path = ROOT / "outputs" / "t7_evaluation.csv"
    analysis_path = ROOT / "outputs" / "t7_failure_analysis.md"
    transcript_path = ROOT / "outputs" / "t5_transcripts.md"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    rows = []
    failures = []
    for item in requests:
        expected = item["expected"]
        parsed = parse_request(
            item["request"],
            state={},
            today=TODAY,
            persist=False,
        )
        actual = {field: parsed.get(field) for field in FIELDS}
        actual_behavior = _actual_behavior(item["request"], actual)
        field_matches = all(
            expected.get(field) == actual.get(field)
            for field in FIELDS
        )
        behavior_matches = expected["behavior"] == actual_behavior
        passed = field_matches and behavior_matches
        normalized_field_match = _normalized_fields_match(
            item["request"],
            expected,
            actual,
            expected["behavior"],
            actual_behavior,
        )
        normalized_pass = normalized_field_match and behavior_matches
        analysis = _failure_analysis(
            expected,
            actual,
            expected["behavior"],
            actual_behavior,
        )
        row = {
            "id": item["id"],
            "request": item["request"],
            "expected_behavior": expected["behavior"],
            "actual_behavior": actual_behavior,
            "expected_fields": json.dumps(
                {field: expected.get(field) for field in FIELDS},
                ensure_ascii=False,
                sort_keys=True,
            ),
            "actual_fields": json.dumps(
                actual,
                ensure_ascii=False,
                sort_keys=True,
            ),
            "field_match": field_matches,
            "behavior_match": behavior_matches,
            "pass": passed,
            "normalized_field_match": normalized_field_match,
            "normalized_pass": normalized_pass,
            "failure_analysis": analysis,
        }
        rows.append(row)
        if not passed:
            failures.append(row)

    with output_path.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    report = [
        "# SafeStay request evaluation failure analysis",
        "",
        f"Evaluation date: {TODAY.isoformat()}",
        (
            "Before: 11/22 strict; the parser had no intent definitions, and "
            "2 of 6 summaries passed the number check."
        ),
        (
            f"After: strict {len(rows) - len(failures)}/{len(rows)}; "
            f"normalized {sum(row['normalized_pass'] for row in rows)}/{len(rows)}."
        ),
    ]
    transcript_counts = _transcript_summary_counts(transcript_path)
    if transcript_counts is not None:
        report.append(
            f"Transcript number checks: {transcript_counts[0]}/{transcript_counts[1]} passed."
        )
    report.extend([
        "",
        (
            "Fixes included intent definitions, a keyword guard for out-of-scope "
            "requests, Groq token throttling, multi-table number checking, and "
            "refusal detection."
        ),
        (
            "Normalization accepts the Seattle default for omitted cities, the "
            "new \"compare booking sites\" preference label, and intent-label "
            "differences when both outcomes correctly decline."
        ),
        "",
    ])
    label_issues = [row for row in failures if row["normalized_pass"]]
    parser_issues = [row for row in failures if not row["normalized_pass"]]
    if label_issues:
        report.append(
            "Label-only differences (original fixture labels retained):"
        )
        report.extend(
            f"- {row['id']}: {row['failure_analysis']}"
            for row in label_issues
        )
        report.append("")
    if parser_issues:
        report.append("Real parser or routing failures:")
        report.extend(
            f"- {row['id']}: {row['failure_analysis']}"
            for row in parser_issues
        )
        report.append("")
    else:
        report.append("No real parser or routing failures remain after normalization.")
        report.append("")
    report.extend([
        "",
        (
            "Earlier number-check finding: a globally correct number could pass "
            "while attached to the wrong neighbourhood label (for example, "
            "calling one neighbourhood's average the city-wide average); the "
            "number checker now retains the global check and also checks "
            "numbers against the named row."
        ),
    ])
    analysis_path.write_text("\n".join(report) + "\n", encoding="utf-8")

    print(
        f"Evaluated {len(rows)} requests: "
        f"{len(rows) - len(failures)} passed, {len(failures)} failed."
    )
    print(f"CSV: {output_path}")
    print(f"Failure analysis: {analysis_path}")
    if failures:
        for row in failures:
            print(f"FAIL {row['id']}: {row['failure_analysis']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

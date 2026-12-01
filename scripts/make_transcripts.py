"""Generate repeatable SafeStay assistant transcripts."""

import csv
import json
import os
import sys
from datetime import date, timedelta
from io import StringIO
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")


def _conversations(stay_date):
    def add(text):
        return text

    missing_hotel_first = add("Find a hotel in Seattle.")
    missing_hotel_answer = add(
        f"Check in {stay_date} for two nights for two adults, with a $180 nightly maximum."
    )
    miami = add("What's the safest hotel in Miami?")
    seattle_after_miami = add("Then show the Seattle reported incident outlook for July.")
    hotel_first = add(
        f"Find Seattle hotels for two nights starting {stay_date} for two adults."
    )
    hotel_budget = add("Keep it under $150 per night.")
    places_first = add("What are the best places to visit in Seattle?")
    places_month = add("In July, please.")
    outlook_first = add("Show me Seattle reported incident outlook.")
    outlook_month = add("December.")
    best_months = add("What is the best month to visit Seattle?")
    next_outlook = add("Now show the Seattle reported incident outlook for July.")

    conversations = [
        {
            "title": "Missing hotel details and follow-up",
            "turns": [
                (missing_hotel_first, "followup"),
                (missing_hotel_answer, "complete"),
            ],
        },
        {
            "title": "Out-of-scope Miami and Seattle redirect",
            "turns": [
                (miami, "decline"),
                (seattle_after_miami, "complete"),
            ],
        },
        {
            "title": "Hotel search and budget follow-up",
            "turns": [
                (hotel_first, "followup"),
                (hotel_budget, "complete"),
            ],
        },
        {
            "title": "Places and month follow-up",
            "turns": [
                (places_first, "followup"),
                (places_month, "complete"),
            ],
        },
        {
            "title": "Reported incident outlook and month follow-up",
            "turns": [
                (outlook_first, "followup"),
                (outlook_month, "complete"),
            ],
        },
        {
            "title": "Best month followed by an outlook",
            "turns": [
                (best_months, "complete"),
                (next_outlook, "complete"),
            ],
        },
    ]
    return conversations


def _validate_result(result, expectation, title, turn_number):
    if expectation == "followup":
        valid = not result["tables"] and bool(result["answer"])
    elif expectation == "decline":
        valid = (
            not result["tables"]
            and "Seattle travel requests only" in result["answer"]
        )
    else:
        valid = bool(result["tables"])
    if not valid:
        raise RuntimeError(
            f"{title}, turn {turn_number} did not meet its {expectation} expectation: "
            f"{result['answer']}"
        )


def _format_result(result, state, expectation, title, turn_number):
    _validate_result(result, expectation, title, turn_number)
    lines = [
        f"**Assistant:** {result['answer'] or '(No validated summary; tables only.)'}",
        "",
        "**Collected state:**",
        "```json",
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True),
        "```",
        "",
        "**Sources:**",
    ]
    sources = result.get("sources") or []
    tables = result.get("tables") or {}
    table_names = list(tables)
    if sources:
        lines.extend(f"- {source}" for source in sources)
    else:
        lines.append("- None (follow-up or declined request)")
    if table_names:
        lines.append(f"- Tables used: {', '.join(table_names)}")

    retrieved_values = []
    fallback_retrieved_values = []
    price_ages = []
    live_found = result.get("source_kind") == "live"
    for csv_text in tables.values():
        reader = csv.DictReader(StringIO(csv_text))
        columns = set(reader.fieldnames or [])
        for row in reader:
            for column in (
                "hotel_price_retrieved_at",
                "hotel_prices_latest_retrieval",
            ):
                if row.get(column):
                    retrieved_values.append(row[column])
            if (
                "retrieved_at" in columns
                and ({"hotel_key", "price_per_night"} & columns)
                and row.get("retrieved_at")
            ):
                fallback_retrieved_values.append(row["retrieved_at"])
            for column in (
                "cache_age_seconds",
                "hotel_cache_age_seconds",
                "hotel_price_max_age_seconds",
            ):
                try:
                    price_ages.append(float(row[column]))
                except (KeyError, TypeError, ValueError):
                    continue
            for column in ("price_status", "hotel_price_status"):
                if "live" in (row.get(column) or "").lower():
                    live_found = True

    if not retrieved_values:
        retrieved_values = fallback_retrieved_values
    retrieved_at = max(retrieved_values) if retrieved_values else None
    price_age = result.get("price_age")
    if price_age is None and price_ages:
        price_age = max(price_ages)
    if retrieved_at:
        lines.append(f"- Latest hotel price retrieval: {retrieved_at}")
    if live_found:
        lines.append("- Hotel prices: live")
    elif price_age is not None:
        lines.append(f"- Hotel prices: cached, {price_age / 3600:.1f} hours old")
    elif any("hotel" in source.lower() for source in sources):
        lines.append("- Hotel prices: no matching cached price timestamp available")
    return lines


def main():
    if not os.getenv("GROQ_API_KEY"):
        print(
            "ERROR: GROQ_API_KEY is missing. Add it to the repository .env file "
            "and rerun scripts/make_transcripts.py.",
            file=sys.stderr,
        )
        raise SystemExit(2)

    if os.getenv("SAFESTAY_DEBUG") == "1" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")

    import src.common.llm as llm
    import src.t5_assistant as assistant

    if assistant.chat is not llm.chat:
        raise RuntimeError("The assistant is not using src.common.llm.chat")

    today = date.today()
    stay_date = (today + timedelta(days=14)).isoformat()
    conversations = _conversations(stay_date)

    lines = [
        "# SafeStay assistant transcripts",
        "",
        f"Generated: {today.isoformat()}",
        "",
        "Mode: real Groq LLM via src.common.llm.chat; normal request cache and provider throttling enabled.",
        "",
    ]

    for conversation_number, conversation in enumerate(conversations, start=1):
        state = {}
        lines.extend([
            f"## Conversation {conversation_number}: {conversation['title']}",
            "",
        ])
        for turn_number, (user_message, expectation) in enumerate(
            conversation["turns"],
            start=1,
        ):
            lines.extend([
                f"### Turn {turn_number}",
                "",
                f"**User:** {user_message}",
                "",
            ])
            result = assistant.process_request(
                user_message,
                state=state,
                today=today,
            )
            lines.extend(
                _format_result(
                    result,
                    state,
                    expectation,
                    conversation["title"],
                    turn_number,
                )
            )
            lines.append("")

    output = ROOT / "outputs" / "t5_transcripts.md"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"Wrote {len(conversations)} conversations to {output}")


if __name__ == "__main__":
    main()

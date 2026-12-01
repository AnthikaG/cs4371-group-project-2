"""Print raw LLM replies for a fixed set of parser requests."""

import os
import sys
from datetime import date
from pathlib import Path
from typing import Any, Dict

os.environ["SAFESTAY_NO_CACHE"] = "1"

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import t5_assistant


REQUESTS = (
    "I'm visiting Seattle in July. Which areas had the most reported incidents that month?",
    "Find me a hotel near Pike Place Market for three nights from 2027-01-08 for 2 guests under $200 and show cheaper ones nearby.",
    "Compare Booking.com and Agoda prices for the cheapest three hotels in Seattle from 2026-12-20 for 1 night, 1 guest, under $200.",
    "Which neighbourhoods saw incidents rise the most in December?",
    "What's the weather in Seattle in July?",
)


def main() -> int:
    original_chat = t5_assistant.chat
    capture: Dict[str, Any] = {
        "system_printed": False,
        "request": "",
        "request_printed": False,
        "attempt": 0,
    }

    def print_raw_reply(system: str, user: str, *args: Any, **kwargs: Any) -> str:
        if not capture["system_printed"]:
            print("System prompt (exactly as sent):")
            print(system)
            print()
            capture["system_printed"] = True
        if not capture["request_printed"]:
            print(f"Request: {capture['request']}")
            capture["request_printed"] = True
        capture["attempt"] += 1
        reply = original_chat(system, user, *args, **kwargs)
        print(f"Raw LLM reply (attempt {capture['attempt']}):")
        print(reply)
        print()
        return reply

    t5_assistant.chat = print_raw_reply
    failed = False
    try:
        for request in REQUESTS:
            capture["request"] = request
            capture["request_printed"] = False
            capture["attempt"] = 0
            try:
                t5_assistant.parse_request(
                    request,
                    state={},
                    today=date.today(),
                    persist=False,
                )
            except Exception as exc:
                failed = True
                print(f"Parser/LLM error: {type(exc).__name__}: {exc}")
                print()
    finally:
        t5_assistant.chat = original_chat

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

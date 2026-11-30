"""CLI runner for the SafeStay assistant."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.t5_assistant import load_state, process_request, save_state


def main() -> int:
    parser = argparse.ArgumentParser(description="Try one SafeStay Seattle assistant request")
    parser.add_argument("request", nargs="*", help="Request text")
    parser.add_argument("--today", help="Resolve relative dates against YYYY-MM-DD")
    args = parser.parse_args()

    if args.request:
        message = " ".join(args.request)
    else:
        message = input("SafeStay request: ").strip()
    if not message:
        parser.error("A request is required")

    today = date.fromisoformat(args.today) if args.today else date.today()
    state = load_state()
    response = process_request(message, state=state, today=today)
    save_state(state)
    print(json.dumps(response, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

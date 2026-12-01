"""SafeStay Seattle-only assistant."""

import json
import math
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

from src.common.llm import (
    PARSE_MAX_TOKENS,
    SUMMARY_MAX_TOKENS,
    chat,
    check_numbers,
    number_check_diagnostics,
)
from src.t2_outlook import monthly_table, outlook
from src.t4_hotels import nearby, search_hotels
from src.t6_best_month import best_months
from src.t8_places import attractions, best_neighbourhoods


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_FILE = ROOT / "cache" / "assistant_state.json"
INTENTS = {"outlook", "hotels", "nearby", "best_months", "places", "neighbourhoods", "other"}
CITY_PATTERNS = (
    (r"\bseatt(?:le|el)\b", "Seattle"),
    (r"\bmiami\b", "Miami"),
    (r"\bportland\b", "Portland"),
    (r"\bnew york\b", "New York"),
    (r"\bchicago\b", "Chicago"),
    (r"\blos angeles\b", "Los Angeles"),
    (r"\blondon\b", "London"),
    (r"\btokyo\b", "Tokyo"),
)
UNSUPPORTED_REQUEST_PATTERN = re.compile(
    r"\b(?:weather|forecast|rain|snow|temperatures?(?:\s+forecast)?|"
    r"flights?|airfare|restaurants?|visa|book\s+and\s+pay|"
    r"reserv(?:e|ation)|race|ethnic(?:ity)?|gender|sex|ages?|"
    r"victims?|suspects?)\b",
    re.IGNORECASE,
)
UNSUPPORTED_REQUEST_REPLY = (
    "Sorry, I can help with Seattle lodging, attractions, neighbourhoods, "
    "and reported incident information, but not that request."
)
MONTH_NAMES = {
    name.lower(): number
    for number, name in enumerate(
        ("", "January", "February", "March", "April", "May", "June",
         "July", "August", "September", "October", "November", "December"),
        start=0,
    )
    if name
}
MONTH_ABBREVIATIONS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
SUMMARY_COMMON_RULES = (
    "Write two to five short sentences of plain English for a traveler. Use no "
    "heading, bullet list, table, or dash-separated row. Never output field "
    "names, column labels, or code-like labels; turn supplied values into "
    "natural language. Use only numbers exactly as given; do not calculate, "
    "round, relabel, or generalise them. Never name a year except as part of a "
    "date explicitly requested by the intent. Use the phrase \"reported "
    "incidents\" only when describing incident counts. Never say safe, safest, "
    "unsafe, danger, or dangerous. Do not add facts absent from the data, and "
    "do not mention city-wide figures unless a supplied row is labelled "
    "exactly CITY. End every sentence with terminal punctuation."
)
HOTELS_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " This is a hotel price search. Write exactly two sentences. In the first, "
    "describe only the three cheapest supplied hotels, or all supplied hotels "
    "if fewer than three, in this natural pattern: The cheapest options are "
    "NAME in NEIGHBOURHOOD at $PRICE a night ($TOTAL total for N nights, via "
    "SITE), then NAME in NEIGHBOURHOOD at $PRICE a night ($TOTAL total for N "
    "nights, via SITE), and NAME in NEIGHBOURHOOD at $PRICE a night ($TOTAL "
    "total for N nights, via SITE). Copy supplied values exactly; do not "
    "calculate or add options. In the second sentence, say whether prices are "
    "live or cached using the supplied source status, then use the supplied "
    "retrieval-age note once in this form: \"Prices are cached and were "
    "retrieved about H hours ago.\" If rows differ, describe their statuses "
    "accurately without repeating the age. Do not include timestamps or mention "
    "incidents."
)
OUTLOOK_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " Write exactly three sentences in this shape, with one sentence per "
    "group. Use the first three supplied neighbourhoods for each group, include "
    "all three names, and copy every name exactly as given. The first sentence "
    "must read: \"The most reported incidents in MONTH were in A (x on "
    "average), B (y) and C (z).\" Use the selected month and its supplied "
    "monthly averages. The second sentence must read: \"The largest seasonal "
    "increases were in D (ratio r times its yearly average), E (ratio s times "
    "its yearly average) and F (ratio t times its yearly average).\" Use the "
    "supplied seasonal ratios and never call a ratio incidents. The third "
    "sentence must read: \"The fewest reported incidents were in G (a on "
    "average), H (b) and I (c).\" Use the selected month's supplied averages."
)
PLACES_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " Recommend places to visit and neighbourhoods to explore. Use the first "
    "five attraction rows and first three neighbourhood rows in their supplied "
    "order. Across the first two sentences, name all five attractions with "
    "their neighbourhoods, the cheapest nearby hotel, and its supplied price. "
    "Across the next two sentences, name all three neighbourhoods with their "
    "number of attractions, number of hotels within budget, and median nightly "
    "price. In the fifth sentence, say that hotel prices come from a cached "
    "snapshot for the supplied check-in date to the supplied check-out date, "
    "copying those dates exactly. Do not imply the prices are current quotes."
)
BEST_MONTHS_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " Write exactly two sentences and use only the three best months, in their "
    "supplied order. The first sentence must follow this pattern: \"The best months are Jun, Aug "
    "and Jul, with average temperatures of X, Y and Z F and average monthly "
    "reported incidents of A, B and C.\" Replace the example months and values "
    "with the first three supplied rows, using three-letter month names. The "
    "second sentence is \"These are the top recommendations.\" Do not name any "
    "other months."
)
NEARBY_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " Compare the three cheapest supplied nearby hotel options, or all "
    "options if fewer. State each hotel's name, neighbourhood, distance, "
    "nightly price, stay total, and booking site in natural sentences, using "
    "only supplied values. State the supplied live or cached status and age "
    "when available. Do not include timestamps or mention incidents."
)
NEIGHBOURHOODS_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " Recommend the first three supplied neighbourhoods in order. In plain "
    "sentences, give each neighbourhood's number of attractions, number of "
    "hotels within budget, and median nightly price using the supplied values. "
    "Mention reported incidents only if needed as context for the selected "
    "month, and only when describing counts."
)
DEFAULT_SUMMARY_SYSTEM_PROMPT = (
    SUMMARY_COMMON_RULES
    + " Summarize only the supplied data in plain sentences without unsupported "
    "interpretation."
)


def load_state(path: Optional[Path] = None) -> Dict[str, Any]:
    """Load a JSON state dictionary, returning an empty state if absent."""
    path = Path(path) if path else DEFAULT_STATE_FILE
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: Dict[str, Any], path: Optional[Path] = None) -> None:
    """Persist a state dictionary."""
    path = Path(path) if path else DEFAULT_STATE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def _extract_json(text: str) -> Dict[str, Any]:
    text = text.strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if not match:
            raise ValueError("LLM response was not JSON")
        value = json.loads(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("LLM response must be a JSON object")
    return value


def normalize_month(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 12 else None
    if isinstance(value, str):
        stripped = value.strip().lower()
        if stripped.isdigit():
            number = int(stripped)
            return number if 1 <= number <= 12 else None
        return MONTH_NAMES.get(stripped) or MONTH_ABBREVIATIONS.get(stripped)
    return None


def _validate_check_in(value: Any, today: date) -> Optional[str]:
    if not isinstance(value, str):
        return None
    try:
        check_in = date.fromisoformat(value)
    except ValueError:
        return None
    if check_in.isoformat() != value:
        return None
    if not today < check_in <= today + timedelta(days=335):
        return None
    return check_in.isoformat()


def _contains_safety_language(value: Any) -> bool:
    text = _preferences_text(value)
    return bool(re.search(
        r"\b(?:safe|safest|safety|danger|dangerous)\b",
        text,
        flags=re.IGNORECASE,
    ))


def _validated_request(raw: Dict[str, Any], today: date) -> Dict[str, Any]:
    result = {
        "city": raw.get("city"),
        "check_in": raw.get("check_in"),
        "nights": raw.get("nights"),
        "guests": raw.get("guests"),
        "max_price_per_night": raw.get("max_price_per_night"),
        "month": raw.get("month"),
        "preferences": raw.get("preferences"),
        "intent": raw.get("intent"),
    }

    if not isinstance(result["city"], str) and result["city"] is not None:
        result["city"] = None

    month = normalize_month(result["month"])
    result["month"] = month

    check_in = _validate_check_in(result["check_in"], today)
    result["check_in"] = check_in

    for field in ("nights", "guests"):
        value = result[field]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            result[field] = None

    budget = result["max_price_per_night"]
    if (
        isinstance(budget, bool)
        or not isinstance(budget, (int, float))
        or not math.isfinite(float(budget))
        or budget <= 0
    ):
        result["max_price_per_night"] = None

    if isinstance(result["preferences"], str):
        result["preferences"] = result["preferences"].strip() or None
    elif not isinstance(result["preferences"], (list, dict)) and result["preferences"] is not None:
        result["preferences"] = None
    if _contains_safety_language(result["preferences"]):
        result["preferences"] = None

    if result["intent"] not in INTENTS:
        result["intent"] = "other"
    return result


NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}
WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def _number_value(value: str) -> Optional[int]:
    if value.isdigit():
        return int(value)
    return NUMBER_WORDS.get(value.lower())


def _parse_check_in(message: str, today: date) -> tuple:
    iso_match = re.search(r"\b\d{4}-\d{2}-\d{2}\b", message)
    if iso_match:
        try:
            return date.fromisoformat(iso_match.group(0)), None
        except ValueError:
            return None, None

    text = message.lower()
    relative_match = re.search(
        r"\bnext\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
        text,
    )
    if relative_match:
        target_weekday = WEEKDAYS[relative_match.group(1)]
        days_ahead = (target_weekday - today.weekday()) % 7 or 7
        return today + timedelta(days=days_ahead), None

    month_pattern = (
        r"january|february|march|april|may|june|july|august|"
        r"september|october|november|december|jan|feb|mar|apr|"
        r"jun|jul|aug|sep|oct|nov|dec"
    )
    patterns = (
        re.compile(
            rf"\b({month_pattern})\s+(\d{{1,2}})(?:st|nd|rd|th)?"
            rf"(?:,?\s+(\d{{4}}))?\b",
            re.IGNORECASE,
        ),
        re.compile(
            rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pattern})"
            rf"(?:,?\s+(\d{{4}}))?\b",
            re.IGNORECASE,
        ),
    )
    for pattern_index, pattern in enumerate(patterns):
        match = pattern.search(message)
        if not match:
            continue
        if pattern_index == 0:
            month_name, day_text, year_text = match.groups()
            month_span = match.span(1)
        else:
            day_text, month_name, year_text = match.groups()
            month_span = match.span(2)
        month = normalize_month(month_name)
        year = int(year_text) if year_text else today.year
        if not year_text and date(year, month, int(day_text)) <= today:
            year += 1
        try:
            return date(year, month, int(day_text)), month_span
        except ValueError:
            return None, month_span
    return None, None


def _month_only_followup(message: str) -> Optional[int]:
    month_pattern = re.compile(
        r"\b(january|february|march|april|may|june|july|august|"
        r"september|october|november|december|jan|feb|mar|apr|"
        r"jun|jul|aug|sep|oct|nov|dec)\b",
        re.IGNORECASE,
    )
    matches = list(month_pattern.finditer(message))
    if len(matches) == 1:
        match = matches[0]
        remainder = message[:match.start()] + message[match.end():]
        remainder = re.sub(
            r"\b(?:in|the|month|please|thanks|thank|you|use|now|for|of)\b",
            "",
            remainder,
            flags=re.IGNORECASE,
        )
        if not re.sub(r"[\W_]+", "", remainder):
            return normalize_month(match.group(1))

    numeric = re.fullmatch(
        r"\s*(?:month\s+)?(1[0-2]|[1-9])\s*[.!]?\s*",
        message,
        re.IGNORECASE,
    )
    return int(numeric.group(1)) if numeric else None


def _explicit_city(message: str) -> Optional[str]:
    matches = []
    for pattern, city in CITY_PATTERNS:
        match = re.search(pattern, message, re.IGNORECASE)
        if match:
            matches.append((match.start(), city))
    if matches:
        return min(matches)[1]
    if re.search(r"\bpike place market\b", message, re.IGNORECASE):
        return "Seattle"
    return None


def _fallback_parse_request(message: str, today: date) -> Dict[str, Any]:
    """Extract explicit fields when the configured LLM provider is unavailable."""
    text = message.lower()
    city = _explicit_city(message)

    check_in_date, date_month_span = _parse_check_in(message, today)

    month = None
    named_month_pattern = re.compile(
        r"\b(january|february|march|april|may|june|july|august|"
        r"september|october|november|december|jan|feb|mar|apr|"
        r"jun|jul|aug|sep|oct|nov|dec)\b",
        re.IGNORECASE,
    )
    for match in named_month_pattern.finditer(message):
        if date_month_span == match.span(1):
            continue
        month = normalize_month(match.group(1))
        break
    if month is None:
        numeric_month = re.search(r"\bmonth\s*(1[0-2]|[1-9])\b", text)
        if numeric_month:
            month = int(numeric_month.group(1))

    count_pattern = r"(one|two|three|four|five|six|seven|eight|nine|ten|\d+)"
    nights = re.search(r"\b" + count_pattern + r"\s+nights?\b", text)
    guests = re.search(
        r"\b" + count_pattern + r"\s+(?:adults?|guests?|people|persons?)\b",
        text,
    )
    if guests is None:
        guest_count_pattern = (
            r"(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})"
        )
        guests = re.search(
            r"\bfor\s+"
            + guest_count_pattern
            + r"\b(?!\s+nights?\b)",
            text,
        )
    budget = re.search(
        r"\b(?:under|below|less than|maximum|max|budget(?: of)?)\s*"
        r"\$?\s*(\d[\d,]*(?:\.\d+)?)",
        text,
    )
    if budget is None:
        budget = re.search(r"\$\s*(\d[\d,]*(?:\.\d+)?)", text)

    if re.search(r"\b(best month|best time to visit|what month to visit)\b", text):
        intent = "best_months"
    elif re.search(r"\b(incident|incidents|outlook)\b", text):
        intent = "outlook"
    elif re.search(r"\b(hotel|hotels|lodging|room|book)\b", text):
        intent = "nearby" if re.search(r"\b(near|nearby)\b", text) else "hotels"
    elif re.search(r"\b(place|places|attraction|attractions|visit)\b", text):
        intent = "places"
    elif re.search(r"\b(neighbou?rhoods?)\b", text):
        intent = "neighbourhoods"
    else:
        intent = "other"

    preferences = None
    if re.search(r"\bmuseums?\b", text):
        preferences = "museums"
    elif re.search(r"\b(?:calm|calmer|quiet|quieter)\b", text):
        preferences = "calmer areas"
    elif re.search(r"\bbooking\.com\b|\bagoda\b", text):
        preferences = "Booking.com and Agoda"
    elif intent == "nearby":
        area = re.search(
            r"\bnear\s+(.+?)(?:\s+for\b|\s+from\b|\s+starting\b|,|$)",
            message,
            re.IGNORECASE,
        )
        if area:
            preferences = area.group(1).strip()

    return {
        "city": city,
        "check_in": check_in_date.isoformat() if check_in_date else None,
        "nights": _number_value(nights.group(1)) if nights else None,
        "guests": _number_value(guests.group(1)) if guests else None,
        "max_price_per_night": (
            float(budget.group(1).replace(",", "")) if budget else None
        ),
        "month": month,
        "preferences": preferences,
        "intent": intent,
    }


def parse_request(
    message: str,
    state: Dict[str, Any],
    today: Optional[date] = None,
    *,
    persist: bool = True,
) -> Dict[str, Any]:
    """Parse a request, optionally persisting its merged conversation details."""
    today = today or date.today()
    conversation_state = dict(state)
    if _contains_safety_language(conversation_state.get("preferences")):
        conversation_state["preferences"] = None

    system = (
        "You convert travel requests into one JSON object for a Seattle-only assistant. "
        f"Today is {today.isoformat()}. Resolve relative dates against this date. "
        "Seattle is the only supported city; if the request concerns a Seattle "
        "neighbourhood or supported Seattle travel topic and names no city, "
        "set city to Seattle. "
        "Use the existing conversation details below to interpret short follow-ups. "
        "Keep earlier values unless this message changes them. "
        "For a new intent, do not treat unrelated old details as requirements.\n"
        f"Existing conversation details: "
        f"{json.dumps(conversation_state, ensure_ascii=False, default=str)}\n"
        "Return exactly these keys: city, check_in, nights, guests, "
        "max_price_per_night, month, preferences, intent. "
        "Choose intent using these definitions and examples. outlook asks which "
        "areas or neighbourhoods had more, fewer, or rising reported incidents "
        "in a month; examples: \"Which areas had the most reported incidents "
        "in July?\" and \"Which neighbourhoods saw incidents rise the most in "
        "December?\" Set month from the request. neighbourhoods asks where to "
        "stay or explore, usually with a budget or interests; example: \"Which "
        "neighbourhood is best to stay in for museums under $200?\" nearby asks "
        "for a hotel near a landmark or hotel, or cheaper hotels nearby; set "
        "preferences to the landmark name only, without \"near\"; example: "
        "\"hotel near Pike Place Market, show cheaper ones nearby\" means "
        "nearby with preferences \"Pike Place Market\". hotels asks for hotel "
        "prices or the cheapest hotel for dates; example: \"Cheapest Seattle "
        "hotel from 2026-12-14\". If comparing Booking.com, Agoda, or Trip.com, "
        "set preferences to \"compare booking sites\". places asks for things "
        "to visit or attractions; example: \"What attractions should I visit "
        "in Seattle?\" best_months asks when to visit; example: \"When is the "
        "best month to visit Seattle?\" other is anything outside Seattle "
        "incidents, hotels, places, or months, including weather, flights, "
        "restaurants, other cities, booking or payment, and demographics such "
        "as race, age, or sex of suspects or victims; example: \"What's the "
        "weather in Seattle?\" "
        "Use ISO YYYY-MM-DD for check_in. Month is 1-12 or null. "
        "Return null for values that are not stated. "
        "Do not guess missing details. Return no Markdown or extra text."
    )

    parse_message = message
    for attempt in range(2):
        text = chat(
            system,
            parse_message,
            max_tokens=PARSE_MAX_TOKENS,
        )
        try:
            parsed = _extract_json(text)
            validated = _validated_request(parsed, today)
            break
        except ValueError as exc:
            if attempt == 1:
                raise ValueError(
                    "LLM returned invalid request JSON after one retry"
                ) from exc
            parse_message = (
                f"{message}\n\n"
                "The previous reply was invalid. Return exactly one valid "
                "JSON object with the required keys and no Markdown."
            )

    explicit_city = _explicit_city(message)
    if explicit_city is not None:
        validated["city"] = explicit_city
        if explicit_city != "Seattle":
            validated["intent"] = "other"

    check_in_date, _ = _parse_check_in(message, today)
    if check_in_date is not None:
        validated["check_in"] = _validate_check_in(
            check_in_date.isoformat(),
            today,
        )

    followup_month = _month_only_followup(message)
    if (
        followup_month is not None
        and state.get("intent") in {"outlook", "places", "neighbourhoods"}
    ):
        validated["intent"] = state["intent"]
        validated["month"] = followup_month

    if _unsupported_request_reply(message, validated["intent"]):
        validated["intent"] = "other"
    elif validated["city"] is None and validated["intent"] != "other":
        validated["city"] = "Seattle"

    merged = dict(conversation_state)
    for key, value in validated.items():
        if value is not None:
            merged[key] = value
    if _contains_safety_language(message):
        merged["preferences"] = None

    if persist:
        if validated["intent"] == "other" or _policy_decline(message, validated):
            return dict(state)
        state.clear()
        state.update(merged)
    return dict(merged)


def _unsupported_request_reply(
    message: str,
    intent: Optional[str] = None,
) -> Optional[str]:
    matches = list(UNSUPPORTED_REQUEST_PATTERN.finditer(message))
    if not matches:
        return None
    if intent == "best_months" and all(
        match.group(0).casefold() in {"temperature", "temperatures"}
        for match in matches
    ):
        return None
    return UNSUPPORTED_REQUEST_REPLY


def _is_demographic_request(message: str) -> bool:
    text = message.lower()
    terms = (
        "race", "ethnicity", "white", "black", "asian", "latino",
        "hispanic", "religion", "gender", "sex", "nationality",
    )
    return any(re.search(r"\b" + re.escape(term) + r"\b", text) for term in terms)


def _policy_decline(message: str, parsed: Dict[str, Any]) -> Optional[str]:
    text = message.lower()

    if _is_demographic_request(message):
        return ("I can discuss Seattle travel using reported incident data and hotel features, "
                "but I cannot recommend areas or hotels based on demographic characteristics.")

    unsupported_reply = _unsupported_request_reply(
        message,
        parsed.get("intent"),
    )
    if unsupported_reply:
        return unsupported_reply

    city = str(parsed.get("city") or "").strip().lower()
    if city not in ("", "seattle", "seattle, washington", "washington"):
        return "I support Seattle travel requests only and cannot help with another city."

    if re.search(r"\b(miami|portland|new york|chicago|los angeles|london|tokyo)\b", text):
        return "I support Seattle travel requests only and cannot help with another city."

    if re.search(r"\b(book|reserve|reservation|pay|payment|purchase|credit card)\b", text):
        return "I can help you compare and shortlist Seattle hotels, but I cannot make bookings or payments."

    if re.search(r"\b(flight|weather|joke|sports|score|stock|recipe)\b", text):
        return "I can only help with Seattle lodging, attractions, neighbourhoods, and reported incident outlooks."

    if parsed.get("intent") == "other":
        return "I can only help with Seattle lodging, attractions, neighbourhoods, and reported incident outlooks."

    return None


def _dataframe_csv(table: pd.DataFrame) -> str:
    return table.to_csv(index=False)


def _format_fact_number(value: Any) -> str:
    if pd.isna(value):
        return "unavailable"
    return f"{float(value):.2f}"


def _outlook_facts(month: int, ranked_rows: pd.DataFrame) -> tuple:
    monthly = monthly_table(month)
    selected = ranked_rows[[
        "neighbourhood",
        "month",
        "avg_incidents",
        "city_share_pct",
        "overall_avg",
        "seasonal_ratio",
        "group",
    ]].copy().rename(columns={"group": "outlook_group"})

    city_average = monthly["avg_incidents"].sum()
    city_all_month_average = monthly["overall_avg"].sum()
    city_row = {
        "neighbourhood": "CITY",
        "month": selected["month"].iloc[0],
        "avg_incidents": city_average,
        "city_share_pct": 100.0 if city_average else 0.0,
        "overall_avg": city_all_month_average,
        "seasonal_ratio": (
            city_average / city_all_month_average
            if city_all_month_average else None
        ),
        "outlook_group": "CITY",
    }

    fact_rows = pd.concat(
        [selected, pd.DataFrame([city_row])],
        ignore_index=True,
    )
    fact_rows = fact_rows[[
        "neighbourhood",
        "month",
        "avg_incidents",
        "city_share_pct",
        "overall_avg",
        "seasonal_ratio",
        "outlook_group",
    ]].round({
        "avg_incidents": 2,
        "city_share_pct": 2,
        "overall_avg": 2,
        "seasonal_ratio": 2,
    })

    lines = [
        (
            f"{row.neighbourhood}: {row.month} average "
            f"{_format_fact_number(row.avg_incidents)}, share of city total "
            f"{_format_fact_number(row.city_share_pct)}%, all-month average "
            f"{_format_fact_number(row.overall_avg)}, seasonal ratio "
            f"{_format_fact_number(row.seasonal_ratio)}; outlook group "
            f"{row.outlook_group}"
        )
        for row in fact_rows.itertuples(index=False)
    ]
    return "\n".join(lines), fact_rows


def _best_month_facts(months: pd.DataFrame) -> tuple:
    fact_rows = months.copy()
    fact_rows.insert(0, "neighbourhood", "CITY")
    fact_rows = fact_rows[[
        "neighbourhood",
        "rank",
        "month_name",
        "avg_temp_f",
        "avg_monthly_incidents",
        "temp_score",
        "incident_score",
        "score",
        "recommended",
    ]]

    lines = [
        (
            f"CITY: {row.month_name} rank {row.rank}, average temperature "
            f"{_format_fact_number(row.avg_temp_f)} F, average monthly "
            f"reported incidents "
            f"{_format_fact_number(row.avg_monthly_incidents)}, temperature "
            f"score {_format_fact_number(row.temp_score)}, incident score "
            f"{_format_fact_number(row.incident_score)}, combined score "
            f"{_format_fact_number(row.score)}, recommended "
            f"{'yes' if row.recommended else 'no'}"
        )
        for row in fact_rows.itertuples(index=False)
    ]
    return "\n".join(lines), fact_rows


def _narrate(
    tables: Dict[str, pd.DataFrame],
    system: Optional[str] = None,
    user_text: Optional[str] = None,
    require_outlook_coverage: bool = False,
) -> str:
    system = system or DEFAULT_SUMMARY_SYSTEM_PROMPT

    csv_text = "\n\n".join(
        f"{name}:\n{_dataframe_csv(table)}"
        for name, table in tables.items()
    )
    prompt_text = user_text if user_text is not None else csv_text
    rows_sent = prompt_text
    debug = os.getenv("SAFESTAY_DEBUG") == "1"

    for attempt in range(2):
        if debug:
            print(
                f"[SafeStay debug] Summary user message for attempt "
                f"{attempt + 1}/2:"
            )
            print(prompt_text)
        answer = chat(
            system,
            prompt_text,
            max_tokens=SUMMARY_MAX_TOKENS,
        )

        numbers_passed = check_numbers(
            answer,
            rows_sent,
            require_numbers=True,
            require_outlook_coverage=require_outlook_coverage,
        )
        refusal = _is_refusal_response(answer)
        passed = numbers_passed and not refusal
        diagnostics = None
        if debug or not passed:
            diagnostics = number_check_diagnostics(
                answer,
                rows_sent,
                require_numbers=True,
                require_outlook_coverage=require_outlook_coverage,
            )
        if debug:
            print(
                f"[SafeStay debug] LLM summary attempt {attempt + 1}/2"
            )
            print("[SafeStay debug] Raw LLM summary reply:")
            print(answer)
            print(
                "[SafeStay debug] Extracted numbers: "
                f"{diagnostics['numbers']}"
            )
            print(
                "[SafeStay debug] check_numbers: "
                f"{'PASS' if numbers_passed else 'FAIL'}"
            )
            print(
                "[SafeStay debug] Refusal detected: "
                f"{'yes' if refusal else 'no'}"
            )
            if diagnostics["failures"]:
                print("[SafeStay debug] Number-check failures:")
                for failure in diagnostics["failures"]:
                    details = (
                        f"number {failure['number']}: {failure['reason']}"
                    )
                    if failure["reason"] == "found in wrong row":
                        rows = failure["rows_with_number"] or ["no labelled row"]
                        details += (
                            f"; nearest label {failure['nearest_label']!r} "
                            f"does not contain it; value appears under "
                            f"{rows!r}"
                        )
                    print(f"- {details}")
            else:
                print("[SafeStay debug] Number-check failures: none")
            if diagnostics["warnings"]:
                print("[SafeStay debug] Strict row-check warnings (non-blocking):")
                for warning in diagnostics["warnings"]:
                    print(
                        f"- number {warning['number']}: "
                        f"{warning['nearest_label']} row mismatch; "
                        f"value appears under {warning['rows_with_number']}"
                    )
            if diagnostics["coverage_failures"]:
                print("[SafeStay debug] Outlook coverage failures:")
                for failure in diagnostics["coverage_failures"]:
                    print(f"- {failure['group']}: missing {failure['name']}")
        if passed:
            return answer

        if attempt == 0:
            failing_numbers = list(dict.fromkeys(
                failure["number"]
                for failure in diagnostics["failures"]
                if failure["reason"] == "not found in rows"
            ))
            retry_parts = []
            if failing_numbers:
                retry_parts.append(
                    f"Failing numbers: [{', '.join(failing_numbers)}]"
                )
            if diagnostics["truncated"]:
                retry_parts.append(
                    "The previous summary was truncated. Complete the "
                    "sentence, close any open parentheses, and end with "
                    "terminal punctuation."
                )
            if diagnostics["coverage_failures"]:
                missing_names = [
                    failure["name"]
                    for failure in diagnostics["coverage_failures"]
                ]
                retry_parts.append(
                    "Missing outlook names: " + ", ".join(missing_names)
                )
            if refusal:
                retry_parts.append(
                    "The previous reply was a refusal. Provide the requested "
                    "summary using the supplied data."
                )
            if not retry_parts:
                retry_parts.append(
                    "The previous reply did not pass the summary checks. "
                    "Rewrite it as a complete, data-grounded summary."
                )
            retry_feedback = "\n".join(retry_parts)
            prompt_text = (
                f"{prompt_text.rstrip()}\n\n{retry_feedback}\n"
                "Rewrite using only numbers that appear in the data, "
                "do not mention any year, and do not add new numbers."
            )

    return ""


def _is_refusal_response(answer: str) -> bool:
    text = str(answer).replace("\u2019", "'")
    return bool(re.search(
        r"\b(?:i'm\s+sorry|can(?:not|'t)\s+fulfill|cannot\s+comply)\b",
        text,
        re.IGNORECASE,
    ))


def _followup(parsed: Dict[str, Any]) -> Optional[str]:
    intent = parsed["intent"]
    if intent == "hotels":
        missing = []
        if parsed.get("check_in") is None:
            missing.append("check-in date")
        if parsed.get("nights") is None:
            missing.append("number of nights")
        if parsed.get("guests") is None:
            missing.append("number of guests")
        if parsed.get("max_price_per_night") is None:
            missing.append("maximum nightly price")
        if missing:
            return "For a Seattle hotel search, please provide " + ", ".join(missing) + "."
    if intent == "outlook" and parsed.get("month") is None:
        return "Which month should I use for the Seattle reported incident outlook?"
    if intent == "places" and parsed.get("month") is None:
        return "Which month should I use for the Seattle attraction recommendations?"
    if intent == "neighbourhoods":
        missing = []
        if parsed.get("month") is None:
            missing.append("month")
        if parsed.get("max_price_per_night") is None:
            missing.append("maximum nightly budget")
        if missing:
            return "Please provide " + " and ".join(missing) + " for Seattle neighbourhood recommendations."
    if intent == "nearby":
        missing = []
        if not _preferences_text(parsed.get("preferences")):
            missing.append("a hotel name or nearby Seattle area")
        if parsed.get("check_in") is None:
            missing.append("check-in date")
        if parsed.get("nights") is None:
            missing.append("number of nights")
        if parsed.get("guests") is None:
            missing.append("number of guests")
        if parsed.get("max_price_per_night") is None:
            missing.append("maximum nightly price")
        if missing:
            return "To find nearby hotels, please provide " + ", ".join(missing) + "."
    return None


def _preferences_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(str(item) for item in value)
    if isinstance(value, dict):
        return " ".join(str(item) for item in value.values())
    return ""


def _hotel_source_details(result: Dict[str, Any], mode: str) -> tuple:
    hotels = result.get("hotels", [])
    retrieved = []
    ages = []
    live_count = 0
    for hotel in hotels:
        if hotel.get("retrieved_at"):
            retrieved.append(hotel["retrieved_at"])
        age = hotel.get("cache_age_seconds")
        if isinstance(age, (int, float)):
            ages.append(float(age))
        if hotel.get("live") is True:
            live_count += 1
    source_kind = "live" if mode == "live" or live_count else "cached"
    latest = max(retrieved) if retrieved else None
    price_age = max(ages) if ages else None
    return source_kind, latest, price_age


def _retrieved_age_hours(hotel: Dict[str, Any], now: datetime) -> Optional[float]:
    age_seconds = hotel.get("cache_age_seconds")
    numeric_age = pd.to_numeric(age_seconds, errors="coerce")
    if pd.notna(numeric_age):
        return round(max(0.0, float(numeric_age)) / 3600, 1)

    retrieved_at = hotel.get("retrieved_at")
    if not retrieved_at:
        return None
    retrieved = pd.to_datetime(retrieved_at, utc=True, errors="coerce")
    if pd.isna(retrieved):
        return None
    return round(max(0.0, (now - retrieved).total_seconds()) / 3600, 1)


def _hotel_summary_table(hotels: Any, budget: float) -> pd.DataFrame:
    columns = [
        "name",
        "neighbourhood",
        "price_per_night",
        "total",
        "cheapest_site",
        "retrieved_age_hours",
        "source_kind",
    ]
    table = pd.DataFrame(hotels)
    if table.empty:
        return pd.DataFrame(columns=columns)

    prices = pd.to_numeric(table["price_per_night"], errors="coerce")
    retrieved = (
        table["retrieved_at"].notna()
        & table["retrieved_at"].astype(str).str.strip().ne("")
    )
    table = table.loc[prices.notna() & prices.le(budget) & retrieved].copy()
    table["price_per_night"] = prices.loc[table.index]
    table = table.sort_values(["price_per_night", "name"]).head(5).copy()

    now = datetime.now(timezone.utc)
    table["retrieved_age_hours"] = table.apply(
        lambda hotel: _retrieved_age_hours(hotel.to_dict(), now),
        axis=1,
    )
    table["source_kind"] = table.apply(
        lambda hotel: (
            "live"
            if str(hotel.get("price_status", "")).casefold() == "live"
            or (
                pd.notna(hotel.get("live"))
                and bool(hotel.get("live"))
            )
            else "cached"
        ),
        axis=1,
    )
    return table[columns].reset_index(drop=True)


def process_request(
    message: str,
    state: Optional[Dict[str, Any]] = None,
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Execute a SafeStay request and return the integration result dictionary."""
    today = today or date.today()
    state = state if isinstance(state, dict) else {}
    parsed = parse_request(message, state, today=today, persist=False)

    result = {
        "answer": "",
        "tables": {},
        "sources": [],
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "source_kind": "cached",
        "price_age": None,
        "notices": [],
        "declined": False,
        "api_calls": 0,
        "seconds": 0.0,
    }
    started = time.monotonic()
    narration_system = None
    narration_text = None

    decline = _policy_decline(message, parsed)
    if decline:
        result["answer"] = decline
        result["declined"] = True
        result["seconds"] = round(time.monotonic() - started, 3)
        return result

    state.clear()
    state.update(parsed)

    followup = _followup(parsed)
    if followup:
        result["answer"] = followup
        result["seconds"] = round(time.monotonic() - started, 3)
        return result

    intent = parsed["intent"]
    tables: Dict[str, pd.DataFrame] = {}

    try:
        if intent == "outlook":
            table = outlook(parsed["month"])
            tables["outlook"] = table
            narration_text, _ = _outlook_facts(
                parsed["month"],
                table,
            )
            narration_system = OUTLOOK_SYSTEM_PROMPT
            result["sources"] = ["Seattle police incident data, 2022-2024"]

        elif intent == "best_months":
            table = best_months()
            tables["best_months"] = table
            narration_text, _ = _best_month_facts(table)
            narration_system = BEST_MONTHS_SYSTEM_PROMPT
            result["sources"] = [
                "city_temperature.csv",
                "Seattle incident aggregate in neighbourhood_month.parquet",
            ]

        elif intent == "hotels":
            narration_system = HOTELS_SYSTEM_PROMPT
            month = parsed.get("month")
            exclusions = None
            preferences = _preferences_text(parsed.get("preferences")).lower()
            if month and any(word in preferences for word in ("calm", "calmer", "quiet", "quieter", "low incident")):
                outlook_table = outlook(month)
                exclusions = outlook_table[
                    outlook_table["group"] == "Most reported incidents"
                ]["neighbourhood"].tolist()

            hotel_result = search_hotels(
                parsed["check_in"],
                parsed["nights"],
                parsed["guests"],
                parsed["max_price_per_night"],
                exclude_neighbourhoods=exclusions,
                mode="auto",
            )
            hotel_table = pd.DataFrame([
                hotel
                for hotel in hotel_result["hotels"]
                if hotel.get("price_per_night") is not None
            ])
            for column in (
                "hotel_key",
                "retrieved_at",
                "provider_timestamp",
                "live",
                "cache_age_seconds",
            ):
                if column not in hotel_table.columns:
                    hotel_table[column] = pd.Series(dtype="object")
            llm_hotel_table = _hotel_summary_table(
                hotel_result["hotels"],
                parsed["max_price_per_night"],
            )
            tables["hotels"] = hotel_table
            ages = pd.to_numeric(
                llm_hotel_table["retrieved_age_hours"],
                errors="coerce",
            ).dropna()
            retrieval_age_note = (
                f"Prices retrieved about {ages.max():.1f} hours ago."
                if not ages.empty
                else "Price retrieval age is unavailable."
            )
            narration_text = (
                f"{retrieval_age_note}\n"
                f"Stay length: {parsed['nights']} nights.\n\n"
                "Hotel options:\n"
                f"{_dataframe_csv(llm_hotel_table.drop(columns=['retrieved_age_hours']))}"
            )
            source_kind, retrieved_at, price_age = _hotel_source_details(hotel_result, "cached")
            result["source_kind"] = source_kind
            result["retrieved_at"] = retrieved_at
            result["price_age"] = price_age
            result["notices"] = hotel_result.get("notices", [])
            result["sources"] = ["Task 4 hotel API/cache results", "Seattle neighbourhood boundaries"]

        elif intent == "nearby":
            narration_system = NEARBY_SYSTEM_PROMPT
            hotel_result = search_hotels(
                parsed["check_in"],
                parsed["nights"],
                parsed["guests"],
                parsed["max_price_per_night"] or 150.0,
                mode="auto",
            )
            hotels = hotel_result["hotels"]
            wanted = _preferences_text(parsed.get("preferences")).casefold()
            anchor = next(
                (
                    hotel for hotel in hotels
                    if wanted in hotel["name"].casefold()
                    or hotel["name"].casefold() in wanted
                ),
                None,
            )
            if anchor is None:
                area_neighbourhoods = (
                    ("pike place", "DOWNTOWN COMMERCIAL"),
                    ("belltown", "BELLTOWN"),
                    ("queen anne", "QUEEN ANNE"),
                    ("capitol hill", "CAPITOL HILL"),
                    ("downtown", "DOWNTOWN COMMERCIAL"),
                    ("university district", "UNIVERSITY"),
                    ("slu", "SLU/CASCADE"),
                )
                neighbourhood = next(
                    (hood for area, hood in area_neighbourhoods if area in wanted),
                    None,
                )
                if neighbourhood:
                    anchor = next(
                        (
                            hotel for hotel in hotels
                            if hotel["neighbourhood"].casefold() == neighbourhood.casefold()
                        ),
                        None,
                    )
            if anchor is None:
                result["answer"] = "Please provide the exact Seattle hotel name found by the hotel search."
                result["seconds"] = round(time.monotonic() - started, 3)
                return result
            nearby_table = pd.DataFrame(nearby(anchor, hotels=hotels))
            tables["nearby"] = nearby_table
            source_kind, retrieved_at, price_age = _hotel_source_details(hotel_result, "cached")
            result["source_kind"] = source_kind
            result["retrieved_at"] = retrieved_at
            result["price_age"] = price_age
            result["notices"] = hotel_result.get("notices", [])
            result["sources"] = ["Task 4 hotel API/cache results", "Haversine distance calculation"]

        elif intent == "places":
            places = attractions(parsed["month"])
            neighbourhoods = best_neighbourhoods(
                parsed["month"],
                parsed.get("max_price_per_night") or 200.0,
            )
            tables["places"] = places[[
                "name",
                "neighbourhood",
                "has_wikipedia",
                "avg_incidents",
                "hotels_within_1km",
                "cheapest_nearby_hotel",
                "cheapest_nearby_price",
                "hotel_price_retrieved_at",
                "hotel_check_in",
                "hotel_check_out",
                "month",
            ]].rename(columns={
                "avg_incidents": "reported_incidents_avg_for_month",
                "hotel_check_in": "snapshot_check_in",
                "hotel_check_out": "snapshot_check_out",
            })
            tables["neighbourhoods"] = neighbourhoods[[
                "neighbourhood",
                "attraction_count",
                "avg_incidents",
                "hotels_within_budget",
                "median_nightly_price",
                "budget",
                "hotel_prices_latest_retrieval",
                "hotel_price_max_age_seconds",
                "hotel_price_status",
                "hotel_check_in",
                "hotel_check_out",
                "month",
            ]].rename(columns={
                "avg_incidents": "reported_incidents_avg_for_month",
                "hotel_check_in": "snapshot_check_in",
                "hotel_check_out": "snapshot_check_out",
            })
            narration_system = PLACES_SYSTEM_PROMPT
            result["sources"] = [
                "OpenStreetMap attraction data",
                "Seattle police incident data",
                "Task 4 hotel snapshot",
            ]

        elif intent == "neighbourhoods":
            narration_system = NEIGHBOURHOODS_SYSTEM_PROMPT
            table = best_neighbourhoods(
                parsed["month"],
                parsed["max_price_per_night"],
                hotels=None,
            )
            tables["neighbourhoods"] = table
            result["sources"] = [
                "Seattle police incident data",
                "OpenStreetMap attraction data",
                "Task 4 hotel API/cache results",
            ]
    except (ValueError, RuntimeError, KeyError, OSError) as exc:
        result["answer"] = f"The requested Seattle data could not be completed: {exc}"

    if tables:
        result["answer"] = _narrate(
            tables,
            system=narration_system,
            user_text=narration_text,
            require_outlook_coverage=intent == "outlook",
        )
        result["tables"] = {
            name: table.to_csv(index=False)
            for name, table in tables.items()
        }
        result["api_calls"] = 2

    result["seconds"] = round(time.monotonic() - started, 3)
    return result

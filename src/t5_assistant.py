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

from src.common.api_usage import count_api_calls
from src.common.llm import (
    PARSE_MAX_TOKENS,
    SUMMARY_MAX_TOKENS,
    chat,
    check_numbers,
    number_check_diagnostics,
)
from src.incident_reports import (
    COUNT,
    common_offences_by_neighbourhood,
    incident_breakdown,
    neighbourhood_incident_totals,
    neighbourhoods_mentioned,
)
from src.t2_outlook import monthly_table, outlook
from src.t4_hotels import DEFAULT_HOTELS, nearby, search_flexible_hotels, search_hotels
from src.t6_best_month import best_months
from src.t8_places import attractions, best_neighbourhoods


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_FILE = ROOT / "cache" / "assistant_state.json"
INTENTS = {
    "outlook", "incidents", "incident_ranking", "hotels", "flexible_hotels", "nearby",
    "best_months", "places", "neighbourhoods", "other",
}
COMBINABLE_ACTIONS = ("outlook", "hotels", "nearby")
PERSON_PRICE = re.compile(r"\b(?:per|a) (?:(one|1) )?(?:person|guest|adult)\b", re.IGNORECASE)
STRICT_BUDGET_TERMS = ("under", "below", "less than", "fewer than")
HOTEL_BUDGET = re.compile(
    rf"\b({'|'.join(STRICT_BUDGET_TERMS)}|up to|within|(?:nightly )?budget(?: of)?|max(?:imum)?)"
    r"\s*(?:\$|USD\s*)?\s*(\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
SPELLED_STRICT_BUDGET = re.compile(
    rf"\b(?:{'|'.join(STRICT_BUDGET_TERMS)})\s+[a-z]+(?:[- ][a-z]+){{0,3}}\s+(?:dollars?|bucks?|usd)\b",
    re.IGNORECASE,
)
FLEXIBLE_HOTEL_FIELDS = (
    "month", "max_price_per_night", "nights", "guests", "per_person", "strictly_under", "hotel_year",
)
INCIDENT_TERMS = re.compile(r"\b(?:incidents?|offen[cs]es?|crimes?)\b", re.IGNORECASE)
INCIDENT_DETAIL_TERMS = re.compile(
    r"\b(?:incident reports?|crime reports?|offen[cs]es?|breakdown|categories|type of|types of|how many)\b",
    re.IGNORECASE,
)
OUTLOOK_TERMS = re.compile(r"\b(?:outlook|most|fewest|least|rise|rising|increase|highest|lowest)\b", re.IGNORECASE)
AREA_TERMS = re.compile(r"\b(?:neighbou?rhoods?|areas?|districts?|parts?)\b", re.IGNORECASE)
OVERALL_TERMS = re.compile(r"\b(?:overall|all years|whole period|full period)\b", re.IGNORECASE)
VAGUE_BOOKING_REQUEST = re.compile(
    r"book\s+me\s+something\s+nice(?:\s+in\s+seattle)?[.!?]*", re.IGNORECASE
)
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
NAMED_MONTH_PATTERN = re.compile(
    r"\b(" + "|".join([*MONTH_NAMES, *MONTH_ABBREVIATIONS]) + r")\b", re.IGNORECASE
)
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

    if not isinstance(result["intent"], str) or result["intent"] not in INTENTS:
        result["intent"] = "other"
    for field in ("per_person", "strictly_under"):
        if isinstance(raw.get(field), bool):
            result[field] = raw[field]
    hotel_year = raw.get("hotel_year")
    if type(hotel_year) is int and 1900 <= hotel_year <= 2099:
        result["hotel_year"] = hotel_year
    location = raw.get("incident_neighbourhood")
    if isinstance(location, str) and location.strip():
        result["incident_neighbourhood"] = location.strip()
    actions = raw.get("actions")
    if isinstance(actions, list) and result["intent"] in COMBINABLE_ACTIONS:
        requested = [action for action in COMBINABLE_ACTIONS if action in actions]
        if len(requested) > 1 and result["intent"] in requested:
            result["actions"] = requested
            result["intent"] = "hotels" if "hotels" in requested else "nearby"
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


def _explicit_month(message, date_month_span):
    for match in NAMED_MONTH_PATTERN.finditer(message):
        if date_month_span != match.span(1):
            return normalize_month(match.group(1))
    numeric_month = re.search(r"\bmonth\s*(1[0-2]|[1-9])\b", message, re.IGNORECASE)
    return int(numeric_month.group(1)) if numeric_month else None


def _incident_period(month, year):
    period = str(year) if year else "2022–2024"
    if not month:
        return period
    month_name = date(2000, month, 1).strftime("%B")
    return f"{month_name} {period}" if year else f"{month_name} across {period}"


def _apply_flexible_hotel_scope(message, state, request, check_in_date):
    if request.get("actions"):
        return False
    if check_in_date:
        if request["intent"] == "flexible_hotels":
            request["intent"] = "hotels"
        return False

    month = _explicit_month(message, None) or request.get("month")
    amount = HOTEL_BUDGET.search(message)
    month_search = (
        request["intent"] == "hotels" and request.get("check_in") is None
        and month is not None and (amount is not None or request.get("max_price_per_night") is not None)
    )
    if request["intent"] != "flexible_hotels" and not month_search:
        return False

    if amount:
        budget = float(amount.group(2).replace(",", ""))
        if request.get("max_price_per_night") is None and math.isfinite(budget) and budget > 0:
            request["max_price_per_night"] = budget
        if budget == request.get("max_price_per_night"):
            request["strictly_under"] = amount.group(1).casefold() in STRICT_BUDGET_TERMS
    elif SPELLED_STRICT_BUDGET.search(message):
        request["strictly_under"] = True

    if "per_person" not in request:
        person_price = PERSON_PRICE.search(message)
        if person_price:
            request["per_person"] = True
            if person_price.group(1):
                request["guests"] = 1
        elif re.search(r"\bper room\b", message, re.IGNORECASE):
            request["per_person"] = False
        elif request["intent"] == state.get("intent") == "flexible_hotels":
            request["per_person"] = bool(state.get("per_person"))
    month_year = re.search(
        NAMED_MONTH_PATTERN.pattern + r"\s+((?:19|20)\d{2})\b", message, re.IGNORECASE
    )
    if month_year:
        request["hotel_year"] = int(month_year.group(2))
    request.update(intent="flexible_hotels", check_in=None, month=month)
    return True


def _apply_incident_ranking(message, state, request, date_month_span, followup_month):
    if request.get("actions") or re.search(r"\bhotels?\b", message, re.IGNORECASE):
        return False
    explicit_month = _explicit_month(message, date_month_span)
    overall = bool(OVERALL_TERMS.search(message))
    safety_question = AREA_TERMS.search(message) and re.search(r"\bsafest\b", message, re.IGNORECASE)
    lowest_overall = (
        AREA_TERMS.search(message)
        and INCIDENT_TERMS.search(message)
        and re.search(r"\b(?:fewest|lowest|least)\b", message, re.IGNORECASE)
        and not re.search(r"\b(?:most|highest)\b", message, re.IGNORECASE)
        and not explicit_month
    )
    following_up = state.get("intent") == "incident_ranking" and (followup_month or overall)
    if not (safety_question or lowest_overall or following_up):
        return False

    years = set(re.findall(r"\b(?:19|20)\d{2}\b", message))
    year = int(next(iter(years))) if len(years) == 1 else None
    month = explicit_month or (followup_month if following_up and not overall else None)
    request.update(intent="incident_ranking", month=month, incident_year=year)
    return True


def _apply_incident_scope(message, state, request, date_month_span):
    if request["intent"] not in {"outlook", "incidents", "other"} or request.get("actions"):
        return
    about_incidents = bool(INCIDENT_TERMS.search(message))
    continuing = state.get("intent") == "incidents" and not about_incidents
    if not (about_incidents or continuing or request["intent"] == "incidents"):
        return

    mentioned = neighbourhoods_mentioned(message)
    years = set(re.findall(r"\b(?:19|20)\d{2}\b", message))
    explicit_month = _explicit_month(message, date_month_span)
    location = request.get("incident_neighbourhood")
    wants_breakdown = bool(INCIDENT_DETAIL_TERMS.search(message) and not OUTLOOK_TERMS.search(message))
    if (
        request["intent"] != "incidents"
        and not (about_incidents and (mentioned or location or wants_breakdown))
        and not (continuing and (mentioned or explicit_month or years))
    ):
        return

    citywide = re.search(r"\b(?:citywide|city-wide|across seattle|all seattle|all neighbourhoods)\b", message, re.IGNORECASE)
    if mentioned:
        location = " or ".join(mentioned)
    elif citywide or (location and location.casefold() in {"seattle", "seattle, washington"}):
        location = None
    elif continuing and location is None:
        location = state.get("incident_neighbourhood")

    year = int(next(iter(years))) if len(years) == 1 else None
    month = explicit_month or request.get("month")
    if continuing:
        month = month or state.get("month")
        if not years:
            year = state.get("incident_year")
    request.update(intent="incidents", incident_neighbourhood=location, incident_year=year, month=month)


def _fallback_parse_request(message: str, today: date) -> Dict[str, Any]:
    """Extract explicit fields when the configured LLM provider is unavailable."""
    text = message.lower()
    city = _explicit_city(message)
    check_in_date, date_month_span = _parse_check_in(message, today)
    month = _explicit_month(message, date_month_span)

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
        "Use the existing conversation details below to interpret follow-ups. "
        "On a follow-up, keep earlier values unless this message changes them. "
        "For a new standalone request, leave unstated details null, even for the same intent.\n"
        f"Existing conversation details: "
        f"{json.dumps(conversation_state, ensure_ascii=False, default=str)}\n"
        "Return these base keys: city, check_in, nights, guests, "
        "max_price_per_night, month, preferences, intent. When asking for incident "
        "reports, offence types, category counts, or incidents in a named neighbourhood, "
        "use intent incidents. Also return incident_neighbourhood with the location as "
        "the user wrote it, or null for city-wide counts. Keep the location for a "
        "short month or year follow-up. Leave month null unless requested. "
        "For a request that explicitly "
        "combines two or more of outlook, hotels, and nearby, also return an actions "
        "array of those requested intents, including the main intent. Keep the combined "
        "actions when the message only supplies missing stay details. An outlook plus a "
        "cheapest-hotel search plus alternatives near that hotel uses all three actions. "
        "A hotel search near a landmark is nearby alone unless a separate overall "
        "hotel search is requested. Preserve a named hotel or landmark in preferences. "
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
        "hotel from 2026-12-14\". Use flexible_hotels for a hotel search where the user "
        "leaves the check-in day up to us or asks for offers across a month without a specific day. "
        "Infer flexibility from meaning, including requests to pick the cheapest dates. "
        "For flexible_hotels, leave check_in null and return month when known. Also return hotel_year "
        "as an integer if the year was requested or can be resolved from a relative phrase, else null. "
        "Treat a solo traveler or a room just for the speaker as 1 guest. A rate per guest by itself "
        "does not specify the group size. Convert monetary amounts written in words to numbers. "
        "Every flexible_hotels object must include per_person and strictly_under. Set per_person "
        "true for a budget per traveler and false for a room budget or if a standalone request gives "
        "no unit. Keep the previous unit for follow-ups that only change the amount, dates, or "
        "guest count. Set strictly_under true for 'under', 'less than', or 'fewer than' a budget "
        "and false for an inclusive limit like 'up to'. "
        "For example, 'Pick whatever December stay fits forty-five bucks a night for just me' asks for "
        "flexible_hotels, month 12, guests 1, and max_price_per_night 45. Keep flexible_hotels for "
        "follow-ups to a flexible search unless the user changes tasks or supplies a specific day. "
        "If comparing Booking.com, Agoda, or Trip.com, "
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

    check_in_date, date_month_span = _parse_check_in(message, today)
    if check_in_date is not None:
        validated["check_in"] = _validate_check_in(
            check_in_date.isoformat(),
            today,
        )

    followup_month = _month_only_followup(message)
    if (
        followup_month is not None
        and state.get("intent") in {"outlook", "incidents", "places", "neighbourhoods"}
    ):
        validated["intent"] = state["intent"]
        validated["month"] = followup_month

    if _unsupported_request_reply(message, validated["intent"]):
        validated["intent"] = "other"
        validated["preferences"] = None
        if validated["month"] is None:
            validated["month"] = _explicit_month(message, date_month_span)
    else:
        if explicit_city in (None, "Seattle"):
            if not _apply_flexible_hotel_scope(message, state, validated, check_in_date):
                if not _apply_incident_ranking(message, state, validated, date_month_span, followup_month):
                    _apply_incident_scope(message, state, validated, date_month_span)
        if VAGUE_BOOKING_REQUEST.fullmatch(message.strip()):
            validated.update(city="Seattle", intent="hotels")
        elif validated["city"] is None and validated["intent"] != "other":
            validated["city"] = "Seattle"

    merged = dict(conversation_state)
    if (
        validated["intent"] in {"hotels", "nearby"}
        and validated.get("month") is None
        and state.get("intent") not in {"hotels", "nearby"}
    ):
        merged.pop("month", None)
    if not (
        state.get("actions")
        and validated["intent"] in state["actions"]
        and _followup(state)
    ):
        merged.pop("actions", None)
    for key, value in validated.items():
        if value is not None:
            merged[key] = value
    if validated["intent"] == "flexible_hotels":
        merged.pop("check_in", None)
        for key in FLEXIBLE_HOTEL_FIELDS:
            merged[key] = validated.get(key)
    else:
        for key in ("per_person", "strictly_under", "hotel_year"):
            merged.pop(key, None)
    if validated["intent"] == "incidents":
        for key in ("incident_neighbourhood", "incident_year", "month"):
            merged[key] = validated.get(key)
    else:
        merged.pop("incident_neighbourhood", None)
        if validated["intent"] == "incident_ranking":
            merged["month"] = validated.get("month")
            merged["incident_year"] = validated.get("incident_year")
        else:
            merged.pop("incident_year", None)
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

    if (
        re.search(r"\b(book|reserve|reservation|pay|payment|purchase|credit card)\b", text)
        and not VAGUE_BOOKING_REQUEST.fullmatch(message.strip())
    ):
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
    actions = parsed.get("actions") or [intent]
    if intent == "incidents":
        location = parsed.get("incident_neighbourhood")
        if location:
            matched = neighbourhoods_mentioned(location)
            if len(matched) > 1:
                return "Which Seattle neighbourhood should I use? " + " or ".join(matched) + "?"
            if not matched:
                return "I couldn’t match that location to a Seattle police neighbourhood. Which neighbourhood should I use?"
    if intent in {"incidents", "incident_ranking"}:
        year = parsed.get("incident_year")
        if year is not None and not 2022 <= year <= 2024:
            return "The incident data covers 2022–2024. Which year in that range should I use?"
    if intent == "flexible_hotels":
        if parsed.get("month") is None:
            return "Which month should I search for Seattle hotel prices?"
        if parsed.get("max_price_per_night") is None:
            return "What’s your maximum nightly budget?"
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
    if (
        "outlook" in actions
        and parsed.get("month") is None
        and not ({"hotels", "nearby"}.intersection(actions) and parsed.get("check_in"))
    ):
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


def _hotel_picks(result, month):
    fields = (
        "name", "neighbourhood", "price_per_night", "cheapest_site", "total",
        "price_status", "retrieved_at", "cache_age_seconds",
    )
    rows = []
    for label, key in (
        ("Cheapest within budget", "cheapest"),
        ("Cheapest outside the five highest-incident neighbourhoods", "cheapest_outside_exclusions"),
    ):
        hotel = result.get(key) or {}
        rows.append({
            "selection": label,
            "outlook_month": date(2000, month, 1).strftime("%B"),
            **{field: hotel.get(field) for field in fields},
            "availability": "Priced option" if hotel else "No qualifying price",
        })
    return pd.DataFrame(rows)


def _flexible_hotel_answer(search, budget, per_person, strictly_under):
    period = search["period"]
    if not search["bookable"]:
        return f"{period} has no future check-in dates within the hotel search window."
    sample = ", ".join(date.fromisoformat(day).strftime("%b %d") for day in search["sampled_dates"])
    scope = f" The additional check-in dates sampled were {sample}." if sample else ""
    if not search["hotels"]:
        return f"No hotel quotes came back for the dates checked in {period}." + scope

    best = search["hotels"][0]
    unit = "per person per night" if per_person else "per room per night"
    limit = "under" if strictly_under else "at or below"
    price_field = "price_per_person_per_night" if per_person else "price_per_night"
    threshold = f"{limit} ${budget:,.2f} {unit}"
    if search["within_budget"]:
        intro = f"I found Seattle hotel quotes in {period} {threshold}."
        label = "The cheapest I found"
    else:
        intro = f"None of the quotes checked in {period} were {threshold}."
        label = "The closest quote I found"
    guests = f"{best['guests']} guest" + ("s sharing" if best["guests"] > 1 else "")
    nights = f"{best['nights']} night" + ("s" if best["nights"] > 1 else "")
    arrival = date.fromisoformat(best["check_in"]).strftime("%b %d")
    departure = date.fromisoformat(best["check_out"]).strftime("%b %d")
    total_field = "total_per_person" if per_person else "total"
    total_unit = "per person" if per_person else "per room"
    return (
        f"{intro} {label} was **{best['name']}** at **${best[price_field]:,.2f} {unit}** "
        f"for {guests}, {arrival} to {departure} ({nights}). "
        f"The full stay was **${best[total_field]:,.2f} {total_unit}** "
        f"on {best['cheapest_site']} ({best['price_status']} quote)." + scope
    )


def _nearby_anchor(hotel_result, wanted, combined):
    hotels = hotel_result["hotels"]
    if wanted:
        match = next(
            (hotel for hotel in hotels
             if wanted in hotel["name"].casefold() or hotel["name"].casefold() in wanted),
            None,
        )
        if match is not None:
            return match
    if combined:
        if re.search(r"\b(?:outside|calmer|quieter|low incident)\b", wanted):
            return hotel_result.get("cheapest_outside_exclusions")
        if re.search(r"\b(?:overall|cheapest)\b", wanted):
            return hotel_result.get("cheapest")
        if not wanted or re.search(r"\b(?:recommend(?:ed|ation)?|that hotel)\b", wanted):
            return hotel_result.get("cheapest_outside_exclusions") or hotel_result.get("cheapest")

    areas = {
        "pike place": "DOWNTOWN COMMERCIAL",
        "belltown": "BELLTOWN",
        "queen anne": "QUEEN ANNE",
        "capitol hill": "CAPITOL HILL",
        "downtown": "DOWNTOWN COMMERCIAL",
        "university district": "UNIVERSITY",
        "slu": "SLU/CASCADE",
    }
    neighbourhood = next((hood for area, hood in areas.items() if area in wanted), None)
    return next(
        (hotel for hotel in hotels if hotel["neighbourhood"].upper() == neighbourhood),
        None,
    )


def process_request(
    message: str,
    state: Optional[Dict[str, Any]] = None,
    today: Optional[date] = None,
    *,
    hotel_limit: int = DEFAULT_HOTELS,
) -> Dict[str, Any]:
    """Execute a SafeStay request and return the integration result dictionary."""
    started = time.monotonic()
    with count_api_calls() as calls:
        result = _process_request(
            message, state if isinstance(state, dict) else {}, today or date.today(), hotel_limit
        )
    result["api_calls"] = sum(calls.values())
    result["api_calls_by_provider"] = dict(calls)
    result["seconds"] = round(time.monotonic() - started, 3)
    return result


def _process_request(message, state, today, hotel_limit):
    result = {
        "answer": "",
        "tables": {},
        "sources": [],
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "source_kind": "cached",
        "price_age": None,
        "notices": [],
        "declined": False,
        "behavior": "answer",
        "number_check": "not_applicable",
        "parsed": {},
        "error": "",
    }
    try:
        parsed = parse_request(message, state, today=today, persist=False)
    except (OSError, RuntimeError, ValueError) as exc:
        result.update(
            answer="I couldn't process that request with the language model. Please try again.",
            behavior="error",
            error=f"Request parsing failed ({type(exc).__name__}).",
        )
        return result
    result["parsed"] = parsed
    narration_system = None
    narration_text = None
    outlook_text = None

    decline = _policy_decline(message, parsed)
    if decline:
        result.update(answer=decline, declined=True, behavior="decline")
        return result

    state.clear()
    state.update(parsed)

    followup = _followup(parsed)
    if followup:
        if VAGUE_BOOKING_REQUEST.fullmatch(message.strip()):
            followup = f"I can help you find and compare hotels. {followup}"
        result.update(answer=followup, behavior="ask_followup")
        return result

    intent = parsed["intent"]
    actions = parsed.get("actions") or [intent]
    tables: Dict[str, pd.DataFrame] = {}

    try:
        month = parsed.get("month")
        if month is None and parsed.get("check_in") and {"hotels", "nearby"}.intersection(actions):
            month = date.fromisoformat(parsed["check_in"]).month
        if "outlook" in actions:
            table = outlook(month)
            try:
                common = common_offences_by_neighbourhood(month)
                table["most_common_offences"] = table["neighbourhood"].map(common).fillna("")
            except FileNotFoundError:
                pass
            tables["outlook"] = table
            outlook_text, _ = _outlook_facts(month, table)
            narration_text = outlook_text
            narration_system = OUTLOOK_SYSTEM_PROMPT
            result["sources"] = ["Seattle police incident data, 2022-2024"]

        if intent == "incidents":
            location = parsed.get("incident_neighbourhood")
            neighbourhood = neighbourhoods_mentioned(location)[0] if location else None
            year = parsed.get("incident_year")
            categories, offences = incident_breakdown(neighbourhood, month, year)
            tables.update(incident_categories=categories, offence_breakdown=offences)
            period = _incident_period(month, year)
            count = int(categories[COUNT].sum())
            result["answer"] = (
                f"**{neighbourhood or 'Seattle'} · {period}**\n\n"
                f"**{count:,} reported incidents** in the cleaned data. "
                "The tables show totals by category and counts for each recorded offence type."
            )
            result["sources"] = ["Seattle police incident data, 2022–2024"]

        elif intent == "incident_ranking":
            year = parsed.get("incident_year")
            ranked = neighbourhood_incident_totals(month, year)
            if ranked.empty:
                result["answer"] = "No Seattle incident records were available for that period."
            else:
                count = int(ranked[COUNT].iloc[0])
                lowest = ranked[ranked[COUNT].eq(count)]
                names = ", ".join(name.title() for name in lowest["neighbourhood"])
                verb = "had" if len(lowest) == 1 else "tied for"
                period = _incident_period(month, year)
                result["answer"] = (
                    f"**{names}** {verb} the fewest reported incidents among Seattle’s "
                    f"police reporting areas in {period}, with **{count:,}**."
                )
                tables["incident_ranking"] = lowest
                result["sources"] = ["Seattle police incident data, 2022–2024"]

        elif intent == "best_months":
            table = best_months()
            tables["best_months"] = table
            narration_text, _ = _best_month_facts(table)
            narration_system = BEST_MONTHS_SYSTEM_PROMPT
            result["sources"] = [
                "city_temperature.csv",
                "Seattle incident aggregate in neighbourhood_month.parquet",
            ]

        elif intent == "flexible_hotels":
            per_person = bool(parsed.get("per_person"))
            strictly_under = bool(parsed.get("strictly_under"))
            budget = parsed["max_price_per_night"]
            search = search_flexible_hotels(
                month, budget,
                year=parsed.get("hotel_year"),
                nights=parsed.get("nights"),
                guests=parsed.get("guests"),
                per_person=per_person,
                strictly_under=strictly_under,
                today=today,
            )
            result["answer"] = _flexible_hotel_answer(search, budget, per_person, strictly_under)
            if search["hotels"]:
                columns = [
                    "name", "neighbourhood", "check_in", "check_out", "nights", "guests",
                    "price_per_night", "total", "cheapest_site", "price_status",
                    "retrieved_at", "cache_age_seconds",
                ]
                if per_person:
                    columns[6:6] = ["price_per_person_per_night", "total_per_person"]
                tables["flexible_hotels"] = pd.DataFrame(search["hotels"])[columns]
            source_kind, retrieved_at, price_age = _hotel_source_details(search, "cached")
            result.update(
                source_kind=source_kind,
                retrieved_at=retrieved_at,
                price_age=price_age,
                notices=search["notices"],
                sources=["Task 4 hotel API/cache results"],
            )

        elif "hotels" in actions or "nearby" in actions:
            exclusions = None
            if "hotels" in actions:
                outlook_table = tables.get("outlook")
                if outlook_table is None:
                    outlook_table = outlook(month)
                exclusions = outlook_table.loc[
                    outlook_table["group"].eq("Most reported incidents"), "neighbourhood"
                ].tolist()
                if not result["sources"]:
                    result["sources"].append("Seattle police incident data, 2022-2024")

            hotel_result = search_hotels(
                parsed["check_in"],
                parsed["nights"],
                parsed["guests"],
                parsed["max_price_per_night"],
                exclude_neighbourhoods=exclusions,
                limit=hotel_limit,
                mode="auto",
            )
            hotels = hotel_result["hotels"]
            source_kind, retrieved_at, price_age = _hotel_source_details(hotel_result, "cached")
            result.update(
                source_kind=source_kind,
                retrieved_at=retrieved_at,
                price_age=price_age,
                notices=hotel_result.get("notices", []),
            )
            result["sources"].extend([
                "Task 4 hotel API/cache results", "Seattle neighbourhood boundaries",
            ])
            priced = [hotel for hotel in hotels if hotel.get("price_per_night") is not None]

            hotel_text = None
            if "hotels" in actions:
                tables["hotels"] = pd.DataFrame(priced)
                tables["hotel_picks"] = _hotel_picks(hotel_result, month)
                llm_hotel_table = _hotel_summary_table(hotels, parsed["max_price_per_night"])
                ages = pd.to_numeric(llm_hotel_table["retrieved_age_hours"], errors="coerce").dropna()
                retrieval_age_note = (
                    f"Prices retrieved about {ages.max():.1f} hours ago."
                    if not ages.empty else "Price retrieval age is unavailable."
                )
                hotel_text = (
                    f"{retrieval_age_note}\n"
                    f"Stay length: {parsed['nights']} nights.\n\n"
                    "Hotel options:\n"
                    f"{_dataframe_csv(llm_hotel_table.drop(columns=['retrieved_age_hours']))}"
                )
                narration_system = HOTELS_SYSTEM_PROMPT
                narration_text = hotel_text
                if priced and llm_hotel_table.empty:
                    result["answer"] = "No quoted hotel fits the nightly budget for this stay."

            nearby_text = None
            if "nearby" in actions and priced:
                wanted = _preferences_text(parsed.get("preferences")).casefold()
                anchor = _nearby_anchor(hotel_result, wanted, "hotels" in actions)
                if anchor is None:
                    result.update(
                        answer="Which Seattle hotel should I use to find nearby alternatives?",
                        behavior="ask_followup",
                    )
                else:
                    alternatives = nearby(anchor, hotels=hotels)
                    if re.search(r"\b(?:budget|cheaper|under|affordable)\b", message, re.IGNORECASE):
                        alternatives = [
                            hotel for hotel in alternatives
                            if hotel.get("price_per_night") is not None
                            and hotel["price_per_night"] <= parsed["max_price_per_night"]
                        ]
                    nearby_table = pd.DataFrame(alternatives)
                    if not nearby_table.empty:
                        nearby_table.insert(0, "anchor_hotel", anchor["name"])
                        nearby_text = "Nearby options:\n" + _dataframe_csv(nearby_table[[
                            "name", "neighbourhood", "distance_km", "price_per_night",
                            "total", "cheapest_site", "price_status",
                        ]].head(5))
                    elif intent == "nearby" and len(actions) == 1:
                        result["answer"] = "No matching nearby hotels were found for this stay."
                    tables["nearby"] = nearby_table
                    result["sources"].append("Haversine distance calculation")
                    narration_system = NEARBY_SYSTEM_PROMPT
                    narration_text = nearby_text

            if not priced:
                result.update(
                    answer="No hotel prices were available for this exact stay and guest count.",
                    behavior="error",
                    error="No hotel price quotes were returned.",
                )
            elif len(actions) > 1:
                picks_text = None
                if "hotel_picks" in tables:
                    picks_text = "Hotel picks:\n" + _dataframe_csv(tables["hotel_picks"].drop(
                        columns=["retrieved_at", "cache_age_seconds"]
                    ))
                narration_text = "\n\n".join(
                    section for section in (outlook_text, picks_text, hotel_text, nearby_text)
                    if section
                )
                narration_system = DEFAULT_SUMMARY_SYSTEM_PROMPT + (
                    " Cover each supplied result section briefly. Describe the two "
                    "hotel picks and nearby results when available. Explain incident "
                    "counts as historical reported incidents."
                )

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
            narration_text = "Neighbourhood recommendations:\n" + _dataframe_csv(table[[
                "neighbourhood", "month", "attraction_count", "avg_incidents",
                "hotels_within_budget", "median_nightly_price",
            ]].head(3))
            result["sources"] = [
                "Seattle police incident data",
                "OpenStreetMap attraction data",
                "Task 4 hotel API/cache results",
            ]
    except (ValueError, RuntimeError, KeyError, OSError) as exc:
        result.update(
            answer="The requested Seattle data could not be completed.",
            behavior="error",
            error=f"Data retrieval failed ({type(exc).__name__}).",
        )

    result["tables"] = {
        name: table.to_csv(index=False)
        for name, table in tables.items()
    }
    if not result["answer"] and any(not table.empty for table in tables.values()):
        try:
            result["answer"] = _narrate(
                tables,
                system=narration_system,
                user_text=narration_text,
                require_outlook_coverage=actions == ["outlook"],
            )
            result["number_check"] = "pass" if result["answer"] else "fail"
        except (ValueError, RuntimeError, OSError) as exc:
            result.update(
                number_check="error",
                error=f"Summary generation failed ({type(exc).__name__}).",
            )
    return result

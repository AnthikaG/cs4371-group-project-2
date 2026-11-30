"""SafeStay Seattle-only assistant."""

import json
import math
import re
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

from src.common.llm import chat, check_numbers
from src.t2_outlook import monthly_table, outlook
from src.t4_hotels import nearby, search_hotels
from src.t6_best_month import best_months
from src.t8_places import attractions, best_neighbourhoods


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATE_FILE = ROOT / "cache" / "assistant_state.json"
INTENTS = {"outlook", "hotels", "nearby", "best_months", "places", "neighbourhoods", "other"}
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
PLACES_SYSTEM_PROMPT = (
    "Recommend places to visit and neighbourhoods to explore in Seattle. "
    "Mention incidents only as context for the selected month, using the "
    "phrase \"reported incidents\". Never rank places by reported incidents. "
    "Never say a place is safe or dangerous. Use only numbers from the tables."
)
LABELLED_FACTS_SYSTEM_PROMPT = (
    "Summarize SafeStay data using only the supplied labelled facts. "
    "Do not compute, relabel, or generalise. Do not mention city-wide figures "
    "unless a row labelled CITY is provided; use the exact label CITY for "
    "those figures. Keep every number attached to "
    "the exact neighbourhood or month row that provides it. Refer to "
    "historical reported incidents as context only."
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


def _fallback_parse_request(message: str, today: date) -> Dict[str, Any]:
    """Extract explicit fields when the configured LLM provider is unavailable."""
    text = message.lower()
    city = None
    city_patterns = (
        (r"\bseatt(?:le|el)\b", "Seattle"),
        (r"\bmiami\b", "Miami"),
        (r"\bportland\b", "Portland"),
        (r"\bnew york\b", "New York"),
        (r"\bchicago\b", "Chicago"),
        (r"\blos angeles\b", "Los Angeles"),
        (r"\blondon\b", "London"),
        (r"\btokyo\b", "Tokyo"),
    )
    for pattern, candidate in city_patterns:
        if re.search(pattern, text):
            city = candidate
            break
    if city is None and re.search(r"\bpike place market\b", text):
        city = "Seattle"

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
    if _contains_safety_language(state.get("preferences")):
        state["preferences"] = None

    system = (
        "You convert travel requests into one JSON object for a Seattle-only assistant. "
        f"Today is {today.isoformat()}. Resolve relative dates against this date. "
        "Use the existing conversation details below to interpret short follow-ups. "
        "Keep earlier values unless this message changes them. "
        "For a new intent, do not treat unrelated old details as requirements.\n"
        f"Existing conversation details: {json.dumps(state, ensure_ascii=False, default=str)}\n"
        "Return exactly these keys: city, check_in, nights, guests, "
        "max_price_per_night, month, preferences, intent. "
        "intent must be one of: outlook, hotels, nearby, best_months, places, "
        "neighbourhoods, other. "
        "Use ISO YYYY-MM-DD for check_in. Month is 1-12 or null. "
        "Return null for values that are not stated. "
        "Do not guess missing details. Return no Markdown or extra text."
    )

    for attempt in range(2):
        try:
            text = chat(system, message)
            parsed = _extract_json(text)
            validated = _validated_request(parsed, today)
            break
        except RuntimeError as exc:
            if str(exc).startswith("Missing API key for "):
                validated = _validated_request(
                    _fallback_parse_request(message, today),
                    today,
                )
                break
            if attempt == 1:
                validated = {
                    "city": None,
                    "check_in": None,
                    "nights": None,
                    "guests": None,
                    "max_price_per_night": None,
                    "month": None,
                    "preferences": None,
                    "intent": "other",
                }
        except (ValueError, json.JSONDecodeError):
            if attempt == 1:
                validated = {
                    "city": None,
                    "check_in": None,
                    "nights": None,
                    "guests": None,
                    "max_price_per_night": None,
                    "month": None,
                    "preferences": None,
                    "intent": "other",
                }

    merged = dict(state)
    for key, value in validated.items():
        if value is not None:
            merged[key] = value
    if _contains_safety_language(message):
        merged["preferences"] = None

    if persist:
        if _policy_decline(message, validated):
            return dict(state)
        state.clear()
        state.update(merged)
    return dict(merged)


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
    selected = ranked_rows.drop_duplicates("neighbourhood").copy()
    groups = ranked_rows.groupby("neighbourhood")["group"].agg(
        lambda values: ", ".join(sorted(set(values)))
    )
    selected["groups"] = selected["neighbourhood"].map(groups)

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
        "groups": "CITY",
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
        "groups",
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
            f"{_format_fact_number(row.seasonal_ratio)}; outlook groups "
            f"{row.groups}"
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
            f"CITY {row.month_name}: rank {row.rank}, average temperature "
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
    validation_rows: Any = None,
) -> str:
    system = system or (
        "Answer the SafeStay question briefly using only the supplied CSV tables. "
        "Do not introduce facts or numbers absent from those tables. "
        "Use the term \"reported incidents\"; never call a place dangerous or safe. "
        "Do not infer personal safety or visitor risk."
    )

    csv_text = "\n\n".join(
        f"{name}:\n{_dataframe_csv(table)}"
        for name, table in tables.items()
    )
    prompt_text = user_text if user_text is not None else csv_text
    number_source = user_text if user_text is not None else "\n\n".join(
        _dataframe_csv(table) for table in tables.values()
    )
    row_context = (
        validation_rows
        if validation_rows is not None
        else list(tables.values())
    )

    for attempt in range(2):
        try:
            answer = chat(system, prompt_text)
            if check_numbers(
                answer,
                number_source,
                row_context=row_context,
            ):
                return answer
        except RuntimeError:
            pass
        if attempt == 1:
            break

    return ""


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
        "api_calls": 0,
        "seconds": 0.0,
    }
    started = time.monotonic()
    narration_system = None
    narration_text = None
    narration_validation_rows = None

    decline = _policy_decline(message, parsed)
    if decline:
        result["answer"] = decline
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
            narration_text, narration_validation_rows = _outlook_facts(
                parsed["month"],
                table,
            )
            narration_system = LABELLED_FACTS_SYSTEM_PROMPT
            result["sources"] = ["Seattle police incident data, 2022-2024"]

        elif intent == "best_months":
            table = best_months()
            tables["best_months"] = table
            narration_text, narration_validation_rows = _best_month_facts(table)
            narration_system = LABELLED_FACTS_SYSTEM_PROMPT
            result["sources"] = [
                "city_temperature.csv",
                "Seattle incident aggregate in neighbourhood_month.parquet",
            ]

        elif intent == "hotels":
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
            hotels = hotel_result["hotels"]
            table = pd.DataFrame(hotels)
            if not table.empty:
                prices = pd.to_numeric(
                    table["price_per_night"],
                    errors="coerce",
                )
                retrieved = (
                    table["retrieved_at"].notna()
                    & table["retrieved_at"].astype(str).str.strip().ne("")
                )
                table = table.loc[prices.notna() & retrieved].copy()
                table["price_per_night"] = prices.loc[table.index]
                table = table.reindex(columns=[
                    "hotel_key", "name", "neighbourhood", "check_in", "check_out",
                    "nights", "guests", "price_per_night", "total", "currency",
                    "cheapest_site", "source", "price_status", "live",
                    "retrieved_at", "cache_age_seconds", "provider_timestamp",
                ]).copy()
            tables["hotels"] = table
            source_kind, retrieved_at, price_age = _hotel_source_details(hotel_result, "cached")
            result["source_kind"] = source_kind
            result["retrieved_at"] = retrieved_at
            result["price_age"] = price_age
            result["sources"] = ["Task 4 hotel API/cache results", "Seattle neighbourhood boundaries"]

        elif intent == "nearby":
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
                "month",
            ]].rename(columns={
                "avg_incidents": "reported_incidents_avg_for_month",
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
                "month",
            ]].rename(columns={
                "avg_incidents": "reported_incidents_avg_for_month",
            })
            narration_system = PLACES_SYSTEM_PROMPT
            result["sources"] = [
                "OpenStreetMap attraction data",
                "Seattle police incident data",
                "Task 4 hotel snapshot",
            ]

        elif intent == "neighbourhoods":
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
            validation_rows=narration_validation_rows,
        )
        result["tables"] = {
            name: table.to_csv(index=False)
            for name, table in tables.items()
        }
        result["api_calls"] = 2

    result["seconds"] = round(time.monotonic() - started, 3)
    return result

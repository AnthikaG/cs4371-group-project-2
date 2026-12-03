"""Shared LLM client and numerical grounding checks."""

import csv
import hashlib
import io
import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from src.common.api_usage import record_api_call

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

CACHE_DIR = ROOT / "cache" / "llm"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

MAIN_MODEL = "openai/gpt-oss-120b"
SECOND_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
PARSE_MAX_TOKENS = 600
SUMMARY_MAX_TOKENS = 700
GROQ_TOKEN_BUDGET = 6500
GROQ_TOKEN_WINDOW_SECONDS = 60
MAX_429_RETRIES = 5

LAST_CALL = {}
GROQ_TOKEN_USAGE = deque()
GROQ_TOKEN_USAGE_LOCK = threading.Lock()
NUMBER_PATTERN = r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?"
CSV_NUMBER_HEADERS = {
    "name",
    "neighbourhood",
    "neighborhood",
    "hotel_key",
    "price_per_night",
    "avg_incidents",
    "attraction_count",
    "median_nightly_price",
    "month",
    "month_name",
    "group",
    "total",
    "cheapest_site",
    "hotels_within_1km",
}
YEAR_RANGE_PATTERN = r"(?<!\w)2022-2024(?!\w)"
ISO_TIMESTAMP_PATTERN = (
    r"\b\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}"
    r"(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\b"
)
ISO_DATE_PATTERN = r"\b\d{4}-\d{2}-\d{2}\b"
DATE_TEXT_PATTERN = (
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)\.?\s+"
    r"(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?"
    r"(?![\d.])(?:,?\s+\d{4})?\b"
    r"|\b(?:0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\s+"
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)\.?"
    r"(?![\d.])(?:,?\s+\d{4})?\b"
)
logger = logging.getLogger(__name__)


def chat(
    system,
    user,
    model=MAIN_MODEL,
    temperature=0,
    max_tokens=SUMMARY_MAX_TOKENS,
):
    """Call an LLM and return its text response."""
    debug = os.getenv("SAFESTAY_DEBUG") == "1"
    if debug:
        print(
            "[SafeStay debug] Approximate user-message token count: "
            f"{len(user) / 4}"
        )

    if model.startswith("gemini"):
        provider = "gemini"
        api_key = os.getenv("GEMINI_API_KEY")
        url = (
            "https://generativelanguage.googleapis.com/"
            f"v1beta/models/{model}:generateContent"
        )
        headers = {"x-goog-api-key": api_key or ""}
        payload = {
            "system_instruction": {
                "parts": [{"text": system}]
            },
            "contents": [{
                "role": "user",
                "parts": [{"text": user}]
            }],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            }
        }

    else:
        if model.endswith(":free"):
            provider = "openrouter"
            api_key = os.getenv("OPENROUTER_API_KEY")
            url = "https://openrouter.ai/api/v1/chat/completions"
        else:
            provider = "groq"
            api_key = os.getenv("GROQ_API_KEY")
            url = "https://api.groq.com/openai/v1/chat/completions"

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }

        payload = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user}
            ]
        }
        if model == MAIN_MODEL:
            payload["reasoning_effort"] = "low"

    if "Return only a valid JSON array" in system:
        if provider == "groq":
            payload["response_format"] = {"type": "json_object"}
        elif provider == "gemini":
            payload["generationConfig"]["responseMimeType"] = "application/json"

    cache_key_data = {
        "model": model,
        "system": system,
        "user": user,
        "temperature": temperature,
    }
    cache_key = hashlib.sha256(
        json.dumps(cache_key_data, sort_keys=True).encode()
    ).hexdigest()

    cache_file = CACHE_DIR / f"{cache_key}.json"

    if (
        os.getenv("SAFESTAY_NO_CACHE") != "1"
        and cache_file.exists()
    ):
        cached = json.loads(cache_file.read_text())
        cached_finish_reason = cached.get("finish_reason")
        if cached_finish_reason is None:
            cached_finish_reason = _finish_reason(
                cached.get("response", {}),
                provider,
            )
        if cached_finish_reason not in (None, "length"):
            return cached["answer"]

    if not api_key:
        error = RuntimeError(f"Missing API key for {provider}")
        _debug_llm_failure(error)
        raise error

    requested_tokens = max_tokens
    for length_attempt in range(2):
        response = _request_with_retries(
            provider,
            model,
            system,
            user,
            requested_tokens,
            url,
            headers,
            payload,
        )
        try:
            data = response.json()
            answer, finish_reason, usage = _response_details(data, provider)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            _debug_llm_failure(exc, response)
            raise RuntimeError(
                f"Invalid response from {provider}: {exc}"
            ) from exc

        if debug:
            _debug_response_details(finish_reason, usage, provider)

        if finish_reason == "length":
            error = RuntimeError(
                f"{provider} response was truncated at {requested_tokens} tokens"
            )
            _debug_llm_failure(error, response)
            if length_attempt == 0:
                requested_tokens *= 2
                payload["max_tokens"] = requested_tokens
                if provider == "gemini":
                    payload["generationConfig"]["maxOutputTokens"] = requested_tokens
                continue
            raise error

        if not answer:
            error = RuntimeError(f"Empty response from {provider}")
            _debug_llm_failure(error, response)
            raise error
        break

    cache_file.write_text(json.dumps({
        "provider": provider,
        "model": model,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "request": payload,
        "response": data,
        "finish_reason": finish_reason,
        "answer": answer
    }, indent=2))

    return answer


def _request_with_retries(
    provider,
    model,
    system,
    user,
    max_tokens,
    url,
    headers,
    payload,
):
    for retry in range(MAX_429_RETRIES + 1):
        elapsed = time.monotonic() - LAST_CALL.get(provider, 0)
        if elapsed < 1:
            time.sleep(1 - elapsed)

        if provider == "groq" and model == MAIN_MODEL:
            reserved = len(system + user) / 4 + max_tokens
            _reserve_groq_tokens(reserved)

        try:
            record_api_call(provider)
            response = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=120,
            )
        except requests.RequestException as exc:
            _debug_llm_failure(exc, getattr(exc, "response", None))
            raise
        finally:
            LAST_CALL[provider] = time.monotonic()

        if response.status_code == 429:
            error = requests.HTTPError(
                f"{provider} API failed: HTTP 429: {response.text}",
                response=response,
            )
            _debug_llm_failure(error, response)
            if retry < MAX_429_RETRIES:
                time.sleep(_rate_limit_retry_delay(response))
                continue
            raise error

        if not response.ok:
            error = requests.HTTPError(
                f"{provider} API failed: HTTP {response.status_code}: "
                f"{response.text}",
                response=response,
            )
            _debug_llm_failure(error, response)
            raise error
        return response

    raise RuntimeError(f"{provider} request retries were exhausted")


def _reserve_groq_tokens(reserved):
    if reserved > GROQ_TOKEN_BUDGET:
        raise ValueError(
            "Estimated Groq request exceeds the rolling token budget"
        )

    while True:
        with GROQ_TOKEN_USAGE_LOCK:
            now = time.monotonic()
            while (
                GROQ_TOKEN_USAGE
                and now - GROQ_TOKEN_USAGE[0][0] >= GROQ_TOKEN_WINDOW_SECONDS
            ):
                GROQ_TOKEN_USAGE.popleft()

            used = sum(tokens for _, tokens in GROQ_TOKEN_USAGE)
            if used + reserved <= GROQ_TOKEN_BUDGET:
                GROQ_TOKEN_USAGE.append((now, reserved))
                return

            aged_tokens = 0
            wait_seconds = None
            for timestamp, tokens in GROQ_TOKEN_USAGE:
                aged_tokens += tokens
                if used - aged_tokens + reserved <= GROQ_TOKEN_BUDGET:
                    wait_seconds = (
                        timestamp + GROQ_TOKEN_WINDOW_SECONDS - now
                    )
                    break

        if wait_seconds is None:
            raise RuntimeError("Unable to reserve Groq request tokens")
        time.sleep(max(0.0, wait_seconds))


def _response_details(data, provider):
    if provider == "gemini":
        candidate = data["candidates"][0]
        parts = candidate["content"]["parts"]
        answer = "".join(
            part.get("text", "")
            for part in parts
            if not part.get("thought", False)
        )
        usage = data.get("usageMetadata", {})
        finish_reason = candidate.get("finishReason")
        if finish_reason in {"MAX_TOKENS", "MAX_OUTPUT_TOKENS"}:
            finish_reason = "length"
    else:
        choice = data["choices"][0]
        answer = choice["message"]["content"]
        finish_reason = choice.get("finish_reason")
        usage = data.get("usage", {})

    return answer, finish_reason, usage


def _finish_reason(data, provider):
    try:
        _, reason, _ = _response_details(data, provider)
        return reason
    except (KeyError, IndexError, TypeError):
        return None


def _debug_response_details(finish_reason, usage, provider):
    usage = usage if isinstance(usage, dict) else {}
    if provider == "gemini":
        prompt_tokens = usage.get("promptTokenCount")
        completion_tokens = usage.get("candidatesTokenCount")
        reasoning_tokens = usage.get("thoughtsTokenCount")
    else:
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        details = usage.get("completion_tokens_details") or {}
        reasoning_tokens = details.get(
            "reasoning_tokens",
            usage.get("reasoning_tokens"),
        )

    values = [
        f"prompt_tokens={prompt_tokens if prompt_tokens is not None else 'unavailable'}",
        "completion_tokens="
        f"{completion_tokens if completion_tokens is not None else 'unavailable'}",
    ]
    if reasoning_tokens is not None:
        values.append(f"reasoning_tokens={reasoning_tokens}")
    print(
        "[SafeStay debug] LLM response: "
        f"finish_reason={finish_reason!r}; usage {', '.join(values)}"
    )


def _rate_limit_retry_delay(response):
    match = re.search(
        r"\btry\s+again\s+in\s+(\d+(?:\.\d+)?)\s*"
        r"(milliseconds?|msecs?|ms|seconds?|secs?|s)\b",
        response.text or "",
        flags=re.IGNORECASE,
    )
    if match:
        delay = float(match.group(1))
        if match.group(2).lower().startswith(("ms", "millisecond", "msec")):
            delay /= 1000
        return delay + 1
    return _retry_after_seconds(response)


def _debug_llm_failure(exception, response=None):
    if os.getenv("SAFESTAY_DEBUG") != "1":
        return

    response = response or getattr(exception, "response", None)
    status = getattr(response, "status_code", None)
    body = getattr(response, "text", None)
    print(
        "[SafeStay debug] LLM call failed: "
        f"exception type={type(exception).__name__}; "
        f"HTTP status={status if status is not None else 'unavailable'}; "
        f"response body={body if body is not None else 'unavailable'}"
    )


def _retry_after_seconds(response):
    value = response.headers.get("Retry-After")
    if value is None:
        return 20

    try:
        return max(0, float(value))
    except (TypeError, ValueError):
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return 20
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        return max(
            0,
            (retry_at - datetime.now(timezone.utc)).total_seconds(),
        )


def _clean_label(value):
    return str(value).strip().strip("*").strip()


def _markdown_cells(line):
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [_clean_label(cell) for cell in line.split("|")]


def _is_markdown_separator(line):
    if "|" not in line:
        return False
    cells = _markdown_cells(line)
    return bool(cells) and all(
        re.fullmatch(r":?-{3,}:?", cell.replace(" ", ""))
        for cell in cells
    )


def _drop_rank_fields(value):
    if isinstance(value, dict):
        return {
            key: _drop_rank_fields(item)
            for key, item in value.items()
            if str(key).strip().casefold() != "rank"
        }
    if isinstance(value, list):
        return [_drop_rank_fields(item) for item in value]
    return value


def _hotel_names_from_rows(rows):
    names = set()

    def collect(value):
        if hasattr(value, "to_dict"):
            try:
                collect(value.to_dict(orient="records"))
                return
            except TypeError:
                collect(value.to_dict())
                return

        if isinstance(value, dict):
            keys = {str(key).strip().casefold() for key in value}
            direct_name_fields = {
                "hotel_name",
                "cheapest_nearby_hotel",
                "cheapest_hotel",
                "hotel",
            }
            hotel_row = bool(keys & {
                "hotel_key",
                "price_per_night",
                "cheapest_site",
                "distance_km",
            })
            for key, item in value.items():
                normalized_key = str(key).strip().casefold()
                is_hotel_name = (
                    normalized_key in direct_name_fields
                    or (normalized_key == "name" and hotel_row)
                )
                if (
                    is_hotel_name
                    and isinstance(item, str)
                    and item.strip()
                    and item.strip().casefold()
                    not in {"nan", "none", "null", "<na>"}
                ):
                    names.add(item.strip())
            for item in value.values():
                if isinstance(item, (dict, list, tuple)):
                    collect(item)
            return

        if isinstance(value, (list, tuple)):
            for item in value:
                collect(item)
            return

        if not isinstance(value, str):
            return

        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            decoded = None
        if isinstance(decoded, (dict, list)):
            collect(decoded)
            return

        lines = value.splitlines()
        for index, line in enumerate(lines):
            try:
                headers = next(csv.reader([line]))
            except csv.Error:
                continue
            normalized = {header.strip().casefold() for header in headers}
            hotel_table = (
                {"hotel_name", "cheapest_nearby_hotel", "cheapest_hotel"} & normalized
                or (
                    "name" in normalized
                    and normalized & {
                        "hotel_key",
                        "price_per_night",
                        "cheapest_site",
                        "distance_km",
                    }
                )
            )
            if not hotel_table:
                continue
            end = index + 1
            while end < len(lines) and lines[end].strip():
                end += 1
            table_text = "\n".join(lines[index:end])
            for record in csv.DictReader(io.StringIO(table_text)):
                collect(record)

    collect(rows)
    return sorted(names, key=lambda name: (-len(name), name.casefold()))


def _strip_hotel_names(text, hotel_names):
    for name in hotel_names:
        text = re.sub(
            r"(?<!\w)" + re.escape(name) + r"(?!\w)",
            " ",
            text,
            flags=re.IGNORECASE,
        )
    return text


def _csv_without_columns(cells, excluded):
    line = io.StringIO()
    csv.writer(line, lineterminator="").writerow(
        cell for index, cell in enumerate(cells) if index not in excluded
    )
    return line.getvalue()


def _strip_rank_columns(text):
    try:
        decoded = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        decoded = None
    if isinstance(decoded, (dict, list)):
        text = json.dumps(_drop_rank_fields(decoded), ensure_ascii=False)

    output = []
    markdown_rank_columns = None
    csv_rank_columns = None
    for line in str(text).splitlines():
        if _is_markdown_separator(line):
            continue
        if "|" in line:
            cells = _markdown_cells(line)
            rank_columns = [
                index
                for index, cell in enumerate(cells)
                if cell.casefold() == "rank"
            ]
            if rank_columns:
                markdown_rank_columns = rank_columns
                csv_rank_columns = None
                output.append(line)
            elif markdown_rank_columns is not None:
                output.append(" ".join(
                    cell for index, cell in enumerate(cells)
                    if index not in markdown_rank_columns
                ))
            else:
                output.append(line)
            continue

        if not line.strip():
            markdown_rank_columns = None
            csv_rank_columns = None
            output.append(line)
            continue

        if csv_rank_columns is not None:
            try:
                cells = next(csv.reader([line]))
            except csv.Error:
                cells = []
            if len(cells) > max(csv_rank_columns):
                output.append(_csv_without_columns(cells, csv_rank_columns))
                continue
            csv_rank_columns = None

        try:
            cells = next(csv.reader([line]))
        except csv.Error:
            cells = []
        rank_columns = [
            index
            for index, cell in enumerate(cells)
            if _clean_label(cell).casefold() == "rank"
        ]
        if rank_columns and "," in line:
            csv_rank_columns = rank_columns
            output.append(_csv_without_columns(cells, rank_columns))
        else:
            output.append(line)
        markdown_rank_columns = None

    return "\n".join(output)


def _strip_ignored_number_text(
    text,
    hotel_names=None,
):
    text = str(text).translate(str.maketrans({
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-"
    }))
    text = re.sub(ISO_TIMESTAMP_PATTERN, " ", text, flags=re.IGNORECASE)
    text = re.sub(ISO_DATE_PATTERN, " ", text)
    text = re.sub(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b", " ", text)
    text = re.sub(DATE_TEXT_PATTERN, " ", text, flags=re.IGNORECASE)
    text = _strip_hotel_names(text, hotel_names or ())
    text = _strip_rank_columns(text)
    text = re.sub(r"\btop\s+(?:5|10)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d+(?:st|nd|rd|th)\b", " ", text, flags=re.IGNORECASE)
    return re.sub(YEAR_RANGE_PATTERN, " ", text)


def extract_numbers(text, hotel_names=None):
    """Extract data numbers, excluding date/timestamp and hotel-name digits."""
    text = _strip_ignored_number_text(text, hotel_names=hotel_names)
    numbers = set()
    csv_headers = None
    for line in text.splitlines():
        if not line.strip():
            csv_headers = None
            continue
        try:
            cells = next(csv.reader([line]))
        except csv.Error:
            cells = []
        normalized_cells = [cell.strip().casefold() for cell in cells]
        is_header = (
            len(cells) > 1
            and bool(set(normalized_cells) & CSV_NUMBER_HEADERS)
            and all(
                re.fullmatch(r"[a-z_][a-z0-9_ ]*", cell)
                for cell in normalized_cells
            )
        )
        if is_header:
            csv_headers = cells
            continue
        if csv_headers is not None and len(cells) == len(csv_headers):
            values = (
                value
                for cell in cells
                for value in re.findall(NUMBER_PATTERN, cell)
            )
        else:
            csv_headers = None
            values = re.findall(NUMBER_PATTERN, line)
        numbers.update(
            Decimal(value.replace(",", "")).normalize()
            for value in values
        )
    return numbers


def _summary_is_truncated(text):
    summary = re.sub(r"[*_`~]+$", "", str(text).rstrip()).rstrip()
    if not summary:
        return True

    depth = 0
    for character in summary:
        if character == "(":
            depth += 1
        elif character == ")" and depth:
            depth -= 1
    if depth:
        return True

    terminal = summary.rstrip("\"'”’")
    if terminal.endswith(":"):
        return True
    return not terminal.endswith((".", "!", "?"))


def _records_for_number_check(rows):
    if hasattr(rows, "to_json"):
        try:
            return _records_for_number_check(
                json.loads(rows.to_json(orient="records"))
            )
        except (TypeError, ValueError):
            return []

    if isinstance(rows, (list, tuple)):
        return [
            record
            for item in rows
            for record in _records_for_number_check(item)
        ]

    if isinstance(rows, dict):
        if "neighbourhood" in rows or "neighborhood" in rows:
            return [rows]
        return [
            record
            for item in rows.values()
            for record in _records_for_number_check(item)
        ]

    if not isinstance(rows, str):
        return []

    lines = rows.splitlines()
    for index, line in enumerate(lines):
        if "|" not in line or _is_markdown_separator(line):
            continue
        headers = [header.casefold() for header in _markdown_cells(line)]
        if not ({"neighbourhood", "neighborhood"} & set(headers)):
            continue
        records = []
        for data_line in lines[index + 1:]:
            if "|" not in data_line:
                if data_line.strip():
                    break
                continue
            if _is_markdown_separator(data_line):
                continue
            cells = _markdown_cells(data_line)
            if len(cells) >= len(headers):
                records.append(dict(zip(headers, cells)))
        return records

    try:
        decoded = json.loads(rows)
    except json.JSONDecodeError:
        decoded = None
    if decoded is not None:
        return _records_for_number_check(decoded)

    records = []
    for block in re.split(r"\n\s*\n", rows):
        lines = block.splitlines()
        for index, line in enumerate(lines):
            try:
                headers = next(csv.reader([line]))
            except csv.Error:
                continue
            normalized = {header.strip().lower() for header in headers}
            if not ({"neighbourhood", "neighborhood"} & normalized):
                continue
            records.extend(
                record for record in csv.DictReader(
                    io.StringIO("\n".join(lines[index:]))
                )
            )
            break
    if records:
        return records

    for line in rows.splitlines():
        match = re.match(r"^\s*([^:]+):\s*(.*)$", line)
        if match:
            records.append({
                "neighbourhood": match.group(1).strip(),
                "facts": match.group(2),
            })
    return records


def _numbered_rows(rows, hotel_names=None):
    hotel_names = (
        _hotel_names_from_rows(rows)
        if hotel_names is None
        else hotel_names
    )
    values_by_label = {}
    for record in _records_for_number_check(rows):
        labels = []
        for key in ("neighbourhood", "neighborhood", "month_name"):
            label = record.get(key)
            if isinstance(label, str) and label.strip():
                labels.append(_clean_label(label))
        if not labels:
            continue

        values = extract_numbers(
            json.dumps(record, default=str),
            hotel_names=hotel_names,
        )
        for label in labels:
            normalized = label.casefold()
            values_by_label.setdefault(normalized, {
                "label": label,
                "values": set(),
            })["values"].update(values)
    return values_by_label


def _label_matches(text, values_by_label):
    labels = sorted(
        values_by_label,
        key=lambda label: (-len(label), label),
    )
    if not labels:
        return []
    alternatives = []
    for label in labels:
        if label == "city":
            alternatives.append(
                r"(?<!\w)city(?!\w|[- ](?:wide|share|total)\b)"
            )
        else:
            alternatives.append(
                r"(?<!\w)" + re.escape(label) + r"(?!\w)"
            )
    pattern = re.compile("|".join(alternatives), re.IGNORECASE)
    return [
        (match.start(), match.end(), match.group(0).casefold())
        for match in pattern.finditer(text)
    ]


def _number_occurrences(text, hotel_names=None):
    cleaned = _strip_ignored_number_text(
        text,
        hotel_names=hotel_names,
    )
    return [
        (
            Decimal(match.group(0).replace(",", "")),
            match.start(),
            match.end(),
        )
        for match in re.finditer(NUMBER_PATTERN, cleaned)
    ]


def _row_number_failures(text, rows, hotel_names=None):
    hotel_names = (
        _hotel_names_from_rows(rows)
        if hotel_names is None
        else hotel_names
    )
    values_by_label = _numbered_rows(rows, hotel_names)
    if not values_by_label:
        return []

    failures = []
    rank_columns = None
    for line in str(text).splitlines():
        if _is_markdown_separator(line):
            continue
        if "|" in line:
            cells = _markdown_cells(line)
            rank_columns = [
                index
                for index, cell in enumerate(cells)
                if cell.casefold() == "rank"
            ] or rank_columns
            label = cells[0].casefold() if cells else ""
            if label in values_by_label:
                row_numbers = extract_numbers(
                    " ".join(
                        cell for index, cell in enumerate(cells[1:], start=1)
                        if rank_columns is None or index not in rank_columns
                    ),
                    hotel_names=hotel_names,
                )
                row_values = values_by_label[label]["values"]
                for number in sorted(row_numbers - row_values):
                    failures.append({
                        "number": format(number.normalize(), "f"),
                        "reason": "found in wrong row",
                        "nearest_label": values_by_label[label]["label"],
                        "rows_with_number": [
                            entry["label"]
                            for entry in values_by_label.values()
                            if number in entry["values"]
                        ],
                    })
            continue

        rank_columns = None
        segments = re.split(
            r"(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])|,\s+|[;]+",
            line,
        )
        for segment in segments:
            cleaned = _strip_ignored_number_text(
                segment,
                hotel_names=hotel_names,
            )
            labels = _label_matches(cleaned, values_by_label)
            if not labels:
                continue
            for number, start, end in _number_occurrences(
                cleaned,
                hotel_names,
            ):
                number_position = (start + end) / 2
                nearest_label = min(
                    labels,
                    key=lambda label: abs(
                        (label[0] + label[1]) / 2 - number_position
                    ),
                )
                entry = values_by_label[nearest_label[2]]
                if number not in entry["values"]:
                    failures.append({
                        "number": format(number.normalize(), "f"),
                        "reason": "found in wrong row",
                        "nearest_label": entry["label"],
                        "rows_with_number": [
                            value["label"]
                            for value in values_by_label.values()
                            if number in value["values"]
                        ],
                    })
    return failures


def _citywide_number_failures(text, rows, hotel_names=None):
    hotel_names = (
        _hotel_names_from_rows(rows)
        if hotel_names is None
        else hotel_names
    )
    city_values = _numbered_rows(rows, hotel_names).get("city", {}).get(
        "values",
        set(),
    )
    cleaned = _strip_ignored_number_text(
        text,
        hotel_names=hotel_names,
    )
    marker_pattern = re.compile(
        r"\b(?:city[\s-]?wide|overall|all\s+of\s+Seattle)\b",
        re.IGNORECASE,
    )
    failures = []
    for line in cleaned.splitlines():
        segments = re.split(
            r"(?<=[!?])\s+|(?<=\.)\s+(?=[A-Z])|,\s+|[;]+",
            line,
        )
        for segment in segments:
            markers = list(marker_pattern.finditer(segment))
            if not markers:
                continue
            for number, start, _ in _number_occurrences(
                segment,
                hotel_names,
            ):
                if (
                    any(marker.start() < start for marker in markers)
                    and number not in city_values
                ):
                    failures.append({
                        "number": format(number.normalize(), "f"),
                        "reason": "city-wide claim number is not in the CITY row",
                    })
    return failures


def _outlook_coverage_failures(text, rows):
    group_names = {
        "most reported incidents": [],
        "largest seasonal increase": [],
        "fewest reported incidents": [],
    }

    for record in _records_for_number_check(rows):
        neighbourhood = record.get("neighbourhood") or record.get("neighborhood")
        if not isinstance(neighbourhood, str) or not neighbourhood.strip():
            continue

        group_values = [record.get("group", "")]
        facts = record.get("facts", "")
        if isinstance(facts, str):
            match = re.search(
                r"\boutlook group\s+"
                r"(Most reported incidents|Largest seasonal increase|"
                r"Fewest reported incidents)\b",
                facts,
                re.IGNORECASE,
            )
            if match:
                group_values.append(match.group(1))

        for group_value in group_values:
            group_key = str(group_value).strip().casefold()
            if (
                group_key in group_names
                and len(group_names[group_key]) < 3
                and neighbourhood not in group_names[group_key]
            ):
                group_names[group_key].append(neighbourhood.strip())

    failures = []
    for group, names in group_names.items():
        for name in names:
            if not re.search(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)",
                str(text),
                re.IGNORECASE,
            ):
                failures.append({"group": group, "name": name})
    return failures


def _number_source_text(rows):
    if hasattr(rows, "to_json"):
        return rows.to_json(orient="records")
    if isinstance(rows, str):
        return rows
    return json.dumps(rows, default=str)


def number_check_diagnostics(
    text,
    rows,
    require_numbers=False,
    require_outlook_coverage=False,
):
    """Describe number-check failures without changing the validator result."""
    source = _number_source_text(rows)
    hotel_names = _hotel_names_from_rows(rows)
    answer_numbers = extract_numbers(text, hotel_names)
    source_numbers = extract_numbers(source, hotel_names)
    failures = [
        {
            "number": format(number.normalize(), "f"),
            "reason": "not found in rows",
        }
        for number in sorted(answer_numbers - source_numbers)
    ]
    citywide_failures = _citywide_number_failures(
        text,
        rows,
        hotel_names,
    )
    failures.extend(citywide_failures)
    coverage_failures = (
        _outlook_coverage_failures(text, rows)
        if require_outlook_coverage
        else []
    )
    if require_numbers and not answer_numbers:
        failures.append({
            "number": "(none)",
            "reason": "summary contains no numbers from the data",
        })
    truncated = _summary_is_truncated(text)
    if truncated:
        failures.append({
            "number": "(truncated)",
            "reason": "summary is truncated",
        })

    warnings = [
        failure for failure in _row_number_failures(
            text,
            rows,
            hotel_names,
        )
        if Decimal(failure["number"]) in source_numbers
    ]

    return {
        "numbers": [
            format(number.normalize(), "f")
            for number in sorted(answer_numbers)
        ],
        "failures": failures,
        "warnings": warnings,
        "coverage_failures": coverage_failures,
        "truncated": truncated,
    }


def check_numbers(
    text,
    rows,
    require_numbers=False,
    require_outlook_coverage=False,
):
    """Block ungrounded values, truncation, city-wide misattribution, and omissions."""

    source = _number_source_text(rows)
    hotel_names = _hotel_names_from_rows(rows)
    source_numbers = extract_numbers(source, hotel_names)
    answer_numbers = extract_numbers(text, hotel_names)
    strict_warnings = _row_number_failures(
        text,
        rows,
        hotel_names,
    )
    for warning in strict_warnings:
        if Decimal(warning["number"]) in source_numbers:
            logger.warning(
                "Strict summary number check warning: %s is associated with "
                "%r but appears in rows %r",
                warning["number"],
                warning["nearest_label"],
                warning["rows_with_number"],
            )

    return not (
        (require_numbers and not answer_numbers)
        or not answer_numbers.issubset(source_numbers)
        or _summary_is_truncated(text)
        or _citywide_number_failures(text, rows, hotel_names)
        or (
            require_outlook_coverage
            and _outlook_coverage_failures(text, rows)
        )
    )

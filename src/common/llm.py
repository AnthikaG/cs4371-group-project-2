"""Shared LLM client and numerical grounding checks."""

import csv
import hashlib
import io
import json
import os
import re
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

CACHE_DIR = ROOT / "cache" / "llm"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

MAIN_MODEL = "openai/gpt-oss-120b"
SECOND_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

LAST_CALL = {}
NUMBER_PATTERN = r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?"


def chat(system, user, model=MAIN_MODEL):
    """Call an LLM and return its text response."""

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
                "temperature": 0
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
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user}
            ]
        }

    if "Return only a valid JSON array" in system:
        if provider == "groq":
            payload["max_completion_tokens"] = 16384
            payload["response_format"] = {"type": "json_object"}
        elif provider == "gemini":
            payload["generationConfig"]["maxOutputTokens"] = 16384
            payload["generationConfig"]["responseMimeType"] = "application/json"

    cache_key = hashlib.sha256(
        json.dumps(
            {"provider": provider, "model": model,
             "payload": payload},
            sort_keys=True
        ).encode()
    ).hexdigest()

    cache_file = CACHE_DIR / f"{cache_key}.json"

    if cache_file.exists():
        cached = json.loads(cache_file.read_text())
        return cached["answer"]

    if not api_key:
        raise RuntimeError(f"Missing API key for {provider}")

    elapsed = time.monotonic() - LAST_CALL.get(provider, 0)
    if elapsed < 1:
        time.sleep(1 - elapsed)

    try:
        response = requests.post(
            url, headers=headers,
            json=payload, timeout=120
        )
    finally:
        LAST_CALL[provider] = time.monotonic()

    if not response.ok:
        raise RuntimeError(
            f"{provider} API failed: HTTP {response.status_code}"
        )

    data = response.json()

    if provider == "gemini":
        parts = data["candidates"][0]["content"]["parts"]
        answer = "".join(
            p.get("text", "") for p in parts
            if not p.get("thought", False)
        )
    else:
        answer = data["choices"][0]["message"]["content"]

    if not answer:
        raise RuntimeError(f"Empty response from {provider}")

    cache_file.write_text(json.dumps({
        "provider": provider,
        "model": model,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "request": payload,
        "response": data,
        "answer": answer
    }, indent=2))

    return answer


def extract_numbers(text):
    """Extract and normalize numerical values."""

    text = str(text).translate(str.maketrans({
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-"
    }))

    return {
        Decimal(value.replace(",", ""))
        for value in re.findall(NUMBER_PATTERN, str(text))
    }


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


def _numbered_rows(rows):
    values_by_label = {}
    for record in _records_for_number_check(rows):
        labels = []
        for key in ("neighbourhood", "neighborhood", "month_name"):
            label = record.get(key)
            if isinstance(label, str) and label.strip():
                labels.append(label.strip())
        if not labels:
            continue

        values = extract_numbers(json.dumps(record, default=str))
        for label in labels:
            values_by_label.setdefault(label, set()).update(values)
    return values_by_label


def _numbers_match_nearby_labels(text, rows):
    values_by_label = _numbered_rows(rows)
    if not values_by_label:
        return True

    label_patterns = []
    for label, values in values_by_label.items():
        if label.upper() == "CITY":
            pattern = r"(?<!\w)CITY(?!\w|[- ]wide\b)"
            flags = 0
        else:
            pattern = r"(?<!\w)" + re.escape(label) + r"(?!\w)"
            flags = re.IGNORECASE
        label_patterns.append((label, re.compile(pattern, flags), values))

    segments = re.split(r"(?<=[.!?])\s+|[;\n]+", str(text))
    for segment in segments:
        labels = []
        for label, pattern, values in label_patterns:
            labels.extend(
                (match.start(), match.end(), label, values)
                for match in pattern.finditer(segment)
            )
        if not labels:
            continue

        for number in re.finditer(NUMBER_PATTERN, segment):
            number_value = Decimal(number.group(0).replace(",", ""))
            number_position = (number.start() + number.end()) / 2
            nearest_label = min(
                labels,
                key=lambda label: abs(
                    (label[0] + label[1]) / 2 - number_position
                ),
            )
            if number_value not in nearest_label[3]:
                return False
    return True


def check_numbers(text, rows, row_context=None):
    """Check global number presence, then validate numbers beside row labels."""

    if hasattr(rows, "to_json"):
        source = rows.to_json(orient="records")
    elif isinstance(rows, str):
        source = rows
    else:
        source = json.dumps(rows, default=str)

    if not extract_numbers(text).issubset(extract_numbers(source)):
        return False

    return _numbers_match_nearby_labels(
        text,
        rows if row_context is None else row_context,
    )

"""Shared LLM client and numerical grounding checks."""

import hashlib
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

    pattern = r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?"

    return {
        Decimal(value.replace(",", ""))
        for value in re.findall(pattern, str(text))
    }


def check_numbers(text, rows):
    """Return True only when all numbers occur in source rows."""

    if hasattr(rows, "to_json"):
        source = rows.to_json(orient="records")
    elif isinstance(rows, str):
        source = rows
    else:
        source = json.dumps(rows, default=str)

    return extract_numbers(text).issubset(
        extract_numbers(source)
    )

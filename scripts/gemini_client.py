"""
gemini_client.py — REST client for Google Gemini v1beta API with multi-key rotation,
model fallback, JSON output, and multimodal Vision JSON support.
"""

from __future__ import annotations

import base64
import json
import os
import re
import time
from typing import Any

from dotenv import load_dotenv
import requests

load_dotenv()

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def _model_list(env_name: str, default: str) -> list[str]:
    """Read a comma-separated model preference list from the environment."""
    raw = os.getenv(env_name, "").strip() or default
    return [m.strip() for m in raw.split(",") if m.strip()]


# Tried in order: a retired or rejected model falls through to the next one.
TEXT_MODELS = _model_list("GEMINI_MODEL", "gemini-3.5-flash-lite,gemini-3.1-flash-lite")
VISION_MODELS = _model_list("GEMINI_VISION_MODEL", ",".join(TEXT_MODELS))
LONGFORM_MODELS = _model_list("GEMINI_LONGFORM_MODEL", "gemini-3.8-flash," + ",".join(TEXT_MODELS))
MIN_JSON_OUTPUT_TOKENS = 1024
REQUEST_TIMEOUT_SECONDS = 90
# Once a process has lost this long to failed attempts, it stops calling Gemini; the next scheduled run tries again.
FAILURE_BUDGET_SECONDS = 240
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}

# Outcome of every call in this process, so scripts can report an AI outage.
CALL_STATS: dict[str, Any] = {"ok": 0, "failed": 0, "last_error": ""}
_seconds_lost = 0.0


def _thinking_config(model: str) -> dict[str, Any]:
    """Lowest thinking setting each model family accepts (Gemini 3+ rejects thinkingBudget=0)."""
    if model.startswith("gemini-2."):
        return {"thinkingBudget": 0}
    return {"thinkingLevel": "minimal" if "lite" in model else "low"}


class GeminiError(RuntimeError):
    """Raised when Gemini REST calls fail across all configured API keys."""


def get_gemini_key_pool() -> list[str]:
    """Collect configured Gemini API keys from GEMINI_API_KEYS + KEY_4 + KEY_5."""
    keys = [k.strip() for k in os.getenv("GEMINI_API_KEYS", "").split(",") if k.strip()]
    for extra_var in ("GEMINI_API_KEY_4", "GEMINI_API_KEY_5"):
        val = os.getenv(extra_var, "").strip()
        if val and val not in keys:
            keys.append(val)
    return keys


def _extract_text_from_response(payload: dict[str, Any]) -> str:
    """Extract concatenated candidate text from Gemini generateContent JSON response."""
    candidates = payload.get("candidates") or []
    if not candidates:
        block_reason = (payload.get("promptFeedback") or {}).get("blockReason")
        raise GeminiError(f"Gemini returned no candidates (blockReason={block_reason})")

    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    texts = [part.get("text", "") for part in parts if isinstance(part, dict) and part.get("text")]
    combined = "\n".join(texts).strip()
    if not combined:
        finish_reason = candidates[0].get("finishReason")
        raise GeminiError(f"Gemini candidate contained empty text (finishReason={finish_reason})")
    return combined


def _parse_json_payload(raw_text: str) -> Any:
    """Parse JSON from Gemini response text, stripping optional markdown code fences."""
    cleaned = raw_text.strip()
    fence_match = re.match(r"^```(?:json)?\s*([\s\S]*?)\s*```$", cleaned, flags=re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        # Fallback: locate outermost JSON object or array
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            start = cleaned.find(open_ch)
            end = cleaned.rfind(close_ch)
            if start != -1 and end > start:
                try:
                    return json.loads(cleaned[start : end + 1])
                except json.JSONDecodeError:
                    continue
        raise GeminiError("Gemini returned text that is not valid JSON")


def _post_generate_content(
    *,
    models: list[str],
    contents: list[dict[str, Any]],
    generation_config: dict[str, Any],
    system_instruction: str | None = None,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Call generateContent, rotating API keys on 429/5xx and models on 400/404."""
    keys = get_gemini_key_pool()
    if not keys:
        raise GeminiError("No Gemini API keys configured (GEMINI_API_KEYS / GEMINI_API_KEY_4 / GEMINI_API_KEY_5).")

    global _seconds_lost
    last_error = "stopped after too much time lost to failed calls"
    for model in models:
        config = {**generation_config, "thinkingConfig": _thinking_config(model)}
        body: dict[str, Any] = {"contents": contents, "generationConfig": config}
        if system_instruction:
            body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

        total_attempts = max(len(keys), 3)
        attempt = 0
        while attempt < total_attempts:
            if _seconds_lost >= FAILURE_BUDGET_SECONDS:
                break
            started = time.monotonic()
            try:
                resp = requests.post(
                    f"{GEMINI_API_BASE}/{model}:generateContent",
                    headers={"Content-Type": "application/json", "x-goog-api-key": keys[attempt % len(keys)]},
                    json=body,
                    timeout=timeout,
                )
            except requests.RequestException as exc:
                last_error = f"{model}: {type(exc).__name__}"
                print(f"[gemini_client] {last_error}")
                attempt += 1
                time.sleep(min(1.5 * attempt, 5.0))
                _seconds_lost += time.monotonic() - started
                continue

            if resp.status_code == 200:
                CALL_STATS["ok"] += 1
                return resp.json()

            snippet = resp.text[:300].replace("\n", " ")
            last_error = f"{model}: HTTP {resp.status_code} {snippet}"
            print(f"[gemini_client] {last_error}")

            if resp.status_code == 400 and "thinkingConfig" in config:
                # Thinking options change between model versions; retry once without them.
                del config["thinkingConfig"]
                continue
            if resp.status_code in RETRYABLE_STATUS_CODES or resp.status_code in (400, 401, 403):
                # 400 is also what an invalid API key returns, so give the other keys a chance.
                attempt += 1
                if attempt < total_attempts and _seconds_lost < FAILURE_BUDGET_SECONDS:
                    # Overload (503) spikes last seconds to minutes, so wait longer than for other errors.
                    time.sleep(8.0 * attempt if resp.status_code == 503 else min(1.5 * attempt, 6.0))
                _seconds_lost += time.monotonic() - started
                continue
            break  # e.g. 404: this model is gone, move on to the next one

    CALL_STATS["failed"] += 1
    CALL_STATS["last_error"] = last_error
    raise GeminiError(f"Gemini request failed on every model and key: {last_error}")


def generate_text(
    prompt: str,
    *,
    system_instruction: str | None = None,
    models: list[str] | None = None,
    temperature: float = 0.7,
    max_output_tokens: int = 2048,
) -> str:
    """Generate plain text using Gemini REST API."""
    payload = _post_generate_content(
        models=models or TEXT_MODELS,
        contents=[{"role": "user", "parts": [{"text": prompt}]}],
        system_instruction=system_instruction,
        generation_config={
            "temperature": temperature,
            "maxOutputTokens": max(256, int(max_output_tokens)),
        },
    )
    return _extract_text_from_response(payload)


def generate_json(
    prompt: str,
    *,
    system_instruction: str | None = None,
    models: list[str] | None = None,
    temperature: float = 0.4,
    max_output_tokens: int = 2048,
) -> Any:
    """Generate structured JSON via Gemini REST API."""
    enforced_tokens = max(MIN_JSON_OUTPUT_TOKENS, int(max_output_tokens))
    payload = _post_generate_content(
        models=models or TEXT_MODELS,
        contents=[{"role": "user", "parts": [{"text": prompt}]}],
        system_instruction=system_instruction,
        generation_config={
            "temperature": temperature,
            "maxOutputTokens": enforced_tokens,
            "responseMimeType": "application/json",
        },
    )
    raw_text = _extract_text_from_response(payload)
    return _parse_json_payload(raw_text)


def generate_vision_json(
    prompt: str,
    images: list[tuple[bytes, str]],
    *,
    system_instruction: str | None = None,
    models: list[str] | None = None,
    temperature: float = 0.2,
    max_output_tokens: int = 1024,
) -> Any:
    """Generate structured JSON from multimodal text + base64 images."""
    if not images:
        raise ValueError("generate_vision_json requires at least one (bytes, mime_type) image.")

    enforced_tokens = max(MIN_JSON_OUTPUT_TOKENS, int(max_output_tokens))
    parts: list[dict[str, Any]] = [{"text": prompt}]
    for img_bytes, mime_type in images:
        parts.append(
            {
                "inlineData": {
                    "mimeType": mime_type or "image/jpeg",
                    "data": base64.b64encode(img_bytes).decode("ascii"),
                }
            }
        )

    payload = _post_generate_content(
        models=models or VISION_MODELS,
        contents=[{"role": "user", "parts": parts}],
        system_instruction=system_instruction,
        generation_config={
            "temperature": temperature,
            "maxOutputTokens": enforced_tokens,
            "responseMimeType": "application/json",
        },
    )
    raw_text = _extract_text_from_response(payload)
    return _parse_json_payload(raw_text)

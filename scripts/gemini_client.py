"""
gemini_client.py — REST client for Google Gemini v1beta API with multi-key rotation,
strict thinkingBudget=0 JSON enforcement, and multimodal Vision JSON support.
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
DEFAULT_TEXT_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip() or "gemini-2.5-flash"
DEFAULT_VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", DEFAULT_TEXT_MODEL).strip() or DEFAULT_TEXT_MODEL
THINKING_CONFIG = {"thinkingBudget": 0}
MIN_JSON_OUTPUT_TOKENS = 1024
REQUEST_TIMEOUT_SECONDS = 60
RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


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
                return json.loads(cleaned[start : end + 1])
        raise


def _post_generate_content(
    *,
    model: str,
    contents: list[dict[str, Any]],
    generation_config: dict[str, Any],
    system_instruction: str | None = None,
    timeout: int = REQUEST_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Call Gemini REST generateContent endpoint, rotating API keys on 429/5xx."""
    keys = get_gemini_key_pool()
    if not keys:
        raise GeminiError("No Gemini API keys configured (GEMINI_API_KEYS / GEMINI_API_KEY_4 / GEMINI_API_KEY_5).")

    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    body: dict[str, Any] = {
        "contents": contents,
        "generationConfig": generation_config,
    }
    if system_instruction:
        body["systemInstruction"] = {"parts": [{"text": system_instruction}]}

    last_error: Exception | None = None
    total_attempts = max(len(keys), 2) if len(keys) > 1 else 2

    for attempt in range(total_attempts):
        api_key = keys[attempt % len(keys)]
        try:
            resp = requests.post(
                url,
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
                json=body,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            last_error = exc
            time.sleep(min(1.5 * (attempt + 1), 5.0))
            continue

        if resp.status_code == 200:
            return resp.json()

        if resp.status_code in RETRYABLE_STATUS_CODES or resp.status_code in (401, 403):
            last_error = GeminiError(f"Gemini HTTP {resp.status_code} on key index {attempt % len(keys)}")
            if attempt + 1 < total_attempts:
                time.sleep(min(1.5 * (attempt + 1), 6.0))
            continue

        snippet = resp.text[:300].replace("\n", " ")
        raise GeminiError(f"Gemini HTTP {resp.status_code}: {snippet}")

    raise GeminiError(f"Gemini request failed after {total_attempts} attempts: {last_error}")


def generate_text(
    prompt: str,
    *,
    system_instruction: str | None = None,
    model: str | None = None,
    temperature: float = 0.7,
    max_output_tokens: int = 2048,
) -> str:
    """Generate plain text using Gemini REST API."""
    chosen_model = model or DEFAULT_TEXT_MODEL
    payload = _post_generate_content(
        model=chosen_model,
        contents=[{"role": "user", "parts": [{"text": prompt}]}],
        system_instruction=system_instruction,
        generation_config={
            "temperature": temperature,
            "maxOutputTokens": max(256, int(max_output_tokens)),
            "thinkingConfig": dict(THINKING_CONFIG),
        },
    )
    return _extract_text_from_response(payload)


def generate_json(
    prompt: str,
    *,
    system_instruction: str | None = None,
    model: str | None = None,
    temperature: float = 0.4,
    max_output_tokens: int = 2048,
) -> Any:
    """Generate structured JSON via Gemini REST API with thinkingBudget=0 and >=1024 tokens."""
    chosen_model = model or DEFAULT_TEXT_MODEL
    enforced_tokens = max(MIN_JSON_OUTPUT_TOKENS, int(max_output_tokens))
    payload = _post_generate_content(
        model=chosen_model,
        contents=[{"role": "user", "parts": [{"text": prompt}]}],
        system_instruction=system_instruction,
        generation_config={
            "temperature": temperature,
            "maxOutputTokens": enforced_tokens,
            "responseMimeType": "application/json",
            "thinkingConfig": dict(THINKING_CONFIG),
        },
    )
    raw_text = _extract_text_from_response(payload)
    return _parse_json_payload(raw_text)


def generate_vision_json(
    prompt: str,
    images: list[tuple[bytes, str]],
    *,
    system_instruction: str | None = None,
    model: str | None = None,
    temperature: float = 0.2,
    max_output_tokens: int = 1024,
) -> Any:
    """Generate structured JSON from multimodal text + base64 images with thinkingBudget=0."""
    if not images:
        raise ValueError("generate_vision_json requires at least one (bytes, mime_type) image.")

    chosen_model = model or DEFAULT_VISION_MODEL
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
        model=chosen_model,
        contents=[{"role": "user", "parts": parts}],
        system_instruction=system_instruction,
        generation_config={
            "temperature": temperature,
            "maxOutputTokens": enforced_tokens,
            "responseMimeType": "application/json",
            "thinkingConfig": dict(THINKING_CONFIG),
        },
    )
    raw_text = _extract_text_from_response(payload)
    return _parse_json_payload(raw_text)

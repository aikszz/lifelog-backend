"""
AI document understanding, per spec section 7: not just OCR — the
model should read the document AND reason about it (e.g. compute a
warranty expiration date from "12 months from purchase" + a purchase
date). Uses Google's Gemini API (vision + JSON mode) — one call does
extraction + reasoning + classification, no separate OCR step needed.

Resilience: temporary Gemini errors (503 overloaded, 429 rate limit, etc.)
are retried with exponential backoff, then the request falls back to the
next model in MODEL_CHAIN.
"""
import base64
import json
import logging
import random
import time
from datetime import date

from django.conf import settings
from google import genai
from google.genai import types

logger = logging.getLogger("api")

# Primary model first, then fallbacks. Verify these IDs in Google AI Studio
# (model names change often).
MODEL_CHAIN = [
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
]

# Substrings that mark an error as temporary and worth retrying.
RETRYABLE_MARKERS = (
    "503",
    "UNAVAILABLE",
    "429",
    "RESOURCE_EXHAUSTED",
    "500",
    "INTERNAL",
    "504",
    "DEADLINE",
)

RETRIES_PER_MODEL = 3

EXTRACTION_SYSTEM_PROMPT = """You are a document-understanding engine for LifeLog, \
an app that turns paperwork into reminders and tasks.

Given a photo of a document (receipt, bill, warranty card, appointment slip, \
notice, etc), extract structured information and reason about implied dates \
(e.g. "warranty valid for 12 months from purchase" + a purchase date means you \
must CALCULATE the expiration date yourself).

Respond with ONLY a single JSON object matching exactly this shape:

{
  "document_type": "string, e.g. 'Electronics Receipt'",
  "category": "one of: receipt, bill, subscription, warranty, contract, \
appointment, insurance, vehicle, household, education, work, travel, personal, other",
  "title": "short human-readable title for this item",
  "summary": "1-2 sentence plain-language summary",
  "merchant_or_company": "string or null",
  "amount": "string or null, e.g. '3999.00'",
  "purchase_or_issue_date": "YYYY-MM-DD or null",
  "important_dates": [
    {"label": "e.g. 'Return Deadline'", "date": "YYYY-MM-DD", "reasoning": "how this was calculated"}
  ],
  "is_recurring": "boolean",
  "recurring_frequency": "one of: weekly, monthly, yearly, null",
  "confidence": "float 0.0-1.0, your overall confidence in this extraction"
}

If a field cannot be determined, use null. Never fabricate a date or amount \
that isn't stated or clearly computable from what's stated."""


class ExtractionError(Exception):
    pass


def _is_retryable(exc: Exception) -> bool:
    text = str(exc)
    return any(marker in text for marker in RETRYABLE_MARKERS)


def _generate_with_fallback(client, contents, config):
    """Try each model in MODEL_CHAIN. For each model, retry temporary
    errors with exponential backoff (1s, 2s, 4s + jitter). Non-temporary
    errors (bad API key, bad request) are raised immediately."""
    last_exc = None

    for model in MODEL_CHAIN:
        for attempt in range(RETRIES_PER_MODEL):
            try:
                return client.models.generate_content(
                    model=model,
                    contents=contents,
                    config=config,
                )
            except Exception as exc:
                last_exc = exc
                if not _is_retryable(exc):
                    raise
                wait = (2 ** attempt) + random.random()
                logger.warning(
                    "Gemini %s failed (attempt %d/%d): %s. Retrying in %.1fs",
                    model, attempt + 1, RETRIES_PER_MODEL, exc, wait,
                )
                time.sleep(wait)

        logger.warning("Gemini model %s still unavailable, trying next model.", model)

    raise last_exc


def analyze_document_image(image_base64: str, media_type: str = "image/jpeg") -> dict:
    """Send a captured document image to Gemini and get back structured
    extraction. Raises ExtractionError on any failure so callers can
    return a clean 502 rather than a raw exception."""
    if not settings.GEMINI_API_KEY:
        raise ExtractionError("GEMINI_API_KEY is not configured on the server.")

    try:
        image_bytes = base64.b64decode(image_base64, validate=True)
    except Exception as exc:
        raise ExtractionError("image_base64 is not valid base64 data.") from exc

    client = genai.Client(api_key=settings.GEMINI_API_KEY)

    try:
        response = _generate_with_fallback(
            client,
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type=media_type),
                "Extract the structured information from this document.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=EXTRACTION_SYSTEM_PROMPT,
                response_mime_type="application/json",
            ),
        )
    except Exception as exc:  # network/auth/API errors
        if _is_retryable(exc):
            raise ExtractionError(
                "The AI service is busy right now. Please try again in a moment."
            ) from exc
        raise ExtractionError(f"Gemini API request failed: {exc}") from exc

    raw_text = (response.text or "").strip()

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Could not parse AI response as JSON: {exc}") from exc

VOICE_PARSE_SYSTEM_PROMPT = """You are a voice-command parser for LifeLog, an app \
that turns spoken reminders into tasks.

The user spoke a command like "Remind me to renew my driver's license next month" \
or "Remind me every six months to change the aircon filter." Extract a task from it.

Respond with ONLY a single JSON object matching exactly this shape:

{
  "title": "short task title, e.g. 'Renew driver's license'",
  "category": "one of: receipt, bill, subscription, warranty, contract, \
appointment, insurance, vehicle, household, education, work, travel, personal, other",
  "suggested_date": "YYYY-MM-DD or null — compute this from today's date and any \
relative time mentioned (e.g. 'next month', 'in two weeks'). Today's date is {today}.",
  "is_recurring": "boolean — true if they mentioned a repeat interval",
  "recurring_frequency": "one of: weekly, monthly, yearly, null"
}

If no date was mentioned at all, suggested_date is null. Never fabricate a date \
that wasn't stated or clearly computable."""


def parse_voice_command(text: str, today: date | None = None) -> dict:
    """Send transcribed voice text to Gemini and get back a structured
    task suggestion. Uses the same retry + model-fallback chain as
    document analysis. `today` should be the phone's local date."""
    if not settings.GEMINI_API_KEY:
        raise ExtractionError("GEMINI_API_KEY is not configured on the server.")

    today_str = (today or date.today()).isoformat()
    prompt = VOICE_PARSE_SYSTEM_PROMPT.replace("{today}", today_str)

    client = genai.Client(api_key=settings.GEMINI_API_KEY)

    try:
        response = _generate_with_fallback(
            client,
            contents=[text],
            config=types.GenerateContentConfig(
                system_instruction=prompt,
                response_mime_type="application/json",
            ),
        )
    except Exception as exc:
        logger.exception("Gemini API request failed (voice parsing)")
        if _is_retryable(exc):
            raise ExtractionError(
                "The AI service is busy right now. Please try again in a moment."
            ) from exc
        raise ExtractionError(f"Gemini API request failed: {exc}") from exc

    raw_text = (response.text or "").strip()
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Could not parse AI response as JSON: {exc}") from exc

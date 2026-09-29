"""
AI document understanding, per spec section 7: not just OCR — the
model should read the document AND reason about it (e.g. compute a
warranty expiration date from "12 months from purchase" + a purchase
date). Uses Google's Gemini API (vision + JSON mode) — one call does
extraction + reasoning + classification, no separate OCR step needed.
"""
import base64
import json

from django.conf import settings
from google import genai
from google.genai import types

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


def analyze_document_image(image_base64: str, media_type: str = "image/jpeg") -> dict:
    """Send a captured document image to Gemini and get back structured
    extraction. Raises ExtractionError on any failure so callers can
    return a clean 502 rather than a raw exception."""
    if not settings.GEMINI_API_KEY:
        raise ExtractionError("GEMINI_API_KEY is not configured on the server.")

    try:
        image_bytes = base64.b64decode(image_base64)
    except Exception as exc:
        raise ExtractionError(f"Invalid image data: {exc}") from exc

    client = genai.Client(api_key=settings.GEMINI_API_KEY)

    try:
        response = client.models.generate_content(
            model="gemini-flash-latest",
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
        raise ExtractionError(f"Gemini API request failed: {exc}") from exc

    raw_text = (response.text or "").strip()

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Could not parse AI response as JSON: {exc}") from exc
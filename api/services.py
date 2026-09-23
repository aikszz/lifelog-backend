"""
AI document understanding, per spec section 7: not just OCR — the
model should read the document AND reason about it (e.g. compute a
warranty expiration date from "12 months from purchase date").

This calls Claude's vision capability directly with the image, and
asks for ONLY a JSON object back (no OCR step, no separate NLP step —
one model call does extraction + reasoning + classification).
"""
import json

import anthropic
from django.conf import settings

EXTRACTION_SYSTEM_PROMPT = """You are a document-understanding engine for LifeLog, \
an app that turns paperwork into reminders and tasks.

Given a photo of a document (receipt, bill, warranty card, appointment slip, \
notice, etc), extract structured information and reason about implied dates \
(e.g. "warranty valid for 12 months from purchase" + a purchase date means you \
must CALCULATE the expiration date yourself).

Respond with ONLY a single JSON object, no other text, no markdown fences, \
matching exactly this shape:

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
    """Send a captured document image to Claude and get back structured
    extraction. Raises ExtractionError on any failure so callers can
    return a clean 502 rather than a raw exception."""
    if not settings.ANTHROPIC_API_KEY:
        raise ExtractionError("ANTHROPIC_API_KEY is not configured on the server.")

    client = anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY)

    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=1024,
            system=EXTRACTION_SYSTEM_PROMPT,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": media_type,
                                "data": image_base64,
                            },
                        },
                        {
                            "type": "text",
                            "text": "Extract the structured information from this document.",
                        },
                    ],
                }
            ],
        )
    except Exception as exc:  # network/auth/API errors
        raise ExtractionError(f"Claude API request failed: {exc}") from exc

    text_blocks = [b.text for b in response.content if getattr(b, "type", None) == "text"]
    raw_text = "".join(text_blocks).strip()

    # Defensive: strip markdown fences if the model added them anyway.
    if raw_text.startswith("```"):
        raw_text = raw_text.strip("`")
        if raw_text.startswith("json"):
            raw_text = raw_text[4:].strip()

    try:
        return json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ExtractionError(f"Could not parse AI response as JSON: {exc}") from exc

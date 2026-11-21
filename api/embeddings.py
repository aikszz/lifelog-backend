"""Meaning-vectors ("embeddings") for LifeItems.

Never raises to its callers (no key / API error -> None), every lookup is
scoped to ONE user, and queries .defer("embedding") so vectors stay in the DB.
Distances are cosine distances: 0.0 = same meaning, about 1.0 = unrelated.
"""
import logging
import math

from django.conf import settings
from django.db import connections
from google import genai
from google.genai import types
from pgvector.django import CosineDistance

from .models import EMBEDDING_DIMENSIONS, LifeItem

logger = logging.getLogger("api")

DUPLICATE_DISTANCE = 0.15   # closer than this: "you may already have this"
CATEGORY_DISTANCE = 0.25    # closer than this: borrow the neighbour's category
SEARCH_DISTANCE = 0.45      # ?q= results must be closer than this
MAX_EMBED_CHARS = 2000
REQUEST_TIMEOUT_MS = 8_000


def embedding_text(title: str, category: str, summary: str) -> str:
    parts = [(title or "").strip(), (category or "").strip(), (summary or "").strip()]
    return " | ".join(p for p in parts if p)


def generate_embedding(text: str):
    """A list of 768 floats for `text`, or None if it cannot be made."""
    text = (text or "").strip()[:MAX_EMBED_CHARS]
    if not text or not settings.GEMINI_API_KEY:
        return None
    try:
        client = genai.Client(
            api_key=settings.GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS),
        )
        response = client.models.embed_content(
            model=settings.EMBEDDING_MODEL,
            contents=text,
            config=types.EmbedContentConfig(
                task_type="SEMANTIC_SIMILARITY",
                output_dimensionality=EMBEDDING_DIMENSIONS,
            ),
        )
        values = [float(v) for v in response.embeddings[0].values]
    except Exception as exc:
        logger.warning("Embedding request failed: %s", exc)
        return None

    if len(values) != EMBEDDING_DIMENSIONS:
        logger.warning("Embedding had %s numbers, expected %s", len(values), EMBEDDING_DIMENSIONS)
        return None
    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0:
        return None
    return [v / norm for v in values]


def embed_item_fields(title: str, category: str, summary: str):
    return generate_embedding(embedding_text(title, category, summary))


def _python_distance(a, b) -> float:
    """Cosine distance in plain Python (only used when the database is not Postgres)."""
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 1.0
    return 1.0 - dot / (na * nb)


def rank_by_similarity(queryset, query_vector, max_distance=None, limit=None):
    """Items of `queryset` ordered closest-first, each with a `.distance`.
    The caller scopes `queryset` to one user."""
    qs = queryset.filter(embedding__isnull=False).defer("embedding")

    if connections[qs.db].vendor == "postgresql":
        qs = qs.annotate(distance=CosineDistance("embedding", query_vector))
        if max_distance is not None:
            qs = qs.filter(distance__lt=max_distance)
        qs = qs.order_by("distance", "-created_at", "-pk")
        return qs[:limit] if limit else qs

    scored = []
    for pk, vec in qs.values_list("pk", "embedding"):
        distance = _python_distance(query_vector, vec)
        if max_distance is None or distance < max_distance:
            scored.append((distance, pk))
    scored.sort()
    if limit:
        scored = scored[:limit]
    by_pk = {obj.pk: obj for obj in qs.filter(pk__in=[pk for _, pk in scored])}
    ranked = []
    for distance, pk in scored:
        obj = by_pk[pk]
        obj.distance = distance
        ranked.append(obj)
    return ranked


def find_similar_items(user, query_vector, limit=5):
    """The `user`'s own items closest in meaning to `query_vector`."""
    if query_vector is None:
        return []
    return list(rank_by_similarity(LifeItem.objects.filter(user=user), query_vector, limit=limit))
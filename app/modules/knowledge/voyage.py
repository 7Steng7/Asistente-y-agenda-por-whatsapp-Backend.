"""Minimal client for the Voyage embeddings API (ADR 0017). Never logs the texts."""

from dataclasses import dataclass
from typing import Literal

import httpx

from app.core.config import get_settings
from app.modules.knowledge.models import DIMENSIONS

_transport: httpx.AsyncBaseTransport | None = None  # tests replace it with a fake
BATCH = 128  # Voyage accepts up to 1,000 texts per request


class PermanentError(Exception):
    """Voyage rejected the request or there is no API key. Retrying won't help."""


class TemporaryError(Exception):
    """Network problem, rate limit or outage. The job is retried."""


@dataclass
class Embeddings:
    vectors: list[list[float]]
    tokens: int


async def embed(texts: list[str], input_type: Literal["document", "query"]) -> Embeddings:
    settings = get_settings()
    if settings.voyage_api_key is None:
        raise PermanentError("VOYAGE_API_KEY is not configured")
    headers = {"Authorization": f"Bearer {settings.voyage_api_key.get_secret_value()}"}
    result = Embeddings(vectors=[], tokens=0)
    async with httpx.AsyncClient(transport=_transport, timeout=30) as http:
        for start in range(0, len(texts), BATCH):
            payload = {
                "input": texts[start : start + BATCH],
                "model": settings.voyage_model,
                "input_type": input_type,
                "output_dimension": DIMENSIONS,
            }
            try:
                response = await http.post(settings.voyage_url, json=payload, headers=headers)
            except httpx.TransportError as exc:
                raise TemporaryError(type(exc).__name__) from exc
            if response.status_code == 429 or response.status_code >= 500:
                raise TemporaryError(f"HTTP {response.status_code}")
            if response.status_code >= 400:
                raise PermanentError(f"HTTP {response.status_code}")
            body = response.json()
            data = sorted(body["data"], key=lambda item: item["index"])
            result.vectors += [item["embedding"] for item in data]
            result.tokens += int(body.get("usage", {}).get("total_tokens", 0))
    return result

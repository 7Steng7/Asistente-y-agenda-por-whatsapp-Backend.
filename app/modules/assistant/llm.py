"""Single entry point to the Messages API, so tests can replace it."""

from typing import Any

from anthropic import AsyncAnthropic
from anthropic.types import Message

from app.core.config import get_settings

_client: AsyncAnthropic | None = None


class TemporaryError(Exception):
    """Network problem, rate limit or overload. The job is retried."""


def _get_client() -> AsyncAnthropic:
    global _client  # one HTTP connection pool per process
    if _client is None:
        key = get_settings().anthropic_api_key
        _client = AsyncAnthropic(api_key=key.get_secret_value() if key else None, max_retries=2)
    return _client


async def create(**params: Any) -> Message:
    return await _get_client().messages.create(**params)


# USD per million tokens, from Anthropic's price list (2026-11). Update when prices change.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int, cache_read: int = 0) -> float:
    price_in, price_out = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    cost = input_tokens * price_in + cache_read * price_in * 0.1 + output_tokens * price_out
    return round(cost / 1_000_000, 8)

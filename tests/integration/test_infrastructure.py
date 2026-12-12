import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest
from beanie import PydanticObjectId

from app.core import events
from app.core.errors import BadRequest, TooManyRequests
from app.core.pagination import decode_cursor, encode_cursor
from app.core.rate_limit import hit
from app.core.redis import get_redis

pytestmark = pytest.mark.usefixtures("database")


async def test_events_reach_only_the_company_channel():
    company, other = PydanticObjectId(), PydanticObjectId()
    pubsub = get_redis().pubsub()
    await pubsub.subscribe(events.channel(company))
    await pubsub.get_message(timeout=1)  # subscription confirmation

    await events.publish(other, {"type": "message.created", "conversation_id": "x"})
    await events.publish(company, {"type": "message.created", "conversation_id": "y"})

    message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=2)
    assert json.loads(message["data"]) == {"type": "message.created", "conversation_id": "y"}
    assert await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.2) is None
    await pubsub.aclose()


async def test_rate_limit_counts_per_key_and_reports_retry_after():
    for _ in range(3):
        await hit("login:1.2.3.4", limit=3, window_seconds=60)
    with pytest.raises(TooManyRequests) as error:
        await hit("login:1.2.3.4", limit=3, window_seconds=60)
    assert 0 < error.value.retry_after <= 60
    await hit("login:5.6.7.8", limit=3, window_seconds=60)


async def test_rate_limit_resets_with_the_window():
    await hit("short", limit=1, window_seconds=1)
    await asyncio.sleep(1.1)
    await hit("short", limit=1, window_seconds=1)


def test_cursor_round_trip_and_rejects_garbage():
    when, oid = datetime.now(UTC).replace(microsecond=123000), PydanticObjectId()
    assert decode_cursor(encode_cursor(when, oid)) == (when, oid)
    for bad in ["nope", encode_cursor(when, oid)[:-3], ""]:
        with pytest.raises(BadRequest):
            decode_cursor(bad)
    assert decode_cursor(encode_cursor(when - timedelta(days=1), oid))[0] < when

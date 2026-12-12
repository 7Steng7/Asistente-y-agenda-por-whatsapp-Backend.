"""Worker process: uv run saq app.workers.main.settings"""

import logging
from typing import Any

from app.core.config import get_settings
from app.core.db import init_db
from app.core.queue import get_queue
from app.core.redis import close_redis
from app.workers import jobs

logging.basicConfig(level=logging.INFO)


async def startup(ctx: dict[str, Any]) -> None:
    ctx["mongo"] = await init_db(get_settings())


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["mongo"].close()
    await close_redis()


settings = {
    "queue": get_queue(),
    "functions": [jobs.deliver_message, jobs.reply_to_customer, jobs.index_knowledge],
    "concurrency": 10,
    "startup": startup,
    "shutdown": shutdown,
}

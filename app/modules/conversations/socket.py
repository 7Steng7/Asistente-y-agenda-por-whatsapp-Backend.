"""Real-time channel of the panel (ADR 0008 and 0015)."""

import asyncio
import contextlib

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core import events
from app.core.errors import Unauthorized
from app.core.redis import get_redis
from app.core.security import is_allowed_origin
from app.modules.auth.dependencies import SESSION_COOKIE, authenticate

router = APIRouter()

UNAUTHORIZED = 4401
FORBIDDEN_ORIGIN = 4403
SESSION_RECHECK_SECONDS = 60


@router.websocket("/ws/panel")
async def panel_socket(websocket: WebSocket) -> None:
    # Accept first so the close code reaches the browser; nothing is sent before the checks.
    await websocket.accept()
    origin = websocket.headers.get("origin")
    if origin and not is_allowed_origin(origin):
        await websocket.close(code=FORBIDDEN_ORIGIN)
        return
    token = websocket.cookies.get(SESSION_COOKIE)
    try:
        user = await authenticate(token)
    except Unauthorized:
        await websocket.close(code=UNAUTHORIZED)
        return

    pubsub = get_redis().pubsub()
    await pubsub.subscribe(events.channel(user.company_id))

    async def forward() -> None:
        async for message in pubsub.listen():
            if message["type"] == "message":
                await websocket.send_text(message["data"])

    async def until_client_leaves() -> None:
        with contextlib.suppress(WebSocketDisconnect):
            while True:
                await websocket.receive_text()

    async def until_session_ends() -> None:
        # A logout, a removed member or an expired session closes open sockets too.
        while True:
            await asyncio.sleep(SESSION_RECHECK_SECONDS)
            try:
                await authenticate(token)
            except Unauthorized:
                return

    await websocket.send_json({"type": "ready"})
    tasks = [
        asyncio.create_task(forward()),
        asyncio.create_task(until_client_leaves()),
        session := asyncio.create_task(until_session_ends()),
    ]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if session in done:
            await websocket.close(code=UNAUTHORIZED)
    finally:
        for task in tasks:
            task.cancel()
        await pubsub.aclose()

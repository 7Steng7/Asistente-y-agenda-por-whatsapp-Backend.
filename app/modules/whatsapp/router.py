import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, status
from fastapi.responses import PlainTextResponse

from app.core.errors import BadRequest
from app.modules.auth.dependencies import CurrentUserDep, get_current_user
from app.modules.whatsapp import service
from app.modules.whatsapp.schemas import (
    SimulatorConversation,
    SimulatorMessage,
    SimulatorMessageIn,
    SimulatorSent,
)

webhook_router = APIRouter(prefix="/webhooks/whatsapp", tags=["whatsapp"])
simulator_router = APIRouter(
    prefix="/simulator", tags=["simulator"], dependencies=[Depends(get_current_user)]
)


@webhook_router.get("", response_class=PlainTextResponse, summary="Meta verification")
async def verify(
    mode: Annotated[str | None, Query(alias="hub.mode")] = None,
    token: Annotated[str | None, Query(alias="hub.verify_token")] = None,
    challenge: Annotated[str | None, Query(alias="hub.challenge")] = None,
) -> str:
    return service.check_subscription(mode, token, challenge)


@webhook_router.post("", summary="Incoming messages and delivery statuses")
async def receive(
    request: Request,
    signature: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
) -> dict[str, str]:
    raw = await request.body()
    service.check_signature(raw, signature)
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise BadRequest("El cuerpo no es JSON.") from exc
    await service.process_webhook(payload)
    return {"status": "ok"}


@simulator_router.post("/messages", status_code=status.HTTP_201_CREATED)
async def simulate(body: SimulatorMessageIn, user: CurrentUserDep) -> SimulatorSent:
    conversation = await service.simulate_customer_message(user, body.content)
    return SimulatorSent(conversation_id=str(conversation.id))


@simulator_router.get("/conversation")
async def simulator_conversation(user: CurrentUserDep) -> SimulatorConversation:
    conversation, messages = await service.simulator_conversation(user)
    return SimulatorConversation(
        conversation_id=str(conversation.id) if conversation else None,
        status=conversation.status if conversation else None,
        messages=[
            SimulatorMessage(
                id=str(m.id),
                author=m.author,
                content=m.content,
                created_at=m.created_at,
                delivery_status=m.delivery_status,
                trace=m.trace,
            )
            for m in messages
        ],
    )


@simulator_router.post("/reset", status_code=status.HTTP_204_NO_CONTENT)
async def reset(user: CurrentUserDep) -> None:
    await service.reset_simulator(user)

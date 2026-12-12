"""Scheduling tools for the assistant (ADR 0009, ADR 0022).

The model proposes; the code validates every time and only books after the customer
answers. Customers can only reach their own appointments.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId

from app.core import clock
from app.core.errors import NotFound
from app.modules.appointments import service as appointments
from app.modules.appointments.models import Appointment, AppointmentSlot
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Conversation, Proposal
from app.modules.tenants.models import WEEKDAYS, Tenant

PROPOSAL_LIFETIME = timedelta(minutes=30)
DAY_NAMES = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MONTHS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


_LOCAL_TIME = {"type": "string", "description": "Fecha y hora local, formato YYYY-MM-DDTHH:MM"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "check_availability",
        "description": "Horarios libres de un servicio en una fecha (hora local del negocio).",
        "input_schema": _schema(
            {
                "service_id": {"type": "string"},
                "date": {"type": "string", "description": "YYYY-MM-DD"},
            }
        ),
    },
    {
        "name": "propose_booking",
        "description": (
            "Guarda una propuesta de cita. No reserva nada: después pide al cliente que confirme."
        ),
        "input_schema": _schema({"service_id": {"type": "string"}, "starts_at": _LOCAL_TIME}),
    },
    {
        "name": "propose_reschedule",
        "description": (
            "Guarda una propuesta para mover una cita del cliente. Después pide que confirme."
        ),
        "input_schema": _schema({"appointment_id": {"type": "string"}, "starts_at": _LOCAL_TIME}),
    },
    {
        "name": "propose_cancellation",
        "description": (
            "Guarda una propuesta para cancelar una cita del cliente. Después pide que confirme."
        ),
        "input_schema": _schema({"appointment_id": {"type": "string"}}),
    },
    {
        "name": "confirm_proposal",
        "description": (
            "Ejecuta la propuesta pendiente. Úsala solo cuando el cliente ya respondió que sí "
            "a la propuesta en un mensaje posterior."
        ),
        "input_schema": _schema({}),
    },
]
for _tool in TOOLS:
    _tool["strict"] = True
NAMES = {tool["name"] for tool in TOOLS}


@dataclass
class Context:
    tenant: Tenant
    conversation: Conversation
    waiting_message_id: PydanticObjectId  # the customer message being answered


@dataclass
class Result:
    content: str
    is_error: bool = False


def enabled(tenant: Tenant) -> bool:
    return bool(tenant.services) and any(tenant.opening_hours.values())


# --- What the model reads --------------------------------------------------------------------


def describe_local(tenant: Tenant, moment: datetime) -> str:
    local = moment.astimezone(ZoneInfo(tenant.timezone))
    return f"{DAY_NAMES[local.weekday()]} {local.day} {MONTHS[local.month - 1]} {local:%H:%M}"


def business_schedule(tenant: Tenant) -> str:
    """Services and opening hours, stable for the cached part of the prompt."""
    lines = ["Servicios (usa el id en las herramientas):"]
    for service in tenant.services:
        price = f", ${service.price:,}".replace(",", ".") if service.price is not None else ""
        extra = f". {service.description}" if service.description else ""
        lines.append(
            f"- {service.name} (id: {service.id}, {service.duration_minutes} min{price}){extra}"
        )
    lines += ["", "Horario de atención:"]
    for index, weekday in enumerate(WEEKDAYS):
        blocks = tenant.opening_hours.get(weekday, [])
        hours = ", ".join(f"{b.start}-{b.end}" for b in blocks) if blocks else "cerrado"
        lines.append(f"- {DAY_NAMES[index]}: {hours}")
    return "\n".join(lines)


async def customer_state(tenant: Tenant, conversation: Conversation) -> str:
    """The customer's appointments and pending proposal; changes every turn, so not cached."""
    upcoming = await appointments.upcoming_for_contact(tenant.id, conversation.contact.id)
    lines = ["Citas próximas del cliente:"]
    lines += [
        f"- {describe_local(tenant, a.starts_at)} · {a.service_name} (id: {a.id})" for a in upcoming
    ] or ["- ninguna"]
    if conversation.proposal:
        lines.append(f"Propuesta pendiente de confirmar: {conversation.proposal.summary}")
    return "\n".join(lines)


# --- Running the tools -----------------------------------------------------------------------


async def run(context: Context, name: str, arguments: dict[str, Any]) -> Result:
    try:
        if name == "check_availability":
            return await _check_availability(context, arguments)
        if name == "propose_booking":
            return await _propose_booking(context, arguments)
        if name == "propose_reschedule":
            return await _propose_reschedule(context, arguments)
        if name == "propose_cancellation":
            return await _propose_cancellation(context, arguments)
        if name == "confirm_proposal":
            return await _confirm(context)
    except (appointments.SchedulingError, NotFound) as exc:
        return Result(exc.detail or "No se pudo.", is_error=True)
    except ValueError:
        return Result("Revisa el formato de la fecha y hora.", is_error=True)
    return Result(f"La herramienta {name} no existe.", is_error=True)


async def _check_availability(context: Context, arguments: dict[str, Any]) -> Result:
    day = date.fromisoformat(str(arguments["date"]))
    starts = await appointments.available_starts(context.tenant, str(arguments["service_id"]), day)
    if not starts:
        return Result("No hay horarios libres ese día.")
    zone = ZoneInfo(context.tenant.timezone)
    times = ", ".join(f"{s.astimezone(zone):%H:%M}" for s in starts)
    return Result(f"Horarios libres el {day.isoformat()}: {times}")


def _parse_local(tenant: Tenant, value: Any) -> datetime:
    naive = datetime.fromisoformat(str(value)).replace(tzinfo=None)
    return naive.replace(tzinfo=ZoneInfo(tenant.timezone))


async def _is_free(
    tenant: Tenant, starts_at: datetime, minutes: int, ignore: PydanticObjectId | None = None
) -> bool:
    filters: list[Any] = [
        AppointmentSlot.starts_at >= starts_at,
        AppointmentSlot.starts_at < starts_at + timedelta(minutes=minutes),
    ]
    if ignore is not None:
        filters.append(AppointmentSlot.appointment_id != ignore)
    return await AppointmentSlot.scoped(tenant.id, *filters).count() == 0


async def _own_active(context: Context, appointment_id: Any) -> Appointment:
    try:
        object_id = PydanticObjectId(str(appointment_id))
    except Exception as exc:
        raise NotFound("Esa cita no existe.") from exc
    appointment = await appointments.get_appointment(
        context.tenant.id, object_id, contact_id=context.conversation.contact.id
    )
    if appointment.status == "cancelled":
        raise appointments.SchedulingError("Esa cita ya está cancelada.")
    return appointment


async def _save(context: Context, **fields: Any) -> Result:
    proposal = Proposal(
        created_at=clock.utcnow(), after_message_id=context.waiting_message_id, **fields
    )
    await conversations.set_proposal(context.tenant.id, context.conversation.id, proposal)
    context.conversation.proposal = proposal
    return Result(
        f"Propuesta guardada: {proposal.summary}. Aún no está hecha: pide al cliente que "
        "confirme y espera su respuesta."
    )


async def _propose_booking(context: Context, arguments: dict[str, Any]) -> Result:
    tenant = context.tenant
    service = appointments.find_service(tenant, str(arguments["service_id"]))
    starts_at = _parse_local(tenant, arguments["starts_at"])
    appointments.check_start(tenant, service, starts_at)
    if not await _is_free(tenant, starts_at, service.duration_minutes):
        raise appointments.SchedulingError(appointments.TAKEN)
    return await _save(
        context,
        action="book",
        service_id=service.id,
        starts_at=starts_at,
        summary=f"agendar {service.name} el {describe_local(tenant, starts_at)}",
    )


async def _propose_reschedule(context: Context, arguments: dict[str, Any]) -> Result:
    tenant = context.tenant
    appointment = await _own_active(context, arguments["appointment_id"])
    starts_at = _parse_local(tenant, arguments["starts_at"])
    service = appointments.find_service(tenant, appointment.service_id)
    appointments.check_start(tenant, service, starts_at)
    if not await _is_free(tenant, starts_at, appointment.duration_minutes, appointment.id):
        raise appointments.SchedulingError(appointments.TAKEN)
    return await _save(
        context,
        action="reschedule",
        appointment_id=appointment.id,
        starts_at=starts_at,
        summary=(
            f"mover {appointment.service_name} del {describe_local(tenant, appointment.starts_at)}"
            f" al {describe_local(tenant, starts_at)}"
        ),
    )


async def _propose_cancellation(context: Context, arguments: dict[str, Any]) -> Result:
    appointment = await _own_active(context, arguments["appointment_id"])
    return await _save(
        context,
        action="cancel",
        appointment_id=appointment.id,
        summary=(
            f"cancelar {appointment.service_name} del "
            f"{describe_local(context.tenant, appointment.starts_at)}"
        ),
    )


async def _confirm(context: Context) -> Result:
    proposal = context.conversation.proposal
    if proposal is None:
        return Result("No hay ninguna propuesta pendiente.", is_error=True)
    if proposal.after_message_id == context.waiting_message_id:
        return Result(
            "El cliente todavía no respondió a la propuesta. Pide que la confirme y espera.",
            is_error=True,
        )
    tenant, conversation = context.tenant, context.conversation
    await conversations.set_proposal(tenant.id, conversation.id, None)
    context.conversation.proposal = None
    if clock.utcnow() - proposal.created_at > PROPOSAL_LIFETIME:
        return Result("La propuesta venció. Revisa los horarios y propón de nuevo.", is_error=True)

    contact_id = conversation.contact.id
    if proposal.action == "book" and proposal.service_id and proposal.starts_at:
        appointment = await appointments.book(
            tenant.id,
            contact_id=contact_id,
            service_id=proposal.service_id,
            starts_at=proposal.starts_at,
            created_by="assistant",
            conversation_id=conversation.id,
        )
        note, outcome = "Cita agendada por el asistente", "appointment_created"
    elif proposal.action == "reschedule" and proposal.appointment_id and proposal.starts_at:
        appointment = await appointments.reschedule(
            tenant.id, proposal.appointment_id, proposal.starts_at, contact_id=contact_id
        )
        note, outcome = "Cita movida por el asistente", "appointment_created"
    elif proposal.action == "cancel" and proposal.appointment_id:
        appointment = await appointments.cancel(
            tenant.id, proposal.appointment_id, contact_id=contact_id
        )
        note, outcome = "Cita cancelada por el asistente", "appointment_cancelled"
    else:
        return Result("La propuesta está incompleta. Propón de nuevo.", is_error=True)

    when = describe_local(tenant, appointment.starts_at)
    await conversations.add_system_note(
        tenant.id, conversation.id, f"{note}: {appointment.service_name}, {when}"
    )
    await conversations.set_outcome(tenant.id, conversation.id, outcome)
    return Result(f"Hecho: {proposal.summary}. Ya puedes confirmarlo al cliente.")

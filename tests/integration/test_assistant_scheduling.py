from datetime import timedelta

import pytest

from app.modules.appointments import service as appointments
from app.modules.appointments.models import Appointment
from app.modules.assistant import llm
from app.modules.assistant import service as assistant
from app.modules.conversations import service as conversations
from app.modules.conversations.models import Contact
from tests.factories import customer_writes
from tests.fake_claude import FakeClaude, calls, says
from tests.scheduling import NOW, freeze, local, make_clinic

pytestmark = pytest.mark.usefixtures("database")


@pytest.fixture(autouse=True)
def now(monkeypatch):
    freeze(monkeypatch)


@pytest.fixture
def claude(monkeypatch) -> FakeClaude:
    fake = FakeClaude()
    monkeypatch.setattr(llm, "create", fake.create)
    return fake


async def chat(content="Quiero una limpieza el martes"):
    company, _ = await make_clinic()
    incoming = await customer_writes(company, content)
    await incoming.contact.set({Contact.privacy_notice_sent_at: NOW})
    return company, incoming


def system_text(request) -> str:
    return "".join(block["text"] for block in request["system"])


async def test_offers_scheduling_tools_and_knows_the_services(claude):
    company, incoming = await chat()
    await appointments.book(
        company.id,
        contact_id=incoming.contact.id,
        service_id="checkup",
        starts_at=local(19, 9),
        created_by="staff",
    )
    claude.will(says("Hola"))

    await assistant.reply(company.id, incoming.conversation.id)

    request = claude.requests[0]
    names = {tool["name"] for tool in request["tools"]}
    assert {"check_availability", "propose_booking", "confirm_proposal"} <= names
    text = system_text(request)
    assert "Limpieza" in text and "cleaning" in text and "40 min" in text
    assert "lunes: 08:00-12:00, 14:00-18:00" in text
    assert "Valoración" in text and "sábado 19 dic 09:00" in text  # the customer's appointment


async def test_check_availability_lists_local_times(claude):
    company, incoming = await chat()
    claude.will(
        calls("check_availability", service_id="cleaning", date="2026-12-15"),
        says("Tengo estos horarios..."),
    )

    await assistant.reply(company.id, incoming.conversation.id)

    [result] = claude.tool_results(1)
    assert result["is_error"] is False
    assert "08:00" in result["content"] and "11:15" in result["content"]


async def test_cannot_confirm_in_the_same_turn_it_proposed(claude):
    company, incoming = await chat()
    claude.will(
        calls("propose_booking", service_id="cleaning", starts_at="2026-12-15T09:00"),
        calls("confirm_proposal"),
        says("¿Confirmas la cita?"),
    )

    await assistant.reply(company.id, incoming.conversation.id)

    [result] = claude.tool_results(2)
    assert result["is_error"] is True
    assert "confirme" in result["content"]
    assert await Appointment.scoped(company.id).count() == 0


async def test_books_after_the_customer_confirms(claude, events):
    company, incoming = await chat()
    conversation_id = incoming.conversation.id
    claude.will(
        calls("propose_booking", service_id="cleaning", starts_at="2026-12-15T09:00"),
        says("Te propongo martes 15 a las 9:00. ¿Confirmas?"),
    )
    await assistant.reply(company.id, conversation_id)
    await customer_writes(company, "Sí, confirmo")
    claude.will(calls("confirm_proposal"), says("¡Listo! Quedó agendada."))

    await assistant.reply(company.id, conversation_id)

    [appointment] = await Appointment.scoped(company.id).to_list()
    assert appointment.starts_at == local(15, 9)
    assert appointment.created_by == "assistant"
    assert appointment.conversation_id == conversation_id
    conversation = await conversations.get_conversation(company.id, conversation_id)
    assert conversation.outcome == "appointment_created"
    assert conversation.proposal is None
    messages = await conversations.recent_messages(company.id, conversation_id)
    assert any(m.author == "system" and "Cita agendada" in m.content for m in messages)


async def test_proposing_a_taken_time_fails(claude):
    company, incoming = await chat()
    other = (await customer_writes(company, wa_id="573000000000", name="Otro")).contact
    await appointments.book(
        company.id,
        contact_id=other.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )
    claude.will(
        calls("propose_booking", service_id="cleaning", starts_at="2026-12-15T09:00"),
        says("Ese horario no está libre."),
    )

    await assistant.reply(company.id, incoming.conversation.id)

    [result] = claude.tool_results(1)
    assert result["is_error"] is True
    conversation = await conversations.get_conversation(company.id, incoming.conversation.id)
    assert conversation.proposal is None


async def test_old_proposals_cannot_be_confirmed(claude, monkeypatch):
    company, incoming = await chat()
    claude.will(
        calls("propose_booking", service_id="cleaning", starts_at="2026-12-15T09:00"),
        says("¿Confirmas?"),
    )
    await assistant.reply(company.id, incoming.conversation.id)
    freeze(monkeypatch, NOW + timedelta(minutes=31))
    await customer_writes(company, "sí")
    claude.will(calls("confirm_proposal"), says("Esa propuesta venció."))

    await assistant.reply(company.id, incoming.conversation.id)

    [result] = claude.tool_results(3)  # second reply, after confirm_proposal
    assert result["is_error"] is True
    assert "venció" in result["content"]
    assert await Appointment.scoped(company.id).count() == 0


async def test_cancels_after_confirmation(claude):
    company, incoming = await chat("Quiero cancelar mi cita")
    appointment = await appointments.book(
        company.id,
        contact_id=incoming.contact.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )
    claude.will(
        calls("propose_cancellation", appointment_id=str(appointment.id)),
        says("¿Confirmas que la cancelo?"),
    )
    await assistant.reply(company.id, incoming.conversation.id)
    await customer_writes(company, "Sí")
    claude.will(calls("confirm_proposal"), says("Cancelada."))

    await assistant.reply(company.id, incoming.conversation.id)

    assert (await Appointment.get(appointment.id)).status == "cancelled"
    conversation = await conversations.get_conversation(company.id, incoming.conversation.id)
    assert conversation.outcome == "appointment_cancelled"


async def test_reschedules_after_confirmation(claude):
    company, incoming = await chat("¿Puedo mover mi cita?")
    appointment = await appointments.book(
        company.id,
        contact_id=incoming.contact.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )
    claude.will(
        calls(
            "propose_reschedule", appointment_id=str(appointment.id), starts_at="2026-12-15T10:00"
        ),
        says("¿La paso a las 10:00?"),
    )
    await assistant.reply(company.id, incoming.conversation.id)
    await customer_writes(company, "Sí")
    claude.will(calls("confirm_proposal"), says("Movida."))

    await assistant.reply(company.id, incoming.conversation.id)

    moved = await Appointment.get(appointment.id)
    assert moved.starts_at == local(15, 10)
    assert moved.status == "rescheduled"


async def test_cannot_touch_another_customer_appointment(claude):
    company, incoming = await chat("Cancela la cita")
    other = (await customer_writes(company, wa_id="573000000000", name="Otro")).contact
    appointment = await appointments.book(
        company.id,
        contact_id=other.id,
        service_id="cleaning",
        starts_at=local(15, 9),
        created_by="staff",
    )
    await customer_writes(company, "Cancela la cita")  # back to the first customer's turn
    claude.will(
        calls("propose_cancellation", appointment_id=str(appointment.id)),
        says("No encuentro esa cita."),
    )

    await assistant.reply(company.id, incoming.conversation.id)

    [result] = claude.tool_results(1)
    assert result["is_error"] is True
    assert (await Appointment.get(appointment.id)).status == "confirmed"

from app.modules.auth import service
from app.modules.auth.models import User
from app.modules.tenants.models import Tenant

PASSWORD = "lluvia de verano en la montaña"
RECEPTION_PASSWORD = "otra frase larga para recepción"


async def make_tenant_with_owner(
    business: str = "Clínica Dental Ejemplo",
    email: str = "laura@example.com",
    phone_number_id: str | None = None,
) -> tuple[Tenant, User]:
    tenant, owner = await service.create_tenant_with_owner(
        business_name=business,
        timezone="America/Bogota",
        owner_email=email,
        owner_name="Laura Méndez",
        password=PASSWORD,
    )
    if phone_number_id:
        await tenant.set({Tenant.whatsapp_phone_number_id: phone_number_id})
    return tenant, owner


async def make_reception(tenant: Tenant, email: str = "camila@example.com") -> User:
    return await service.create_user(
        tenant.id,
        email=email,
        name="Camila Rojas",
        role="reception",
        password=RECEPTION_PASSWORD,
    )


async def customer_writes(
    tenant: Tenant,
    content: str = "Hola, ¿cuánto cuesta una limpieza?",
    *,
    wa_id: str = "573102342290",
    name: str | None = "Andrea Gómez",
    wa_message_id: str | None = None,
    channel: str = "whatsapp",
):
    from app.modules.conversations import service as conversations

    return await conversations.record_incoming(
        tenant.id,
        wa_id=wa_id,
        name=name,
        content=content,
        wa_message_id=wa_message_id,
        channel=channel,
    )


def as_current(user: User):
    """The session view of a user, as services receive it from the API."""
    from beanie import PydanticObjectId

    from app.modules.auth.schemas import CurrentUser

    return CurrentUser(
        session_id=PydanticObjectId(),
        user_id=user.id,
        tenant_id=user.tenant_id,
        role=user.role,
        name=user.name,
        email=user.email,
    )

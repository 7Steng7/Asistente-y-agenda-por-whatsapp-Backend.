from app.modules.auth import service
from app.modules.auth.models import User
from app.modules.tenants.models import Tenant

PASSWORD = "lluvia de verano en la montaña"


async def make_tenant_with_owner(
    business: str = "Clínica Dental Ejemplo", email: str = "laura@example.com"
) -> tuple[Tenant, User]:
    return await service.create_tenant_with_owner(
        business_name=business,
        timezone="America/Bogota",
        owner_email=email,
        owner_name="Laura Méndez",
        password=PASSWORD,
    )

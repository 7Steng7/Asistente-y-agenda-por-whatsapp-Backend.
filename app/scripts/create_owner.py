"""Creates a business and its owner: uv run python -m app.scripts.create_owner"""

import asyncio
from getpass import getpass

from app.core.config import get_settings
from app.core.db import init_db
from app.core.errors import AppError
from app.modules.auth import service


def ask() -> dict[str, str]:
    business = input("Nombre del negocio: ").strip()
    timezone = input("Zona horaria [America/Bogota]: ").strip() or "America/Bogota"
    name = input("Nombre del dueño: ").strip()
    email = input("Correo del dueño: ").strip()
    password = getpass("Contraseña (15 a 128 caracteres): ")
    return {
        "business_name": business,
        "timezone": timezone,
        "owner_name": name,
        "owner_email": email,
        "password": password,
    }


async def create(answers: dict[str, str]) -> None:
    client = await init_db(get_settings())
    try:
        company, owner = await service.create_company_with_owner(**answers)
        print(f"Listo: {company.name} ({company.id}), dueño {owner.email}.")
    except AppError as exc:
        print(f"No se creó: {exc.detail or exc}")
    finally:
        await client.close()


if __name__ == "__main__":
    asyncio.run(create(ask()))

"""Minimal client for the WhatsApp Cloud API. Never logs message contents."""

import httpx

from app.core.config import get_settings

_transport: httpx.AsyncBaseTransport | None = None  # tests replace it with a fake


class PermanentError(Exception):
    """Meta rejected the message (bad number, closed 24-hour window...). Retrying won't help."""


class TemporaryError(Exception):
    """Network problem, rate limit or Meta outage. The job is retried."""


async def send_text(phone_number_id: str, to: str, body: str) -> str:
    """Returns the WhatsApp message id."""
    settings = get_settings()
    if settings.whatsapp_access_token is None:
        raise PermanentError("WHATSAPP_ACCESS_TOKEN is not configured")
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }
    headers = {"Authorization": f"Bearer {settings.whatsapp_access_token.get_secret_value()}"}
    try:
        async with httpx.AsyncClient(transport=_transport, timeout=15) as http:
            response = await http.post(
                f"{settings.whatsapp_graph_url}/{phone_number_id}/messages",
                json=payload,
                headers=headers,
            )
    except httpx.TransportError as exc:
        raise TemporaryError(type(exc).__name__) from exc
    if response.status_code == 429 or response.status_code >= 500:
        raise TemporaryError(f"HTTP {response.status_code}")
    if response.status_code >= 400:
        raise PermanentError(f"HTTP {response.status_code}")
    return str(response.json()["messages"][0]["id"])

import hashlib
import hmac
import json

from tests.conftest import WHATSAPP_APP_SECRET


def signed(payload: dict, secret: str = WHATSAPP_APP_SECRET) -> tuple[bytes, dict]:
    body = json.dumps(payload).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return body, {"X-Hub-Signature-256": f"sha256={signature}", "Content-Type": "application/json"}


def _envelope(phone_number_id: str, value: dict) -> dict:
    value = {
        "messaging_product": "whatsapp",
        "metadata": {"phone_number_id": phone_number_id},
        **value,
    }
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "waba", "changes": [{"field": "messages", "value": value}]}],
    }


def text_message(
    phone_number_id: str,
    text: str,
    *,
    wamid: str = "wamid.in.1",
    wa_id: str = "573102342290",
    name: str = "Andrea Gómez",
) -> dict:
    return _envelope(
        phone_number_id,
        {
            "contacts": [{"profile": {"name": name}, "wa_id": wa_id}],
            "messages": [
                {
                    "from": wa_id,
                    "id": wamid,
                    "timestamp": "1765400000",
                    "type": "text",
                    "text": {"body": text},
                }
            ],
        },
    )


def other_message(
    phone_number_id: str, kind: str, *, wamid: str = "wamid.in.2", wa_id: str = "573102342290"
) -> dict:
    return _envelope(
        phone_number_id,
        {
            "contacts": [{"profile": {"name": "Andrea Gómez"}, "wa_id": wa_id}],
            "messages": [
                {
                    "from": wa_id,
                    "id": wamid,
                    "timestamp": "1765400000",
                    "type": kind,
                    kind: {"id": "media"},
                }
            ],
        },
    )


def button_reply(
    phone_number_id: str, title: str, *, wamid: str = "wamid.in.3", wa_id: str = "573102342290"
) -> dict:
    return _envelope(
        phone_number_id,
        {
            "contacts": [{"profile": {"name": "Andrea Gómez"}, "wa_id": wa_id}],
            "messages": [
                {
                    "from": wa_id,
                    "id": wamid,
                    "timestamp": "1765400000",
                    "type": "interactive",
                    "interactive": {
                        "type": "button_reply",
                        "button_reply": {"id": "b1", "title": title},
                    },
                }
            ],
        },
    )


def status_update(phone_number_id: str, wamid: str, status: str) -> dict:
    return _envelope(
        phone_number_id,
        {
            "statuses": [
                {
                    "id": wamid,
                    "status": status,
                    "timestamp": "1765400001",
                    "recipient_id": "573102342290",
                }
            ]
        },
    )

"""WhatsApp messages through Meta's Cloud API.

A business may only start a chat with a template Meta has approved, so each kind of message
stays off until its template's name is set. The templates' wording is in the README.
"""

import json
import os
import re
import urllib.error
import urllib.request
import uuid

API = "https://graph.facebook.com/v25.0"
TOKEN, PHONE_ID = os.getenv("WHATSAPP_TOKEN", ""), os.getenv("WHATSAPP_PHONE_ID", "")
LANGUAGE = os.getenv("WHATSAPP_LANGUAGE", "en")
TEMPLATES = {
    "details": os.getenv("WHATSAPP_DETAILS_TEMPLATE", ""),
    "plan": os.getenv("WHATSAPP_PLAN_TEMPLATE", ""),
}
# Meta's codes for a problem with this one phone number. Any other refusal is our setup, or a
# limit on our account, so sending to more people would fail too.
THIS_PERSON = {131026, 131030, 131049, 131050, 131047, 130472, 131045}


class NotSent(Exception):
    """Meta clearly refused the message."""

    def __init__(self, why: str, everyone: bool):
        super().__init__(why)
        self.everyone = everyone  # nobody else would get it either


def ready(kind: str) -> bool:
    return bool(TOKEN and PHONE_ID and TEMPLATES[kind])


def _post(path: str, data: bytes, content_type: str) -> dict:
    request = urllib.request.Request(
        f"{API}/{PHONE_ID}/{path}",
        data=data,
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": content_type},
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        if error.code >= 500:
            raise
        try:
            reply = json.loads(error.read())["error"]
        except (ValueError, KeyError):
            reply = {}
        why = str(reply.get("message") or f"error {error.code}")
        raise NotSent(f"WhatsApp refused it: {why}"[:200], reply.get("code") not in THIS_PERSON) from error


def upload_pdf(pdf: bytes, name: str) -> str:
    """Gives the PDF to Meta and returns its id there."""
    edge = uuid.uuid4().hex
    name = re.sub(r'[\r\n"]', "", name)
    parts = [
        f'--{edge}\r\nContent-Disposition: form-data; name="messaging_product"\r\n\r\nwhatsapp\r\n',
        f'--{edge}\r\nContent-Disposition: form-data; name="type"\r\n\r\napplication/pdf\r\n',
        f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
        "Content-Type: application/pdf\r\n\r\n",
    ]
    body = "".join(parts).encode() + pdf + f"\r\n--{edge}--\r\n".encode()
    return _post("media", body, f"multipart/form-data; boundary={edge}")["id"]


def send(kind: str, phone: str, words: list[str], pdf_id: str = "", pdf_name: str = "") -> str:
    """Sends one template message. Returns Meta's id for it."""
    # Meta refuses new lines, tabs and long gaps inside a template's blanks.
    blanks = [{"type": "text", "text": " ".join(word.split())} for word in words]
    components = [{"type": "body", "parameters": blanks}]
    if pdf_id:
        document = {"type": "document", "document": {"id": pdf_id, "filename": pdf_name}}
        components.insert(0, {"type": "header", "parameters": [document]})
    body = {
        "messaging_product": "whatsapp",
        "to": phone.lstrip("+"),
        "type": "template",
        "template": {"name": TEMPLATES[kind], "language": {"code": LANGUAGE}, "components": components},
    }
    return _post("messages", json.dumps(body).encode(), "application/json")["messages"][0]["id"]

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from collections.abc import Mapping
from typing import Any, TypedDict

from ._errors import WebhookVerificationError


class WebhookEvent(TypedDict):
    #: The same for every attempt to deliver the event: use it to ignore repeats.
    id: str
    #: Such as ``message.received``.
    type: str
    created_at: str
    organization_id: str
    data: dict[str, Any]


def verify_webhook(
    payload: bytes | str, headers: Mapping[str, str], secret: str, *, tolerance: float = 300
) -> WebhookEvent:
    """Checks a webhook's signature (Standard Webhooks) and timestamp and returns its event.

    Raises ``WebhookVerificationError`` otherwise. ``payload`` must be the raw body, before any JSON
    parsing. ``tolerance`` is how many seconds the timestamp may be from now, either way. The
    signature header may hold several signatures (while a rotated secret is still valid); one that
    matches is enough.
    """
    lowered = {name.lower(): value for name, value in headers.items()}
    missing = [n for n in ("webhook-id", "webhook-timestamp", "webhook-signature") if not lowered.get(n)]
    if missing:
        raise WebhookVerificationError(f"the {missing[0]} header is missing")
    timestamp = lowered["webhook-timestamp"]
    # Written so that a tolerance of NaN accepts nothing.
    if not re.fullmatch("[0-9]{1,15}", timestamp) or not (abs(time.time() - int(timestamp)) <= tolerance):
        raise WebhookVerificationError("the webhook's timestamp is not within the tolerance")

    body = payload.encode() if isinstance(payload, str) else payload
    signed = f"{lowered['webhook-id']}.{timestamp}.".encode() + body
    expected = hmac.new(_key(secret), signed, hashlib.sha256).digest()
    valid = False
    for signature in lowered["webhook-signature"].split(" "):
        version, _, encoded = signature.partition(",")
        candidate = _decode(encoded) if version == "v1" else None
        if candidate is not None and hmac.compare_digest(candidate, expected):
            valid = True
    if not valid:
        raise WebhookVerificationError("no signature of the webhook matches")

    try:
        event: WebhookEvent = json.loads(body)
    except ValueError:
        raise WebhookVerificationError("the webhook's body is not JSON") from None
    return event


def _key(secret: str) -> bytes:
    key = _decode(secret.removeprefix("whsec_"))
    # An empty key would accept signatures anyone can make.
    if not key:
        raise ValueError("secret is not a webhook signing secret (whsec_...)")
    return key


def _decode(text: str) -> bytes | None:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import pytest

from postyard import WebhookVerificationError, verify_webhook

SECRET = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
OTHER = "whsec_c2Vjb25kLXNlY3JldC1mb3ItdGVzdHM="
BODY = json.dumps({"id": "evt_1", "type": "message.received", "data": {"subject": "Żółw"}}).encode()


def now() -> int:
    return int(time.time())


def sign(secret: str, timestamp: object) -> str:
    key = base64.b64decode(secret.removeprefix("whsec_"))
    mac = hmac.new(key, f"evt_1.{timestamp}.".encode() + BODY, hashlib.sha256)
    return "v1," + base64.b64encode(mac.digest()).decode()


def headers(signature: str, timestamp: object = None) -> dict[str, str]:
    return {
        "Webhook-Id": "evt_1",
        "Webhook-Timestamp": str(now() if timestamp is None else timestamp),
        "Webhook-Signature": signature,
    }


def rejected(body: bytes | str, given: dict[str, str], secret: str = SECRET, tolerance: float = 300) -> None:
    with pytest.raises(WebhookVerificationError):
        verify_webhook(body, given, secret, tolerance=tolerance)


def test_the_standard_webhooks_vector() -> None:
    body = '{"test": 2432232314}'
    vector = {
        "webhook-id": "msg_p5jXN8AQM9LWM0D4loKWxJek",
        "webhook-timestamp": "1614265330",
        "webhook-signature": "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=",
    }
    assert verify_webhook(body, vector, SECRET, tolerance=float("inf")) == {"test": 2432232314}
    rejected(body.replace("4", "5"), vector, tolerance=float("inf"))


def test_a_valid_delivery() -> None:
    valid = headers(sign(SECRET, now()))
    assert verify_webhook(BODY, valid, SECRET)["data"]["subject"] == "Żółw"
    assert verify_webhook(BODY.decode(), valid, SECRET)["type"] == "message.received"


def test_wrong_secret_changed_id_malformed_signature_missing_header() -> None:
    valid = headers(sign(SECRET, now()))
    rejected(BODY, valid, OTHER)
    rejected(BODY, {**valid, "Webhook-Id": "evt_2"})
    for signature in (sign(SECRET, now()).replace("v1,", "v2,"), "v1,***", "v1,", "v1", "v1,é", ""):
        rejected(BODY, headers(signature))


def test_stale_and_future_timestamps() -> None:
    for timestamp in (now() - 301, now() + 305, "", "abc", "1e9", "9" * 5000):
        rejected(BODY, headers(sign(SECRET, timestamp), timestamp))
    rejected(BODY, headers(sign(SECRET, now())), tolerance=float("nan"))
    recent = now() - 290
    verify_webhook(BODY, headers(sign(SECRET, recent), recent), SECRET)


def test_during_a_rotation_either_secret_is_enough() -> None:
    t = now()
    both = headers(f"{sign(OTHER, t)} {sign(SECRET, t)}", t)
    verify_webhook(BODY, both, SECRET)
    verify_webhook(BODY, both, OTHER)


@pytest.mark.parametrize("secret", ["", "whsec_", "whsec_***"])
def test_an_unusable_secret_is_refused_not_used_as_a_key(secret: str) -> None:
    with pytest.raises(ValueError):
        verify_webhook(BODY, headers(sign("whsec_", now())), secret)

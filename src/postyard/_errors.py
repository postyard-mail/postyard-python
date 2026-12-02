from __future__ import annotations

import json
import re
from typing import Any

import httpx


class PostyardError(Exception):
    """Everything this SDK raises on purpose, except ``ValueError`` for a wrong argument."""


class PostyardApiError(PostyardError):
    """The API answered with an error.

    ``code`` is the API's stable code, such as ``not_found``, or ``unexpected_response`` when it was not
    the API's answer: a proxy's error page, a redirect, or a success without JSON.
    """

    def __init__(
        self,
        message: str,
        *,
        status: int,
        code: str,
        request_id: str | None = None,
        retry_after: int | None = None,
        details: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        #: Quote it when asking for help.
        self.request_id = request_id
        #: Seconds to wait before trying again, when the API says so.
        self.retry_after = retry_after
        #: Fields some errors add, such as ``limit_cents`` of ``limit_reached``.
        self.details = details or {}
        #: The key of a send. Pass it again to repeat that send without sending twice.
        self.idempotency_key = idempotency_key

    def __str__(self) -> str:
        return f"{self.message} [{self.code}, HTTP {self.status}]"


class PostyardConnectionError(PostyardError):
    """No usable answer: the network failed or the request timed out. A send may have happened."""

    def __init__(self, message: str, *, idempotency_key: str | None = None) -> None:
        super().__init__(message)
        #: The key of a send. Pass it again to repeat that send without sending twice.
        self.idempotency_key = idempotency_key


class WebhookVerificationError(PostyardError):
    """The webhook is not from Postyard, was changed, or is too old. Answer 400 and ignore it."""


def error_from_response(response: httpx.Response, idempotency_key: str | None) -> PostyardApiError:
    """The error of a response that is not 2xx and whose body has been read."""
    request_id = response.headers.get("x-request-id")
    retry_after = response.headers.get("retry-after", "")
    redirect = response.status_code < 400
    error = PostyardApiError(
        f"unexpected response: HTTP {response.status_code}"
        + (", and redirects are not followed" if redirect else ""),
        status=response.status_code,
        code="unexpected_response",
        request_id=request_id,
        retry_after=int(retry_after) if re.fullmatch("[0-9]{1,9}", retry_after) else None,
        idempotency_key=idempotency_key,
    )
    if redirect:
        return error
    try:
        envelope = dict(json.loads(response.content)["error"])
        code, message = envelope.pop("code"), envelope.pop("message")
    except (ValueError, TypeError, KeyError):
        return error
    if isinstance(code, str) and isinstance(message, str):
        error.code, error.message = code, message
        error.request_id = envelope.pop("request_id", None) or request_id
        error.details = envelope
    return error

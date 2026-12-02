"""What the two clients share: how requests are built and which answers are retried."""

from __future__ import annotations

import random
import re
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from ._errors import PostyardApiError, PostyardConnectionError, PostyardError, error_from_response
from ._version import __version__
from .types import UploadedAttachment

DEFAULT_BASE_URL = "https://api.postyard.dev"

#: A longer ``Retry-After`` is raised to the caller instead of waited for.
MAX_RETRY_WAIT_SECONDS = 60

Addresses = str | Sequence[str]


@dataclass(frozen=True)
class Settings:
    api_key: str
    base_url: str
    max_retries: int

    @classmethod
    def checked(cls, api_key: str, base_url: str, max_retries: int) -> Settings:
        api_key = (api_key or "").strip()
        if not api_key:
            raise ValueError("api_key is required")
        # Checked here because the HTTP library would put a key it cannot send in its error message.
        if not re.fullmatch(r"[\x21-\x7e]+", api_key):
            raise ValueError("api_key contains characters that cannot be sent")
        return cls(api_key, base_url.rstrip("/"), max_retries)

    def __repr__(self) -> str:
        return f"Settings(base_url={self.base_url!r})"


@dataclass(frozen=True)
class Request:
    method: str
    #: A path template, such as ``/v1/drafts/{id}``.
    path: str
    params: Mapping[str, str] | None = None
    query: Mapping[str, Any] | None = None
    json: Any = None
    files: Any = None
    idempotency_key: str | None = None

    def arguments(self, settings: Settings) -> dict[str, Any]:
        """The arguments of httpx's ``build_request``."""
        key = self.idempotency_key
        if key is not None and not re.fullmatch(r"[\x21-\x7e]{1,255}", key):
            raise ValueError("idempotency_key must be 1 to 255 printable ASCII characters, without spaces")
        headers = {
            "accept": "application/json",
            "authorization": f"Bearer {settings.api_key}",
            "user-agent": f"postyard-python/{__version__}",
        }
        if key is not None:
            headers["idempotency-key"] = key
        return {
            "method": self.method,
            "url": settings.base_url + build_path(self.path, self.params or {}),
            "params": without_none(self.query or {}) or None,
            "headers": headers,
            "json": self.json,
            "files": self.files,
        }

    def checked(self, response: httpx.Response) -> httpx.Response:
        if response.is_success:
            return response
        raise error_from_response(response, self.idempotency_key)

    def decoded(self, response: httpx.Response) -> Any:
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError:
            raise PostyardApiError(
                f"unexpected response: HTTP {response.status_code} without JSON",
                status=response.status_code,
                code="unexpected_response",
                request_id=response.headers.get("x-request-id"),
                idempotency_key=self.idempotency_key,
            ) from None

    def connection_error(self, cause: httpx.RequestError) -> PostyardConnectionError:
        what = "timed out" if isinstance(cause, httpx.TimeoutException) else "failed"
        return PostyardConnectionError(
            f"{self.method} {self.path} {what}", idempotency_key=self.idempotency_key
        )

    def interrupted(self, error: BaseException) -> None:
        """Puts the send's key on an exception that is not ours, such as a cancellation.

        It is raised on as it is: a task that is cancelled must see its own exception.
        """
        if self.idempotency_key is None or isinstance(error, PostyardError):
            return
        with suppress(AttributeError):
            error.idempotency_key = self.idempotency_key  # type: ignore[attr-defined]
        if hasattr(error, "add_note"):  # Python 3.11
            error.add_note(f"The send may have happened. idempotency_key={self.idempotency_key!r}")

    def retry_wait(self, error: PostyardApiError, retries: int) -> float | None:
        """Seconds to wait before repeating the request, or ``None`` when it must not be repeated."""
        # A 429 is refused before anything happens. A 503 may have taken effect, so it is repeated
        # only for reads and for sends, whose key makes the repeat return the first result.
        # `limit_reached` and `not_configured` do not go away by waiting.
        repeatable = self.method == "GET" or self.idempotency_key is not None
        retryable = (error.status == 429 and error.code != "limit_reached") or (
            error.status == 503 and error.code != "not_configured" and repeatable
        )
        if not retryable:
            return None
        wait = error.retry_after
        if wait is None:
            return 0.5 * 2**retries * (1 + random.random())
        return wait if wait <= MAX_RETRY_WAIT_SECONDS else None


def build_path(template: str, params: Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = params[match[1]]
        # URL parsing would resolve dot segments and turn the request into a different one.
        if value in ("", ".", ".."):
            raise ValueError(f"{match[1]} is not a valid path value")
        return quote(value, safe="")

    return re.sub(r"\{(\w+)\}", replace, template)


def without_none(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def address_list(value: Addresses | None) -> list[str] | None:
    if value is None:
        return None
    return [value] if isinstance(value, str) else list(value)


def draft_input(
    *,
    to: Addresses | None,
    cc: Addresses | None,
    bcc: Addresses | None,
    subject: str | None,
    text: str | None,
    html: str | None,
    from_address: str | None,
    attachments: Sequence[UploadedAttachment] | None,
) -> dict[str, Any]:
    return without_none(
        {
            "from": from_address,
            "to": address_list(to),
            "cc": address_list(cc),
            "bcc": address_list(bcc),
            "subject": subject,
            "text": text,
            "html": html,
            "attachments": None if attachments is None else list(attachments),
        }
    )


def reply_input(
    *,
    text: str | None,
    html: str | None,
    reply_all: bool | None,
    override_to: Addresses | None,
    attachments: Sequence[UploadedAttachment] | None,
) -> dict[str, Any]:
    return without_none(
        {
            "text": text,
            "html": html,
            "reply_all": reply_all,
            "override_to": address_list(override_to),
            "attachments": None if attachments is None else list(attachments),
        }
    )

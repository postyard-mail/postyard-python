from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from postyard import AsyncPostyard, Postyard, PostyardApiError, PostyardConnectionError

SEND = {"id": "send_1", "recipients": []}


def failure(status: int, code: str, headers: dict[str, str] | None = None, **extra: Any) -> httpx.Response:
    error = {"code": code, "message": f"{code} happened", "request_id": "req_1", **extra}
    return httpx.Response(status, json={"error": error}, headers=headers)


def mock(*replies: httpx.Response | BaseException) -> tuple[list[httpx.Request], httpx.MockTransport]:
    """A transport that answers with ``replies`` in turn, and the requests it got."""
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        reply = replies[len(requests) - 1]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    return requests, httpx.MockTransport(handle)


def client(*replies: httpx.Response | BaseException) -> tuple[list[httpx.Request], Postyard]:
    requests, transport = mock(*replies)
    return requests, Postyard("py_live_test", http_client=httpx.Client(transport=transport))


NOW = {"retry-after": "0"}


def test_a_send_keeps_one_generated_key_over_its_retries() -> None:
    replies = [failure(429, "rate_limited", NOW), failure(503, "unavailable", NOW)]
    requests, postyard = client(*replies, httpx.Response(200, json=SEND))
    assert postyard.messages.send("mb", to="a@example.com", text="hi") == SEND

    keys = [r.headers["idempotency-key"] for r in requests]
    uuid.UUID(keys[0])
    assert keys == [keys[0]] * 3
    assert [json.loads(r.content) for r in requests] == [{"to": ["a@example.com"], "text": "hi"}] * 3
    assert str(requests[0].url) == "https://api.postyard.dev/v1/mailboxes/mb/messages"


def test_the_async_client_retries_the_same_way() -> None:
    requests, transport = mock(failure(503, "unavailable", NOW), httpx.Response(200, json=SEND))

    async def run() -> Any:
        async with AsyncPostyard(
            "py_live_test", http_client=httpx.AsyncClient(transport=transport)
        ) as postyard:
            return await postyard.drafts.send("d1")

    assert asyncio.run(run()) == SEND
    assert len({r.headers["idempotency-key"] for r in requests}) == 1


def test_each_send_gets_its_own_key_and_the_callers_key_wins() -> None:
    requests, postyard = client(*(httpx.Response(200, json=SEND) for _ in range(3)))
    postyard.drafts.send("d1")
    postyard.drafts.send("d1")
    postyard.messages.reply("m1", text="hi", idempotency_key="order-42")
    keys = [r.headers["idempotency-key"] for r in requests]
    assert keys[0] != keys[1]
    assert keys[2] == "order-42"


def test_retry_after_is_waited_for_unless_it_is_longer_than_a_minute() -> None:
    _, postyard = client(
        failure(429, "rate_limited", {"retry-after": "1"}), httpx.Response(200, json={"data": []})
    )
    started = time.monotonic()
    postyard.domains.list()
    assert time.monotonic() - started >= 1

    _, postyard = client(failure(429, "rate_limited", {"retry-after": "3600"}))
    with pytest.raises(PostyardApiError) as caught:
        postyard.domains.list()
    assert caught.value.retry_after == 3600


@pytest.mark.parametrize(
    ("call", "reply"),
    [
        # A 503 may have taken effect: repeating this could leave two drafts.
        (lambda c: c.drafts.create("mb", text="hi"), failure(503, "unavailable", NOW)),
        (lambda c: c.domains.list(), failure(503, "not_configured")),
        (lambda c: c.domains.list(), failure(429, "limit_reached")),
        (lambda c: c.drafts.send("d1"), failure(409, "idempotency_in_flight")),
        (lambda c: c.domains.list(), failure(404, "not_found")),
        (lambda c: c.domains.list(), failure(500, "internal")),
        (lambda c: c.domains.list(), failure(502, "upstream_error")),
    ],
)
def test_what_must_not_be_repeated_is_sent_once(
    call: Callable[[Postyard], Any], reply: httpx.Response
) -> None:
    requests, postyard = client(reply)
    with pytest.raises(PostyardApiError):
        call(postyard)
    assert len(requests) == 1


def test_a_429_may_be_repeated_for_any_request_but_not_forever() -> None:
    requests, postyard = client(failure(429, "rate_limited", NOW), httpx.Response(201, json={"id": "d1"}))
    postyard.drafts.create("mb", text="hi")
    assert len(requests) == 2

    requests, postyard = client(*(failure(503, "unavailable", NOW) for _ in range(9)))
    with pytest.raises(PostyardApiError):
        postyard.domains.list()
    assert len(requests) == 3


def test_errors_carry_the_envelope_its_extra_fields_and_the_sends_key() -> None:
    _, postyard = client(failure(429, "limit_reached", limit_cents=5000))
    with pytest.raises(PostyardApiError) as caught:
        postyard.drafts.send("d1", idempotency_key="k1")
    e = caught.value
    assert (e.status, e.code, e.message, e.request_id) == (
        429,
        "limit_reached",
        "limit_reached happened",
        "req_1",
    )
    assert (e.retry_after, e.details, e.idempotency_key) == (None, {"limit_cents": 5000}, "k1")


@pytest.mark.parametrize("body", [b"<h1>Bad gateway</h1>", b'{"error":"x"}', b'{"error":{"code":1}}', b"[]"])
def test_an_answer_without_the_envelope_is_an_error_too(body: bytes) -> None:
    _, postyard = client(httpx.Response(502, content=body, headers={"x-request-id": "req_2"}))
    with pytest.raises(PostyardApiError) as caught:
        postyard.me.get()
    assert (caught.value.status, caught.value.code, caught.value.request_id) == (
        502,
        "unexpected_response",
        "req_2",
    )


def test_a_network_failure_keeps_the_sends_key() -> None:
    requests, postyard = client(httpx.ReadTimeout("slow"))
    with pytest.raises(PostyardConnectionError, match="timed out") as caught:
        postyard.drafts.send("d1")
    assert caught.value.idempotency_key == requests[0].headers["idempotency-key"]


def test_a_cancelled_send_keeps_its_key_where_possible() -> None:
    async def run() -> BaseException:
        async def hang(request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(60)
            raise AssertionError

        http = httpx.AsyncClient(transport=httpx.MockTransport(hang))
        async with AsyncPostyard("py_live_test", http_client=http) as postyard:
            task = asyncio.create_task(postyard.drafts.send("d1", idempotency_key="k1"))
            await asyncio.sleep(0.02)
            task.cancel()
            with pytest.raises(asyncio.CancelledError) as caught:
                await task
            return caught.value

    error = asyncio.run(run())
    if sys.version_info >= (3, 11):  # Before, asyncio raises a new exception in the task that waits.
        assert getattr(error, "idempotency_key", None) == "k1"
        assert "k1" in error.__notes__[0]


def test_an_interrupted_send_keeps_its_key() -> None:
    _, postyard = client(KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt) as caught:
        postyard.drafts.send("d1", idempotency_key="k1")
    assert getattr(caught.value, "idempotency_key", None) == "k1"


def test_a_redirect_is_an_error_even_with_a_client_that_follows_them() -> None:
    requests, transport = mock(httpx.Response(307, headers={"location": "https://elsewhere.example/"}))
    http = httpx.Client(transport=transport, follow_redirects=True)
    with pytest.raises(PostyardApiError) as caught:
        Postyard("py_live_test", http_client=http).drafts.send("d1", idempotency_key="k1")
    e = caught.value
    assert (e.status, e.code, e.idempotency_key) == (307, "unexpected_response", "k1")
    assert len(requests) == 1


def test_a_2xx_without_json_is_an_error_with_the_sends_key() -> None:
    _, postyard = client(httpx.Response(200, text="<h1>Welcome</h1>"))
    with pytest.raises(PostyardApiError) as caught:
        postyard.drafts.send("d1", idempotency_key="k1")
    assert (caught.value.code, caught.value.idempotency_key) == ("unexpected_response", "k1")


@pytest.mark.parametrize("key", ["", "a b", "a\n", "é", "k" * 256])
def test_a_key_that_cannot_be_a_header_is_refused_before_anything_is_sent(key: str) -> None:
    requests, postyard = client()
    with pytest.raises(ValueError):
        postyard.drafts.send("d1", idempotency_key=key)
    assert not requests


def test_a_stream_is_retried_until_it_starts_and_its_errors_are_ours() -> None:
    def chunks() -> Iterator[bytes]:
        yield b"one"
        raise httpx.ReadError("gone")

    _, postyard = client(failure(503, "unavailable", NOW), httpx.Response(200, content=chunks()))
    stream = postyard.stream("/v1/exports/{id}/download", params={"id": "e1"})
    assert next(stream) == b"one"
    with pytest.raises(PostyardConnectionError, match=r"^GET /v1/exports/\{id\}/download failed"):
        next(stream)


def test_iterate_follows_the_cursors_and_keeps_the_filters() -> None:
    requests, postyard = client(
        httpx.Response(200, json={"items": [{"id": "1"}, {"id": "2"}], "next_cursor": "c/2"}),
        httpx.Response(200, json={"items": [{"id": "3"}], "next_cursor": None}),
    )
    found = postyard.conversations.iterate(folder="sent", unread_only=True)
    assert [c["id"] for c in found] == ["1", "2", "3"]
    filters = {"folder": "sent", "unread_only": "true"}
    assert [dict(r.url.params) for r in requests] == [filters, {**filters, "cursor": "c/2"}]


def test_path_values_are_escaped_and_cannot_change_the_path() -> None:
    requests, postyard = client(httpx.Response(204))
    postyard.sends.remove_suppression("a/b?@example.com")
    assert requests[0].url.raw_path == b"/v1/suppressions/a%2Fb%3F%40example.com"
    for value in ("", ".", ".."):
        with pytest.raises(ValueError):
            postyard.domains.delete(value)


def test_the_api_key_is_not_printed() -> None:
    _, postyard = client()
    assert "py_live" not in repr(postyard) + repr(vars(postyard))
    with pytest.raises(ValueError) as caught:
        Postyard("py_live_a\nb")
    assert "py_live" not in str(caught.value)

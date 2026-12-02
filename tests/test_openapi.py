"""Every method calls a route of the API, with that route's parameters and body fields."""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any, get_type_hints

import httpx

from postyard import Postyard, types

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "openapi.json"
RESOURCES = (
    "me",
    "usage",
    "domains",
    "mailboxes",
    "conversations",
    "messages",
    "drafts",
    "sends",
    "webhooks",
)
VALUES: dict[str, Any] = {
    "attachments": [{"id": "b", "name": "a.txt", "content_type": "text/plain"}],
    "content": b"x",
    "drafts": ["d1"],
    "event_types": ["*"],
    "limit": 5,
    "restriction": {"type": "all"},
    "send_at": "2026-12-01T10:00:00Z",
} | dict.fromkeys(
    (
        "agent_drafts",
        "display",
        "handled",
        "has_attachments",
        "include_handled",
        "read",
        "remote",
        "reply_all",
        "suspended",
        "unread_only",
    ),
    True,
)


def test_methods_match_the_api_document() -> None:
    assert SNAPSHOT.exists(), "openapi.json is missing from the root of this repository"
    doc = json.loads(SNAPSHOT.read_text())
    schemas = doc["components"]["schemas"]
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    postyard = Postyard("py_live_test", http_client=httpx.Client(transport=httpx.MockTransport(handle)))
    count = 0
    for resource in RESOURCES:
        target = getattr(postyard, resource)
        for name, method in inspect.getmembers(target, inspect.ismethod):
            if name.startswith("_"):
                continue
            count += 1
            names = inspect.signature(method).parameters
            result = method(**{n: VALUES.get(n, "x") for n in names})
            if inspect.isgenerator(result):
                list(result)
            check(doc, schemas, seen.pop(), f"{resource}.{name}")
            assert not seen
    assert count == 51


def check(doc: Any, schemas: Any, request: httpx.Request, name: str) -> None:
    operation = find(doc, request)
    assert operation is not None, f"{name}: no route {request.method} {request.url.path}"
    query = {p["name"] for p in operation.get("parameters", []) if p["in"] == "query"}
    assert set(request.url.params) == query, name

    content = operation.get("requestBody", {}).get("content", {})
    if "application/json" in content:
        schema = schemas[content["application/json"]["schema"]["$ref"].rsplit("/", 1)[1]]
        assert set(json.loads(request.content)) == set(schema["properties"]), name
    elif "multipart/form-data" in content:
        assert request.headers["content-type"].startswith("multipart/form-data"), name
        assert b'name="file"; filename="x"' in request.content, name
    else:
        assert not request.content, name

    sends = any(p["name"] == "Idempotency-Key" for p in operation.get("parameters", []))
    assert ("idempotency-key" in request.headers) == sends, name


def find(doc: Any, request: httpx.Request) -> Any:
    for path, item in doc["paths"].items():
        if re.fullmatch(re.sub(r"\{\w+\}", "x", path), request.url.path):
            return item.get(request.method.lower())
    return None


def test_the_types_resolve_at_run_time() -> None:
    for name in types.__all__:
        declared = getattr(types, name)
        if isinstance(declared, type):
            get_type_hints(declared)
    assert "from" in get_type_hints(types.MessageView)

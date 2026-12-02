# `_sync.py` is generated from this file: run `uv run scripts/generate.py` after a change.
from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import datetime
from types import TracebackType
from typing import Any

import httpx

from ._base import (
    DEFAULT_BASE_URL,
    Addresses,
    Request,
    Settings,
    draft_input,
    reply_input,
    without_none,
)
from ._errors import PostyardApiError
from .types import (
    AgentUsageList,
    AppPasswordList,
    ConnectionSettings,
    ConversationDeleted,
    ConversationDetail,
    ConversationPage,
    ConversationSummary,
    CreatedAppPassword,
    CreatedEndpoint,
    DeliveryList,
    DeliveryView,
    DisplayHtml,
    DomainDetail,
    DomainList,
    EndpointList,
    Folder,
    MailboxList,
    MailboxView,
    MeResponse,
    MessageDetail,
    MessageView,
    RotatedSecret,
    ScheduledSendView,
    SendDetail,
    SendPage,
    SendView,
    SuppressionList,
    UploadedAttachment,
    UsageReport,
)


class AsyncPostyard:
    """A Postyard API client. Close it, or use it as a context manager.

    ``timeout`` is httpx's: for connecting, and for each read and write. With an ``http_client`` of
    your own, its timeout applies and closing it stays with you. Redirects are never followed.

    A send that is cancelled or interrupted may have happened. Its exception gets an
    ``idempotency_key`` where that is possible; pass your own key to be sure to have it.
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        max_retries: int = 2,
        timeout: float = 60.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = Settings.checked(api_key, base_url, max_retries)
        self._owns_http = http_client is None
        self._http = httpx.AsyncClient(timeout=timeout) if http_client is None else http_client
        self.me = AsyncMe(self)
        self.usage = AsyncUsage(self)
        self.domains = AsyncDomains(self)
        self.mailboxes = AsyncMailboxes(self)
        self.conversations = AsyncConversations(self)
        self.messages = AsyncMessages(self)
        self.drafts = AsyncDrafts(self)
        self.sends = AsyncSends(self)
        self.webhooks = AsyncWebhooks(self)

    async def aclose(self) -> None:
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> AsyncPostyard:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        query: Mapping[str, Any] | None = None,
        json: Any = None,
        files: Any = None,
        idempotency_key: str | None = None,
    ) -> Any:
        """Calls any JSON route of the API. ``params`` fill the path's ``{...}``."""
        request = Request(method.upper(), path, params, query, json, files, idempotency_key)
        return request.decoded(await self._send(request))

    async def download(self, path: str, *, params: Mapping[str, str] | None = None) -> bytes:
        """Downloads a file route of the API into memory."""
        response = await self._send(Request("GET", path, params))
        return response.content

    async def stream(self, path: str, *, params: Mapping[str, str] | None = None) -> AsyncIterator[bytes]:
        """Downloads a file route of the API in chunks, for files as large as exports."""
        request = Request("GET", path, params)
        response = await self._send(request, stream=True)
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.RequestError as cause:
            raise request.connection_error(cause) from cause
        finally:
            await response.aclose()

    async def _send(self, request: Request, *, stream: bool = False) -> httpx.Response:
        arguments = request.arguments(self._settings)
        try:
            return await self._attempts(request, arguments, stream)
        except BaseException as error:
            request.interrupted(error)
            raise

    async def _attempts(self, request: Request, arguments: dict[str, Any], stream: bool) -> httpx.Response:
        retries = 0
        while True:
            try:
                # A redirect is never followed, also when the caller's client follows them: it would
                # send the request, and with it the mail, somewhere else.
                response = await self._http.send(
                    self._http.build_request(**arguments), stream=stream, follow_redirects=False
                )
                if not response.is_success:
                    await response.aread()
                return request.checked(response)
            except httpx.RequestError as cause:
                raise request.connection_error(cause) from cause
            except PostyardApiError as error:
                wait = request.retry_wait(error, retries)
                if wait is None or retries >= self._settings.max_retries:
                    raise
            retries += 1
            await asyncio.sleep(wait)


class _AsyncResource:
    def __init__(self, client: AsyncPostyard) -> None:
        self._client = client


class AsyncMe(_AsyncResource):
    async def get(self) -> MeResponse:
        """The caller: its organization, scopes, restriction and plan."""
        return await self._client.request("GET", "/v1/me")


class AsyncUsage(_AsyncResource):
    async def get(self) -> UsageReport:
        """Domains, mailboxes, storage and external recipients against their limits."""
        return await self._client.request("GET", "/v1/usage")

    async def agents(self) -> AgentUsageList:
        """API keys and connections with what each sent in the last 24 hours."""
        return await self._client.request("GET", "/v1/usage/agents")


class AsyncDomains(_AsyncResource):
    async def list(self) -> DomainList:
        return await self._client.request("GET", "/v1/domains")

    async def create(self, name: str) -> DomainDetail:
        """Adds a domain. The result has the DNS records to publish."""
        return await self._client.request("POST", "/v1/domains", json={"name": name})

    async def get(self, id: str) -> DomainDetail:
        return await self._client.request("GET", "/v1/domains/{id}", params={"id": id})

    async def delete(self, id: str) -> None:
        await self._client.request("DELETE", "/v1/domains/{id}", params={"id": id})

    async def check(self, id: str) -> DomainDetail:
        """Checks the domain's DNS now."""
        return await self._client.request("POST", "/v1/domains/{id}/check", params={"id": id})


class AsyncMailboxes(_AsyncResource):
    async def list(self) -> MailboxList:
        return await self._client.request("GET", "/v1/mailboxes")

    async def create(self, address: str, *, display_name: str | None = None) -> MailboxView:
        body = without_none({"address": address, "display_name": display_name})
        return await self._client.request("POST", "/v1/mailboxes", json=body)

    async def get(self, id: str) -> MailboxView:
        return await self._client.request("GET", "/v1/mailboxes/{id}", params={"id": id})

    async def update(
        self,
        id: str,
        *,
        display_name: str | None = None,
        signature: str | None = None,
        suspended: bool | None = None,
    ) -> MailboxView:
        """Changes what is given. An empty ``signature`` removes it."""
        body = without_none({"display_name": display_name, "signature": signature, "suspended": suspended})
        return await self._client.request("PATCH", "/v1/mailboxes/{id}", params={"id": id}, json=body)

    async def delete(self, id: str) -> None:
        await self._client.request("DELETE", "/v1/mailboxes/{id}", params={"id": id})

    async def add_alias(self, id: str, address: str) -> MailboxView:
        return await self._client.request(
            "POST", "/v1/mailboxes/{id}/aliases", params={"id": id}, json={"address": address}
        )

    async def remove_alias(self, id: str, address: str) -> MailboxView:
        return await self._client.request(
            "DELETE", "/v1/mailboxes/{id}/aliases/{address}", params={"id": id, "address": address}
        )

    async def connection_settings(self, id: str) -> ConnectionSettings:
        """IMAP and SMTP hosts, ports and username."""
        return await self._client.request("GET", "/v1/mailboxes/{id}/connection-settings", params={"id": id})

    async def list_app_passwords(self, id: str) -> AppPasswordList:
        return await self._client.request("GET", "/v1/mailboxes/{id}/app-passwords", params={"id": id})

    async def create_app_password(self, id: str, name: str) -> CreatedAppPassword:
        """A password for an IMAP or SMTP app. The secret is returned only here."""
        return await self._client.request(
            "POST", "/v1/mailboxes/{id}/app-passwords", params={"id": id}, json={"name": name}
        )

    async def revoke_app_password(self, id: str, app_password_id: str) -> None:
        await self._client.request(
            "DELETE",
            "/v1/mailboxes/{id}/app-passwords/{app_password_id}",
            params={"id": id, "app_password_id": app_password_id},
        )


class AsyncConversations(_AsyncResource):
    async def list(
        self,
        *,
        mailbox_id: str | None = None,
        folder: Folder | None = None,
        unread_only: bool | None = None,
        include_handled: bool | None = None,
        since: datetime | str | None = None,
        q: str | None = None,
        agent_drafts: bool | None = None,
        has_attachments: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> ConversationPage:
        """One page, newest first. Reading never marks anything read."""
        query = {
            "mailbox_id": mailbox_id,
            "folder": folder,
            "unread_only": unread_only,
            "include_handled": include_handled,
            "since": _timestamp(since),
            "q": q,
            "agent_drafts": agent_drafts,
            "has_attachments": has_attachments,
            "cursor": cursor,
            "limit": limit,
        }
        return await self._client.request("GET", "/v1/conversations", query=query)

    async def iterate(
        self,
        *,
        mailbox_id: str | None = None,
        folder: Folder | None = None,
        unread_only: bool | None = None,
        include_handled: bool | None = None,
        since: datetime | str | None = None,
        q: str | None = None,
        agent_drafts: bool | None = None,
        has_attachments: bool | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[ConversationSummary]:
        """Every conversation, page after page."""
        while True:
            page = await self.list(
                mailbox_id=mailbox_id,
                folder=folder,
                unread_only=unread_only,
                include_handled=include_handled,
                since=since,
                q=q,
                agent_drafts=agent_drafts,
                has_attachments=has_attachments,
                cursor=cursor,
                limit=limit,
            )
            for item in page["items"]:
                yield item
            cursor = page.get("next_cursor")
            if cursor is None:
                return

    async def get(self, id: str) -> ConversationDetail:
        """The conversation and its messages, oldest first, without their bodies."""
        return await self._client.request("GET", "/v1/conversations/{id}", params={"id": id})

    async def delete(self, id: str, *, drafts: Sequence[str] = ()) -> ConversationDeleted:
        """Moves the conversation to Trash and deletes its drafts for good.

        Name those drafts in ``drafts``; a draft that is not named refuses the call with
        ``conversation_changed``.
        """
        query = {"drafts": ",".join(drafts) or None}
        return await self._client.request("DELETE", "/v1/conversations/{id}", params={"id": id}, query=query)

    async def restore(self, id: str) -> ConversationSummary:
        """Puts the messages that ``delete`` moved back where they were."""
        return await self._client.request("POST", "/v1/conversations/{id}/restore", params={"id": id})


class AsyncMessages(_AsyncResource):
    async def get(self, id: str, *, display: bool = False, remote: bool = False) -> MessageDetail:
        """A message with its body.

        ``html`` is the sender's raw HTML: never render it. With ``display`` it is prepared for a
        sandboxed iframe, and ``remote`` then allows remote images.
        """
        query = {"display": 1 if display else None, "remote": 1 if remote else None}
        return await self._client.request("GET", "/v1/messages/{id}", params={"id": id}, query=query)

    async def display_html(self, id: str, *, remote: bool = False) -> DisplayHtml:
        """Only the HTML prepared for a sandboxed iframe."""
        query = {"remote": 1 if remote else None}
        return await self._client.request(
            "GET", "/v1/messages/{id}/display-html", params={"id": id}, query=query
        )

    async def get_attachment(self, id: str, attachment_id: str) -> bytes:
        return await self._client.download(
            "/v1/messages/{id}/attachments/{attachment_id}",
            params={"id": id, "attachment_id": attachment_id},
        )

    async def set_read(self, id: str, read: bool) -> None:
        await self._client.request("POST", "/v1/messages/{id}/read", params={"id": id}, json={"read": read})

    async def set_handled(self, id: str, handled: bool) -> None:
        """Marks the message as processed by an agent. Does not change whether it is read."""
        await self._client.request(
            "POST", "/v1/messages/{id}/handled", params={"id": id}, json={"handled": handled}
        )

    async def send(
        self,
        mailbox_id: str,
        *,
        to: Addresses,
        cc: Addresses | None = None,
        bcc: Addresses | None = None,
        subject: str | None = None,
        text: str | None = None,
        html: str | None = None,
        from_address: str | None = None,
        attachments: Sequence[UploadedAttachment] | None = None,
        idempotency_key: str | None = None,
    ) -> SendView:
        """Sends a new message from the mailbox."""
        body = draft_input(
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            text=text,
            html=html,
            from_address=from_address,
            attachments=attachments,
        )
        return await self._client.request(
            "POST",
            "/v1/mailboxes/{id}/messages",
            params={"id": mailbox_id},
            json=body,
            idempotency_key=_key(idempotency_key),
        )

    async def reply(
        self,
        id: str,
        *,
        text: str | None = None,
        html: str | None = None,
        reply_all: bool | None = None,
        override_to: Addresses | None = None,
        attachments: Sequence[UploadedAttachment] | None = None,
        idempotency_key: str | None = None,
    ) -> SendView:
        """Replies to the message and sends the reply."""
        body = reply_input(
            text=text, html=html, reply_all=reply_all, override_to=override_to, attachments=attachments
        )
        return await self._client.request(
            "POST",
            "/v1/messages/{id}/reply",
            params={"id": id},
            json=body,
            idempotency_key=_key(idempotency_key),
        )


class AsyncDrafts(_AsyncResource):
    async def create(
        self,
        mailbox_id: str,
        *,
        to: Addresses | None = None,
        cc: Addresses | None = None,
        bcc: Addresses | None = None,
        subject: str | None = None,
        text: str | None = None,
        html: str | None = None,
        from_address: str | None = None,
        attachments: Sequence[UploadedAttachment] | None = None,
    ) -> MessageView:
        """Nothing is sent: the draft appears in the mailbox's Drafts folder."""
        body = draft_input(
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            text=text,
            html=html,
            from_address=from_address,
            attachments=attachments,
        )
        return await self._client.request(
            "POST", "/v1/mailboxes/{id}/drafts", params={"id": mailbox_id}, json=body
        )

    async def create_reply(
        self,
        message_id: str,
        *,
        text: str | None = None,
        html: str | None = None,
        reply_all: bool | None = None,
        override_to: Addresses | None = None,
        attachments: Sequence[UploadedAttachment] | None = None,
    ) -> MessageView:
        """A reply draft in the message's thread. Its recipients come from the message."""
        body = reply_input(
            text=text, html=html, reply_all=reply_all, override_to=override_to, attachments=attachments
        )
        return await self._client.request(
            "POST", "/v1/messages/{id}/reply-drafts", params={"id": message_id}, json=body
        )

    async def update(
        self,
        id: str,
        *,
        to: Addresses | None = None,
        cc: Addresses | None = None,
        bcc: Addresses | None = None,
        subject: str | None = None,
        text: str | None = None,
        html: str | None = None,
        from_address: str | None = None,
        attachments: Sequence[UploadedAttachment] | None = None,
    ) -> MessageView:
        """Replaces the draft's whole content. Its id stays the same."""
        body = draft_input(
            to=to,
            cc=cc,
            bcc=bcc,
            subject=subject,
            text=text,
            html=html,
            from_address=from_address,
            attachments=attachments,
        )
        return await self._client.request("PATCH", "/v1/drafts/{id}", params={"id": id}, json=body)

    async def delete(self, id: str) -> None:
        await self._client.request("DELETE", "/v1/drafts/{id}", params={"id": id})

    async def send(self, id: str, *, idempotency_key: str | None = None) -> SendView:
        return await self._client.request(
            "POST", "/v1/drafts/{id}/send", params={"id": id}, idempotency_key=_key(idempotency_key)
        )

    async def schedule(self, id: str, send_at: datetime | str) -> ScheduledSendView:
        """Sends the draft later, 1 minute to 90 days from now."""
        return await self._client.request(
            "POST", "/v1/drafts/{id}/schedule", params={"id": id}, json={"send_at": _timestamp(send_at)}
        )

    async def cancel_schedule(self, id: str) -> None:
        await self._client.request("DELETE", "/v1/drafts/{id}/schedule", params={"id": id})

    async def upload_attachment(
        self, mailbox_id: str, content: bytes, name: str, *, content_type: str = "application/octet-stream"
    ) -> UploadedAttachment:
        """Uploads a file, at most 17 MB. Put the result in ``attachments`` of a draft or a send."""
        return await self._client.request(
            "POST",
            "/v1/mailboxes/{id}/attachments",
            params={"id": mailbox_id},
            files={"file": (name, content, content_type)},
        )


class AsyncSends(_AsyncResource):
    async def list(
        self, *, mailbox_id: str | None = None, cursor: str | None = None, limit: int | None = None
    ) -> SendPage:
        """One page of sent messages with their recipients' status, newest first. Kept 180 days."""
        query = {"mailbox_id": mailbox_id, "cursor": cursor, "limit": limit}
        return await self._client.request("GET", "/v1/sends", query=query)

    async def iterate(
        self, *, mailbox_id: str | None = None, cursor: str | None = None, limit: int | None = None
    ) -> AsyncIterator[SendView]:
        """Every send, page after page."""
        while True:
            page = await self.list(mailbox_id=mailbox_id, cursor=cursor, limit=limit)
            for item in page["items"]:
                yield item
            cursor = page.get("next_cursor")
            if cursor is None:
                return

    async def get(self, id: str) -> SendDetail:
        """One send with each recipient's delivery history."""
        return await self._client.request("GET", "/v1/sends/{id}", params={"id": id})

    async def list_suppressions(self) -> SuppressionList:
        """Addresses that bounced or complained, to which Postyard refuses to send."""
        return await self._client.request("GET", "/v1/suppressions")

    async def remove_suppression(self, address: str) -> None:
        await self._client.request("DELETE", "/v1/suppressions/{address}", params={"address": address})


class AsyncWebhooks(_AsyncResource):
    async def list(self) -> EndpointList:
        return await self._client.request("GET", "/v1/webhooks")

    async def create(
        self,
        url: str,
        *,
        event_types: Sequence[str] | None = None,
        description: str | None = None,
        restriction: Mapping[str, Any] | None = None,
    ) -> CreatedEndpoint:
        """The signing secret is returned only here. The default ``event_types`` is all of them."""
        body = without_none(
            {
                "url": url,
                "event_types": None if event_types is None else [*event_types],
                "description": description,
                "restriction": restriction,
            }
        )
        return await self._client.request("POST", "/v1/webhooks", json=body)

    async def delete(self, id: str) -> None:
        await self._client.request("DELETE", "/v1/webhooks/{id}", params={"id": id})

    async def rotate_secret(self, id: str) -> RotatedSecret:
        """A new signing secret. The old one keeps signing too for 24 hours."""
        return await self._client.request("POST", "/v1/webhooks/{id}/rotate-secret", params={"id": id})

    async def send_test(self, id: str) -> DeliveryView:
        """Sends a ``webhook.test`` event to this endpoint only."""
        return await self._client.request("POST", "/v1/webhooks/{id}/test", params={"id": id})

    async def list_deliveries(self, id: str, *, limit: int | None = None) -> DeliveryList:
        """The endpoint's recent deliveries: ``limit`` is 1 to 200, default 50."""
        return await self._client.request(
            "GET", "/v1/webhooks/{id}/deliveries", params={"id": id}, query={"limit": limit}
        )

    async def replay_delivery(self, delivery_id: str) -> DeliveryView:
        """Delivers the same event again."""
        return await self._client.request(
            "POST", "/v1/webhook-deliveries/{id}/replay", params={"id": delivery_id}
        )


def _key(idempotency_key: str | None) -> str:
    """A send always has a key, so that retrying it can never send twice."""
    return str(uuid.uuid4()) if idempotency_key is None else idempotency_key


def _timestamp(value: datetime | str | None) -> str | None:
    if not isinstance(value, datetime):
        return value
    if value.tzinfo is None:
        raise ValueError("the datetime needs a time zone")
    return value.isoformat()

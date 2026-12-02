"""Python SDK for Postyard: email on your own domains for people and AI agents."""

from ._async import AsyncPostyard
from ._errors import PostyardApiError, PostyardConnectionError, PostyardError, WebhookVerificationError
from ._sync import Postyard
from ._version import __version__
from .webhooks import WebhookEvent, verify_webhook

__all__ = [
    "AsyncPostyard",
    "Postyard",
    "PostyardApiError",
    "PostyardConnectionError",
    "PostyardError",
    "WebhookEvent",
    "WebhookVerificationError",
    "__version__",
    "verify_webhook",
]

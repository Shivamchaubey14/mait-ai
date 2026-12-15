"""
Push notifications for AI service requests — in Hindi, best-effort, non-blocking.

When the CRM desk raises a request, the Mait who covers the member's MPP gets a push on their
handset so they see it without opening the app. Delivery runs through Expo's push service
(``https://exp.host/--/api/v2/push/send``): our server posts the message to Expo, and Expo
hands it to FCM using the credentials the app was built with. Nothing here needs an FCM key.

**Robustness is the whole point of this module.** Raising a request must never fail or wait on
a notification, so every send is wrapped and fired on a daemon thread — the HTTP response to
the desk returns immediately, and a slow, unreachable or misconfigured Expo costs nothing. If
push is turned off, no device is registered, or the request is unassigned, the function simply
does nothing.

The message is built in Hindi because that is the language the field app defaults to and the
one its users read fastest. The English member name and MPP ride along as-is.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.request
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:  # pragma: no cover
    from .models import AIServiceRequest

logger = logging.getLogger(__name__)

# Expo's public push endpoint. Overridable from settings but never required there.
_DEFAULT_EXPO_URL = "https://exp.host/--/api/v2/push/send"

# How long one post to Expo may take before it is abandoned. Short: a Mait's handset gets the
# notification whenever Expo delivers it, so there is nothing to gain by waiting on our side.
_SEND_TIMEOUT_S = 8

# The reason, in Hindi, for the body line. Falls back to the English display label for a reason
# not listed here, so a new reason is never a crash — only an untranslated word.
_REASON_HI = {
    "heat": "पशु हीट में है — एआई सेवा",
    "repeat": "रिपीट ब्रीडिंग",
    "follow_up": "फॉलो-अप विज़िट",
    "other": "एआई सेवा",
}

_PRIORITY_HI = {
    "urgent": "तत्काल",
    "high": "उच्च",
    "normal": "सामान्य",
    "low": "कम",
}


def _enabled() -> bool:
    # Default on; a deployment can set PUSH_ENABLED = False to silence it without code changes.
    return bool(getattr(settings, "PUSH_ENABLED", True))


def _expo_url() -> str:
    return getattr(settings, "EXPO_PUSH_URL", _DEFAULT_EXPO_URL)


def _tokens_for_request(request: "AIServiceRequest") -> list[str]:
    """The active Expo tokens of the user behind this request's Mait, or an empty list."""
    mait = getattr(request, "mait", None)
    user = getattr(mait, "user", None) if mait is not None else None
    if user is None:
        return []
    try:
        from .models import PushDevice

        return list(
            PushDevice.objects.filter(user=user, is_active=True)
            .values_list("token", flat=True)
            .distinct()
        )
    except Exception:  # pragma: no cover — DB hiccup must not break the caller
        logger.exception("push: could not read devices for request %s", getattr(request, "pk", "?"))
        return []


def _build_message(request: "AIServiceRequest", token: str) -> dict:
    member_name = getattr(getattr(request, "member", None), "member_name", "") or ""
    mpp_name = getattr(getattr(request, "mpp", None), "mpp_name", "") or ""
    reason_hi = _REASON_HI.get(request.reason, request.get_reason_display())

    title = "नई एआई सेवा अनुरोध"  # "New AI service request"
    # e.g. "सुनीता देवी (भानमनी एमपीपी) — पशु हीट में है"
    where = f" ({mpp_name})" if mpp_name else ""
    body = f"{member_name}{where} — {reason_hi}".strip()

    message = {
        "to": token,
        "title": title,
        "body": body,
        "sound": "default",
        "priority": "high",
        "channelId": "ai-service",
        # What the app reads on tap to open the right request (phase 2 deep-link).
        "data": {
            "type": "ai_service_request",
            "request_id": request.pk,
            "member_code": getattr(getattr(request, "member", None), "member_code", ""),
            "mpp_code": getattr(getattr(request, "mpp", None), "mpp_code", ""),
        },
    }
    return message


def _post(messages: list[dict]) -> None:
    """One POST of all messages to Expo. Runs on a daemon thread; swallows every error."""
    try:
        payload = json.dumps(messages).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Accept-Encoding": "gzip, deflate",
        }
        token = getattr(settings, "EXPO_ACCESS_TOKEN", "") or ""
        if token:
            headers["Authorization"] = f"Bearer {token}"

        req = urllib.request.Request(_expo_url(), data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=_SEND_TIMEOUT_S) as resp:  # noqa: S310 (fixed host)
            resp.read()
        logger.info("push: sent %d message(s) to Expo", len(messages))
    except Exception:
        # Never raised to the caller — the request is already saved and the desk has its answer.
        logger.warning("push: send failed (non-fatal)", exc_info=True)


def send_push_for_request(request: "AIServiceRequest") -> None:
    """
    Notify the Mait of a freshly-raised request, in Hindi, without blocking or ever raising.

    Safe to call unconditionally from the create path: it checks the feature flag, resolves the
    devices, and returns at once, doing the network on a background thread.
    """
    try:
        if not _enabled():
            return
        tokens = _tokens_for_request(request)
        if not tokens:
            return
        messages = [_build_message(request, tok) for tok in tokens]
        threading.Thread(target=_post, args=(messages,), daemon=True).start()
    except Exception:  # pragma: no cover — belt and braces around the whole thing
        logger.warning("push: could not schedule send (non-fatal)", exc_info=True)

"""Request-scoped middleware."""

import uuid

REQUEST_ID_HEADER = "HTTP_X_REQUEST_ID"


class RequestIDMiddleware:
    """
    Attach a request ID to every request and echo it back on the response.

    Mobile clients log the ID alongside their own errors, which is what makes a field
    report ("payment failed around 3pm") traceable to a specific server-side request.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.request_id = request.META.get(REQUEST_ID_HEADER) or str(uuid.uuid4())
        response = self.get_response(request)
        response["X-Request-ID"] = request.request_id
        return response


UPDATE_MESSAGE = {
    "en": "A new version of Mait AI is required. Please install the new version to continue.",
    "hi": "Mait AI का नया संस्करण ज़रूरी है। आगे बढ़ने के लिए कृपया नया संस्करण इंस्टॉल करें।",
}

#: Always answered, whatever the app's version — an app that is too old still has to be able to
#: learn that it is, and the health probe is not an app request at all.
_VERSION_EXEMPT = ("/api/v1/auth/app-version/", "/api/v1/health/")


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = []
    for piece in (value or "").strip().split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def version_below(version: str, minimum: str) -> bool:
    return _version_tuple(version) < _version_tuple(minimum)


class MinimumAppVersionMiddleware:
    """
    Refuse API calls from a mobile app older than ``MOBILE_MIN_VERSION`` with **426 Upgrade
    Required**, so a Mait must install the new build before working.

    The app sends its own version as ``X-App-Version``. A request without one is the portal (a
    browser) or a handset from before the header existed; the latter is told the same thing when
    ``MOBILE_BLOCK_LEGACY_APPS`` is on — recognised by React Native's ``okhttp`` user agent, which
    no browser sends. That switch is off by default so the old fleet is not cut off before the new
    APK has been published at ``MOBILE_UPDATE_URL``.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.conf import settings
        from django.http import JsonResponse

        path = request.path
        if path.startswith("/api/") and not path.startswith(_VERSION_EXEMPT):
            version = request.META.get("HTTP_X_APP_VERSION", "")
            agent = request.META.get("HTTP_USER_AGENT", "").lower()
            minimum = getattr(settings, "MOBILE_MIN_VERSION", "")
            outdated = bool(version) and bool(minimum) and version_below(version, minimum)
            legacy = (
                not version
                and agent.startswith("okhttp")
                and getattr(settings, "MOBILE_BLOCK_LEGACY_APPS", False)
            )
            if outdated or legacy:
                return JsonResponse(
                    {
                        "code": "app_update_required",
                        "detail": f"{UPDATE_MESSAGE['hi']}\n{UPDATE_MESSAGE['en']}",
                        "message": UPDATE_MESSAGE,
                        "min": minimum,
                        "update_url": getattr(settings, "MOBILE_UPDATE_URL", ""),
                    },
                    status=426,
                )
        return self.get_response(request)

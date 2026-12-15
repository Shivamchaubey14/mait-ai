"""An outdated mobile app is refused with 426 so the Mait must update."""

import pytest
from django.test import override_settings

pytestmark = pytest.mark.django_db

URL = "/api/v1/auth/otp/send/"
BODY = {"mobile_no": "9999999990"}


@override_settings(MOBILE_MIN_VERSION="0.3.0")
def test_an_older_app_is_told_to_update(client):
    response = client.post(URL, BODY, content_type="application/json", HTTP_X_APP_VERSION="0.2.9")
    assert response.status_code == 426
    assert response.json()["code"] == "app_update_required"


@override_settings(MOBILE_MIN_VERSION="0.3.0")
def test_a_current_app_passes(client):
    response = client.post(URL, BODY, content_type="application/json", HTTP_X_APP_VERSION="0.3.0")
    assert response.status_code == 200


@override_settings(MOBILE_MIN_VERSION="0.3.0")
def test_the_version_endpoint_is_always_answered(client):
    response = client.get("/api/v1/auth/app-version/", HTTP_X_APP_VERSION="0.0.1")
    assert response.status_code == 200


@override_settings(MOBILE_MIN_VERSION="0.3.0", MOBILE_BLOCK_LEGACY_APPS=False)
def test_a_legacy_app_passes_while_the_switch_is_off(client):
    response = client.post(URL, BODY, content_type="application/json", HTTP_USER_AGENT="okhttp/4.12.0")
    assert response.status_code == 200


@override_settings(MOBILE_MIN_VERSION="0.3.0", MOBILE_BLOCK_LEGACY_APPS=True)
def test_a_legacy_app_is_refused_once_the_switch_is_on(client):
    response = client.post(URL, BODY, content_type="application/json", HTTP_USER_AGENT="okhttp/4.12.0")
    assert response.status_code == 426


@override_settings(MOBILE_MIN_VERSION="0.3.0", MOBILE_BLOCK_LEGACY_APPS=True)
def test_the_portal_is_never_refused(client):
    response = client.post(URL, BODY, content_type="application/json", HTTP_USER_AGENT="Mozilla/5.0")
    assert response.status_code == 200

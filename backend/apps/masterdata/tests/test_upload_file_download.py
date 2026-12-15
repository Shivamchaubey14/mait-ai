"""
Download the original uploaded file for a history row.

The SAP upload screen lists every import; clicking a row's file name offers the exact file that
was uploaded for it. The endpoint streams that stored file back unchanged — the raw SAP export,
not the rebuilt master — so the office can open what was actually loaded on a given day.
"""

from __future__ import annotations

import pytest
from django.core.files.base import ContentFile
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.masterdata.models import DataUploadLog

pytestmark = pytest.mark.django_db

BASE = "/api/v1/admin/uploads"
FILE_BYTES = b"PK\x03\x04 pretend this is an xlsx payload"


@pytest.fixture
def uploader(db):
    return User.objects.create_user(username="admin-dl", full_name="Admin", role=Role.ADMIN)


@pytest.fixture
def admin_client(uploader):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(uploader).access_token}")
    return client


def _upload(uploader, *, with_file=True, name="Member.xlsx") -> DataUploadLog:
    upload = DataUploadLog.objects.create(
        upload_type=DataUploadLog.UploadType.MEMBER,
        file_name=name,
        uploaded_by=uploader,
        status=DataUploadLog.Status.COMPLETED,
    )
    if with_file:
        upload.file.save(name, ContentFile(FILE_BYTES), save=True)
    return upload


def test_the_original_file_is_streamed_back_unchanged(admin_client, uploader):
    upload = _upload(uploader)

    response = admin_client.get(f"{BASE}/{upload.id}/file/")

    assert response.status_code == 200
    assert b"".join(response.streaming_content) == FILE_BYTES
    # Handed back as an attachment named like the file that was uploaded.
    assert "attachment" in response["Content-Disposition"]
    assert "Member.xlsx" in response["Content-Disposition"]


def test_a_download_is_audit_logged_as_a_pii_read(admin_client, uploader):
    from apps.core.models import AuditLog

    upload = _upload(uploader)
    admin_client.get(f"{BASE}/{upload.id}/file/")

    assert AuditLog.objects.filter(
        action=AuditLog.Action.PII_ACCESS, entity_type="upload_file", entity_id=str(upload.id)
    ).exists()


def test_an_upload_with_no_stored_file_is_404(admin_client, uploader):
    upload = _upload(uploader, with_file=False)

    assert admin_client.get(f"{BASE}/{upload.id}/file/").status_code == 404


def test_a_mait_cannot_download_an_upload_file(uploader):
    upload = _upload(uploader)
    mait = User.objects.create_user(username="mait-dl", full_name="Mait", role=Role.MAIT)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(mait).access_token}")

    assert client.get(f"{BASE}/{upload.id}/file/").status_code in (403, 404)

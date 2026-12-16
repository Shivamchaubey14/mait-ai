"""
The AI Service Verification & Fraud Monitoring admin surface.

Four things carry this screen and each fails quietly if wrong: the queue only shows an account the
plants it may see; a review will not land without a reason; a verdict is recorded and audited but
changes nothing about the event or the money; and the section guard keeps the screen off an account
that was never granted it — deciding a Mait's evidence is suspect is not a right every admin holds.
"""

from __future__ import annotations

import uuid

import pytest
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import PortalSection, Role, User
from apps.ai_events.models import (
    AIEvent,
    DuplicateMatch,
    VerificationResult,
    VerificationReview,
)
from apps.core.models import AuditLog

pytestmark = pytest.mark.django_db

BASE = "/api/v1/admin/ai-verification"


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


@pytest.fixture
def reviewer():
    return User.objects.create_user(
        username="reviewer",
        password="pw-for-tests-only",
        full_name="Fraud Desk",
        role=Role.ADMIN,
        portal_sections=[PortalSection.VERIFICATION],
    )


@pytest.fixture
def reviewer_client(reviewer):
    return auth(reviewer)


def make_result(
    mait,
    mpp,
    member,
    animal,
    *,
    risk=VerificationResult.Risk.HIGH,
    score=60,
    status=VerificationResult.Status.PROCESSED,
    review_decision="",
    photo_source=AIEvent.PhotoSource.CAMERA,
    reasons=None,
):
    event = AIEvent.objects.create(
        client_uuid=uuid.uuid4(),
        mait=mait,
        mpp=mpp,
        owner_type=AIEvent.OwnerType.MEMBER,
        member=member,
        animal=animal,
        status=AIEvent.Status.PHOTO_CAPTURED,
        photo_source=photo_source,
        ai_photo_url="ai-photos/x.jpg",
        ai_photo_thumbnail_url="ai-photos/thumbs/x.jpg",
        performed_at=timezone.now(),
    )
    return VerificationResult.objects.create(
        event=event,
        status=status,
        risk_level=risk,
        risk_score=score,
        review_decision=review_decision,
        reasons=reasons or ["A near-identical image is on file for 1 other event."],
    )


class TestSummary:
    def test_counts_by_band_and_review_state(self, reviewer_client, mait, mpp, member, animal):
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.LOW, score=0)
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.HIGH)
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.CRITICAL, score=90)

        body = reviewer_client.get(f"{BASE}/summary/").json()
        assert body["total"] == 3
        assert body["by_risk"]["high"] == 1
        assert body["by_risk"]["critical"] == 1
        assert body["flagged"] == 2  # medium/high/critical, not low
        assert body["pending_review"] == 2  # neither flagged one is reviewed yet
        assert "exposure" in body

    def test_an_admin_without_the_section_is_refused(self, mait, mpp, member, animal):
        make_result(mait, mpp, member, animal)
        other = User.objects.create_user(
            username="no-access",
            password="pw-for-tests-only",
            full_name="No Access",
            role=Role.ADMIN,
            portal_sections=[PortalSection.DASHBOARD],
        )
        assert auth(other).get(f"{BASE}/summary/").status_code == 403


class TestList:
    def test_filters_to_flagged_and_unreviewed(self, reviewer_client, mait, mpp, member, animal):
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.LOW, score=0)
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.HIGH)
        make_result(
            mait, mpp, member, animal, risk=VerificationResult.Risk.HIGH, review_decision="approved"
        )

        rows = reviewer_client.get(f"{BASE}/?flagged=true&reviewed=false").json()["results"]
        assert len(rows) == 1
        assert rows[0]["risk_level"] == "high"
        assert rows[0]["reviewed"] is False
        assert rows[0]["mait_name"] == mait.name

    def test_filters_by_risk_band(self, reviewer_client, mait, mpp, member, animal):
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.CRITICAL, score=90)
        make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.MEDIUM, score=30)

        rows = reviewer_client.get(f"{BASE}/?risk_level=critical").json()["results"]
        assert len(rows) == 1 and rows[0]["risk_level"] == "critical"


class TestDuplicates:
    def test_lists_each_colliding_event_with_the_photos_it_matches(
        self, reviewer_client, mait, mpp, member, animal
    ):
        suspect = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.CRITICAL)
        first = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.LOW, score=0)
        second = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.LOW, score=0)
        make_result(mait, mpp, member, animal)  # no collision: not listed
        DuplicateMatch.objects.create(
            event=suspect.event, matched_event=first.event, kind="near", distance=3
        )
        DuplicateMatch.objects.create(
            event=suspect.event, matched_event=second.event, kind="exact", distance=0
        )

        body = reviewer_client.get(f"{BASE}/duplicates/").json()
        assert body["count"] == 1
        assert body["exact_events"] == 1
        row = body["results"][0]
        assert row["event_id"] == suspect.event_id
        assert row["exact_count"] == 1
        # Closest first, so the exact copy leads.
        assert [m["matched_event_id"] for m in row["matches"]] == [
            second.event_id,
            first.event_id,
        ]
        assert row["matches"][0]["photo_url"].endswith("ai-photos/x.jpg")

    def test_kind_exact_keeps_only_identical_photos(
        self, reviewer_client, mait, mpp, member, animal
    ):
        near = make_result(mait, mpp, member, animal)
        exact = make_result(mait, mpp, member, animal)
        other = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.LOW, score=0)
        DuplicateMatch.objects.create(
            event=near.event, matched_event=other.event, kind="near", distance=4
        )
        DuplicateMatch.objects.create(
            event=exact.event, matched_event=other.event, kind="exact", distance=0
        )

        body = reviewer_client.get(f"{BASE}/duplicates/?kind=exact").json()
        assert [r["event_id"] for r in body["results"]] == [exact.event_id]
        assert reviewer_client.get(f"{BASE}/duplicates/?kind=nope").status_code == 400

    def test_an_admin_without_the_section_is_refused(self, mait, mpp, member, animal):
        admin = User.objects.create_user(
            username="no-section",
            password="pw-for-tests-only",
            role=Role.ADMIN,
            portal_sections=[PortalSection.DASHBOARD],
        )
        assert auth(admin).get(f"{BASE}/duplicates/").status_code == 403


class TestDetail:
    def test_returns_photos_duplicates_and_reasons(
        self, reviewer_client, mait, mpp, member, animal
    ):
        result = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.CRITICAL)
        other = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.LOW, score=0)
        DuplicateMatch.objects.create(
            event=result.event,
            matched_event=other.event,
            kind=DuplicateMatch.Kind.EXACT,
            distance=0,
        )

        body = reviewer_client.get(f"{BASE}/{result.event_id}/").json()
        assert body["risk_level"] == "critical"
        assert body["event"]["proof_photo_url"].endswith("ai-photos/x.jpg")
        assert len(body["duplicates"]) == 1
        assert body["duplicates"][0]["kind"] == "exact"
        assert body["reasons"]

    def test_404_for_an_event_with_no_verification(self, reviewer_client):
        assert reviewer_client.get(f"{BASE}/999999/").status_code == 404


class TestReview:
    def test_records_a_verdict_with_a_reason_and_audits_it(
        self, reviewer_client, reviewer, mait, mpp, member, animal
    ):
        result = make_result(mait, mpp, member, animal, risk=VerificationResult.Risk.HIGH)

        response = reviewer_client.post(
            f"{BASE}/{result.event_id}/review/",
            {"decision": "rejected", "note": "Same photo as event #12 on a different cow."},
            format="json",
        )
        assert response.status_code == 200, response.json()

        result.refresh_from_db()
        assert result.review_decision == "rejected"
        assert result.reviewed_by_id == reviewer.id
        assert result.reviewed_at is not None
        reviews = VerificationReview.objects.filter(event=result.event, decision="rejected")
        assert reviews.count() == 1
        audit = AuditLog.objects.filter(
            action=AuditLog.Action.STATE_CHANGE,
            entity_type="ai_event",
            entity_id=str(result.event_id),
        ).first()
        assert audit is not None
        assert audit.meta_json.get("ai_verification_review") == "rejected"

    def test_a_verdict_without_a_reason_is_refused(
        self, reviewer_client, mait, mpp, member, animal
    ):
        result = make_result(mait, mpp, member, animal)
        response = reviewer_client.post(
            f"{BASE}/{result.event_id}/review/",
            {"decision": "approved", "note": "   "},
            format="json",
        )
        assert response.status_code == 400
        result.refresh_from_db()
        assert result.review_decision == ""

    def test_the_review_does_not_reopen_or_pay_the_event(
        self, reviewer_client, mait, mpp, member, animal
    ):
        result = make_result(mait, mpp, member, animal)
        before = result.event.status
        reviewer_client.post(
            f"{BASE}/{result.event_id}/review/",
            {"decision": "escalated", "note": "Needs a supervisor."},
            format="json",
        )
        result.event.refresh_from_db()
        assert result.event.status == before  # the verdict is evidence, not an action

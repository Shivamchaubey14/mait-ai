"""
``?open=true`` — the unfulfilled requests behind the handset's home bell.

The office's rule: acknowledging a request is a promise, not the work, so a request stays "open"
until the insemination is actually captured. The bell counts open requests, which is why
acknowledging one must not drop it from this list — only completing (or cancelling) it does.
"""

from __future__ import annotations

import pytest
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.accounts.models import Role, User
from apps.ai_events.services import complete_ai_event
from apps.service_requests.models import AIServiceRequest

pytestmark = pytest.mark.django_db

URL = "/api/v1/service-requests/"


def auth(user):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(user).access_token}")
    return client


def make(mait, mpp, member, status):
    return AIServiceRequest.objects.create(
        member=member,
        mpp=mpp,
        mait=mait,
        reason=AIServiceRequest.Reason.HEAT,
        priority=AIServiceRequest.Priority.NORMAL,
        status=status,
    )


@pytest.fixture
def spread(mait, mpp, member):
    """One request in each status, all for the same Mait."""
    S = AIServiceRequest.Status
    return {
        s: make(mait, mpp, member, s)
        for s in (S.PENDING, S.ACKNOWLEDGED, S.IN_PROGRESS, S.COMPLETED, S.CANCELLED, S.EXPIRED)
    }


def ids(body):
    results = body["results"] if isinstance(body, dict) and "results" in body else body
    return {row["id"] for row in results}


class TestMaitOpenFilter:
    def test_open_is_pending_acknowledged_and_in_progress(self, mait, spread):
        body = auth(mait.user).get(URL, {"open": "true"}).json()
        S = AIServiceRequest.Status
        assert ids(body) == {
            spread[S.PENDING].id,
            spread[S.ACKNOWLEDGED].id,
            spread[S.IN_PROGRESS].id,
        }

    def test_acknowledging_does_not_drop_it_from_open(self, mait, spread):
        """The whole point: an acknowledged request is still open work."""
        body = auth(mait.user).get(URL, {"open": "true"}).json()
        assert spread[AIServiceRequest.Status.ACKNOWLEDGED].id in ids(body)

    def test_completed_and_cancelled_are_not_open(self, mait, spread):
        got = ids(auth(mait.user).get(URL, {"open": "true"}).json())
        S = AIServiceRequest.Status
        assert spread[S.COMPLETED].id not in got
        assert spread[S.CANCELLED].id not in got
        assert spread[S.EXPIRED].id not in got

    def test_without_open_a_mait_still_sees_every_status(self, mait, spread):
        got = ids(auth(mait.user).get(URL).json())
        assert got == {r.id for r in spread.values()}


class TestAdminOpenFilter:
    def test_admin_open_filter_narrows_to_unfulfilled(self, mait, mpp, member, spread):
        admin = User.objects.create_user(
            username="desk", password="pw-for-tests-only", full_name="Desk", role=Role.ADMIN
        )
        got = ids(auth(admin).get(URL, {"open": "true"}).json())
        S = AIServiceRequest.Status
        assert got == {
            spread[S.PENDING].id,
            spread[S.ACKNOWLEDGED].id,
            spread[S.IN_PROGRESS].id,
        }


class TestCaptureClosesRequest:
    """Doing the insemination is what clears the bell — not acknowledging the request."""

    def test_completing_an_event_closes_the_members_open_request(
        self, ai_event_ready_to_complete, mait, mpp, member
    ):
        request = make(mait, mpp, member, AIServiceRequest.Status.ACKNOWLEDGED)
        event, _straw = ai_event_ready_to_complete()

        complete_ai_event(event)

        request.refresh_from_db()
        assert request.status == AIServiceRequest.Status.COMPLETED
        assert request.ai_event_id == event.id
        assert request.completed_at is not None

    def test_the_oldest_open_request_is_the_one_closed(
        self, ai_event_ready_to_complete, mait, mpp, member
    ):
        older = make(mait, mpp, member, AIServiceRequest.Status.PENDING)
        newer = make(mait, mpp, member, AIServiceRequest.Status.PENDING)

        event, _straw = ai_event_ready_to_complete()
        complete_ai_event(event)

        older.refresh_from_db()
        newer.refresh_from_db()
        assert older.status == AIServiceRequest.Status.COMPLETED
        assert newer.status == AIServiceRequest.Status.PENDING  # one AI fulfils one request

    def test_no_open_request_is_a_safe_no_op(self, ai_event_ready_to_complete, mait, mpp, member):
        done = make(mait, mpp, member, AIServiceRequest.Status.COMPLETED)
        built, _straw = ai_event_ready_to_complete()
        event = complete_ai_event(built)
        assert event.status == event.Status.COMPLETED  # completion unaffected
        done.refresh_from_db()
        assert done.ai_event_id is None  # an already-closed request is not re-touched

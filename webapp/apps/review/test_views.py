"""DRF endpoint tests for review decisions. Request/response contract
only - apps.engine.services.review is mocked throughout, per
apps.projects.test_views's convention; the domain layer itself (gate
re-check, digest staleness, production_grade regression, CLI/API parity)
is proven once in tests/test_project.py (architecture plan §5/§17).
"""
import uuid
from unittest.mock import patch

import pytest
from rest_framework.test import APIClient

import scripts.project as project


@pytest.fixture
def owner(django_user_model):
    return django_user_model.objects.create_user(
        username="owner", password="pw", email="owner@example.com")


@pytest.fixture
def client(owner):
    api = APIClient()
    api.force_authenticate(user=owner)
    return api


@pytest.mark.django_db
class TestReviewDecisionListCreateView:
    def test_unauthenticated_get_is_rejected(self):
        response = APIClient().get("/api/v1/projects/abc/review-decisions/")
        assert response.status_code == 403

    def test_unauthenticated_post_is_rejected(self):
        response = APIClient().post("/api/v1/projects/abc/review-decisions/", {}, format="json")
        assert response.status_code == 403

    def test_get_returns_404_for_an_unknown_project(self, client):
        with patch("apps.review.views.review_service.list_review_decisions",
                    return_value=None):
            response = client.get("/api/v1/projects/abc/review-decisions/")
        assert response.status_code == 404

    def test_get_returns_the_review_history(self, client):
        history = [{"utc": "2026-09-17T00:00:00Z", "reviewer": "owner@example.com",
                    "decision": "approved", "notes": "", "gate_digest": "abc123"}]
        with patch("apps.review.views.review_service.list_review_decisions",
                    return_value=history):
            response = client.get("/api/v1/projects/abc/review-decisions/")
        assert response.status_code == 200
        assert response.json() == history

    def test_post_requires_expected_digest(self, client):
        response = client.post(
            "/api/v1/projects/abc/review-decisions/",
            {"decision": "approved"}, format="json")
        assert response.status_code == 400

    def test_post_rejects_an_invalid_decision(self, client):
        response = client.post(
            "/api/v1/projects/abc/review-decisions/",
            {"decision": "maybe", "expected_digest": "abc123"}, format="json")
        assert response.status_code == 400

    def test_post_sources_the_reviewer_from_request_user_not_the_body(self, client):
        entry = {"utc": "2026-09-17T00:00:00Z", "reviewer": "owner@example.com",
                 "decision": "approved", "notes": "", "gate_digest": "abc123"}
        with patch("apps.review.views.review_service.record_decision",
                    return_value=entry) as record:
            response = client.post(
                "/api/v1/projects/abc/review-decisions/",
                {"decision": "approved", "expected_digest": "abc123",
                 "reviewer": "someone-else@evil.example"},
                format="json")
        assert response.status_code == 201
        record.assert_called_once_with(
            "abc", "owner@example.com", "approved", "", "abc123")

    def test_falls_back_to_username_when_the_user_has_no_email(self, django_user_model):
        user = django_user_model.objects.create_user(username="noemail", password="pw")
        api = APIClient()
        api.force_authenticate(user=user)
        entry = {"utc": "2026-09-17T00:00:00Z", "reviewer": "noemail",
                 "decision": "rejected", "notes": "", "gate_digest": "abc123"}
        with patch("apps.review.views.review_service.record_decision",
                    return_value=entry) as record:
            response = api.post(
                "/api/v1/projects/abc/review-decisions/",
                {"decision": "rejected", "expected_digest": "abc123"}, format="json")
        assert response.status_code == 201
        record.assert_called_once_with("abc", "noemail", "rejected", "", "abc123")

    def test_a_stale_digest_is_reported_as_409(self, client):
        with patch("apps.review.views.review_service.record_decision",
                    side_effect=project.ReviewDecisionError("expected_digest is stale")):
            response = client.post(
                "/api/v1/projects/abc/review-decisions/",
                {"decision": "approved", "expected_digest": "abc123"}, format="json")
        assert response.status_code == 409

    def test_unmet_blockers_are_reported_as_409(self, client):
        with patch("apps.review.views.review_service.record_decision",
                    side_effect=project.ReviewDecisionError("cannot approve: no title set")):
            response = client.post(
                "/api/v1/projects/abc/review-decisions/",
                {"decision": "approved", "expected_digest": "abc123"}, format="json")
        assert response.status_code == 409

    def test_an_unknown_project_is_reported_as_404(self, client):
        with patch("apps.review.views.review_service.record_decision",
                    side_effect=project.ProjectError(["not a project: abc"])):
            response = client.post(
                "/api/v1/projects/abc/review-decisions/",
                {"decision": "approved", "expected_digest": "abc123"}, format="json")
        assert response.status_code == 404

    def test_a_busy_project_is_reported_as_409(self, client):
        with patch("apps.review.views.review_service.record_decision",
                    side_effect=project.ProjectBusyError("abc")):
            response = client.post(
                "/api/v1/projects/abc/review-decisions/",
                {"decision": "approved", "expected_digest": "abc123"}, format="json")
        assert response.status_code == 409


class TestNoAutomatedCaller:
    """Extends architecture plan §5's static check to the web layer: the
    Celery dispatcher must never be able to record a review decision - only
    this app's own view may call into review_service.record_decision."""

    def test_stage_funcs_does_not_include_a_review_stage(self):
        from apps.engine.tasks import STAGE_FUNCS
        assert "review" not in STAGE_FUNCS
        assert "approve" not in STAGE_FUNCS
        assert "reject" not in STAGE_FUNCS

    def test_tasks_module_never_imports_review_service(self):
        import apps.engine.tasks as tasks_module
        assert not hasattr(tasks_module, "review")


@pytest.mark.django_db
class TestVisualGradeView:
    def test_records_the_claim_with_the_session_user_as_reviewer(self, client, owner):
        entry = {"utc": "2026-09-17T00:00:00Z", "reviewer": owner.get_username(),
                 "notes": "reviewed at full size", "asset_count": 3, "production_grade": True}
        with patch("apps.review.views.review_service.record_visual_grade",
                   return_value=entry) as record:
            response = client.post("/api/v1/projects/abc/visual-grade/",
                                   {"production_grade": True, "notes": "reviewed at full size"},
                                   format="json")
        assert response.status_code == 201
        assert response.json() == entry
        record.assert_called_once_with("abc", owner.email or owner.get_username(), True,
                                       "reviewed at full size")

    def test_the_claim_is_required_never_defaulted(self, client):
        with patch("apps.review.views.review_service.record_visual_grade") as record:
            response = client.post("/api/v1/projects/abc/visual-grade/", {}, format="json")
        assert response.status_code == 400
        record.assert_not_called()

    def test_a_refused_claim_is_a_409(self, client):
        import scripts.project as project
        with patch("apps.review.views.review_service.record_visual_grade",
                   side_effect=project.ReviewDecisionError("no images")):
            response = client.post("/api/v1/projects/abc/visual-grade/",
                                   {"production_grade": True}, format="json")
        assert response.status_code == 409

    def test_unauthenticated_request_is_rejected(self):
        response = APIClient().post("/api/v1/projects/abc/visual-grade/",
                                    {"production_grade": True}, format="json")
        assert response.status_code == 403


@pytest.mark.django_db
class TestAudioGradeView:
    """The audio verdict exists in the browser, not only on the CLI: the
    gate holds synthesised music until a human listens, and the human doing
    the review is here."""

    def test_records_the_verdict_with_the_session_user_as_reviewer(self, client, owner):
        entry = {"utc": "2026-09-19T00:00:00Z", "reviewer": owner.get_username(),
                 "notes": "listened end to end", "production_grade": True}
        with patch("apps.review.views.review_service.record_audio_grade",
                   return_value=entry) as record:
            response = client.post("/api/v1/projects/abc/audio-grade/",
                                   {"production_grade": True, "notes": "listened end to end"},
                                   format="json")
        assert response.status_code == 201
        assert response.json() == entry
        record.assert_called_once_with("abc", owner.email or owner.get_username(), True,
                                       "listened end to end")

    def test_the_verdict_is_required_never_defaulted(self, client):
        with patch("apps.review.views.review_service.record_audio_grade") as record:
            response = client.post("/api/v1/projects/abc/audio-grade/", {}, format="json")
        assert response.status_code == 400
        record.assert_not_called()

    def test_a_refused_verdict_is_a_409(self, client):
        import scripts.project as project
        with patch("apps.review.views.review_service.record_audio_grade",
                   side_effect=project.ReviewDecisionError("no audio track")):
            response = client.post("/api/v1/projects/abc/audio-grade/",
                                   {"production_grade": True}, format="json")
        assert response.status_code == 409

    def test_unauthenticated_request_is_rejected(self):
        response = APIClient().post("/api/v1/projects/abc/audio-grade/",
                                    {"production_grade": True}, format="json")
        assert response.status_code == 403


REVISION = {"number": 1, "utc": "2026-10-08T00:00:00Z", "reviewer": "owner@example.com",
            "feedback": "too loud", "areas": ["audio"], "invalidated": [],
            "archived_to": "revisions/01", "state": "PENDING"}


@pytest.mark.django_db
class TestRevisionView:
    def test_unauthenticated_post_is_rejected(self):
        response = APIClient().post("/api/v1/projects/abc/revisions/", {}, format="json")
        assert response.status_code in (401, 403)

    def test_rejects_with_notes_then_starts_produce(self, client):
        with patch("apps.review.views.review_service.start_revision",
                   return_value=REVISION) as start, \
             patch("apps.review.views.pipeline_service.trigger_stage") as trigger:
            trigger.return_value = (None, True)
            response = client.post(
                "/api/v1/projects/abc/revisions/",
                {"feedback": "too loud", "areas": ["audio"], "expected_digest": "d1"},
                format="json")
        assert response.status_code == 201
        # The reviewer is the session user, never the request body.
        start.assert_called_once_with("abc", "owner@example.com", "too loud", ["audio"], "d1")
        assert trigger.call_args[0][:2] == ("abc", "produce")
        # PipelineRun.client_request_id is a UUID column: a non-UUID id was
        # a 500 in the browser even though every mocked test passed.
        assert isinstance(trigger.call_args[0][2], uuid.UUID)
        assert response.json()["revision"]["number"] == 1

    def test_no_areas_lets_the_domain_decide_from_the_notes(self, client):
        with patch("apps.review.views.review_service.start_revision",
                   return_value=REVISION) as start, \
                patch("apps.review.views.pipeline_service.trigger_stage") as trigger:
            trigger.return_value = (None, True)
            response = client.post(
                "/api/v1/projects/abc/revisions/",
                {"feedback": "too loud", "expected_digest": "d1"}, format="json")
        assert response.status_code == 201
        assert start.call_args[0][3] == []

    def test_feedback_is_required(self, client):
        with patch("apps.review.views.review_service.start_revision") as start:
            response = client.post(
                "/api/v1/projects/abc/revisions/",
                {"feedback": "", "areas": ["audio"], "expected_digest": "d1"}, format="json")
        assert response.status_code == 400
        start.assert_not_called()

    def test_a_busy_project_still_records_the_revision(self, client):
        with patch("apps.review.views.review_service.start_revision", return_value=REVISION), \
             patch("apps.review.views.pipeline_service.trigger_stage",
                   side_effect=project.ProjectBusyError("abc")):
            response = client.post(
                "/api/v1/projects/abc/revisions/",
                {"feedback": "too loud", "areas": ["audio"], "expected_digest": "d1"},
                format="json")
        assert response.status_code == 201
        assert response.json()["run"] is None
        assert "in progress" in response.json()["run_error"]

    def test_a_refused_revision_is_a_409(self, client):
        with patch("apps.review.views.review_service.start_revision",
                   side_effect=project.ReviewDecisionError("expected_digest is stale")), \
             patch("apps.review.views.pipeline_service.trigger_stage") as trigger:
            response = client.post(
                "/api/v1/projects/abc/revisions/",
                {"feedback": "too loud", "areas": ["audio"], "expected_digest": "d1"},
                format="json")
        assert response.status_code == 409
        trigger.assert_not_called()


@pytest.mark.django_db
class TestGateView:
    def test_reevaluates_and_returns_the_status_report(self, client):
        report = {"video_id": "abc", "recorded": "NEEDS_ATTENTION", "verdict": "NEEDS_ATTENTION",
                  "blocking": ["x"], "stale": False, "digest_state": "MATCHES"}
        with patch("apps.review.views.review_service.reevaluate_gate", return_value=report):
            response = client.post("/api/v1/projects/abc/gate/", {}, format="json")
        assert response.status_code == 200
        assert response.json()["digest_state"] == "MATCHES"

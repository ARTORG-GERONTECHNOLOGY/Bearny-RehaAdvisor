"""
Intervention views tests
========================

Endpoints covered
-----------------
``GET  /api/interventions/all/``
``GET  /api/interventions/all/<patient_id>/``   → ``list_all_interventions``
``POST /api/interventions/add/``                 → ``add_new_intervention``
``GET  /api/interventions/<id>/``                → ``get_intervention_detail``
``GET  /api/interventions/<id>/assigned-diagnoses/<spec>/therapist/<th_id>/``
                                                 → ``list_intervention_diagnoses``
``POST /api/therapists/<th_id>/interventions/assign-to-patient-types/``
                                                 → ``assign_intervention_to_types``
``POST /api/therapists/<th_id>/interventions/remove-from-patient-types/``
                                                 → ``remove_intervention_from_types``
``POST /api/recomendation/add/patientgroup/``    → ``create_patient_group``
``GET  /api/therapists/<th_id>/template-plan``   → ``template_plan_preview``
``POST /api/therapists/<th_id>/templates/apply`` → ``apply_template_to_patient``

Coverage goals
--------------
Happy-path
  * Listing, fetching, and creating interventions.
  * Assigning and removing a therapist's default recommendation for a diagnosis.
  * Adding a patient-type group to an intervention.
  * Template plan preview and template application.

Input validation (400)
  * Missing required fields per endpoint (title, description, contentType,
    duration, diagnosis, interventions list, etc.).
  * Malformed JSON body.
  * Invalid ObjectId strings.
  * Duplicate external_id + language combination on creation.
  * Duplicate patient group (same diagnosis + speciality).

Resource not found (404)
  * Unknown intervention, therapist, or patient ObjectId.
  * Trying to remove an assignment that does not exist.

HTTP method enforcement (405)
  * Each endpoint refuses wrong HTTP verbs.

Response shape verification
  * ``list_all_interventions`` returns a JSON array; each item has
    ``_id``, ``title``, ``content_type``, ``is_private``.
  * ``get_intervention_detail`` returns ``recommendation`` + ``feedback``.
  * Successful mutations return ``success: true``.

Test setup
----------
The ``mongo_mock`` autouse fixture provides an isolated in-memory mongomock
connection for every test.

File-upload tests mock ``default_storage.save`` to avoid touching the
filesystem.
"""

import io
import json
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from unittest.mock import patch

import mongomock
import pytest
from bson import ObjectId
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import JsonResponse
from django.test import Client
from django.utils import timezone

from core.models import (
    DefaultInterventions,
    DiagnosisAssignmentSettings,
    FeedbackEntry,
    FeedbackQuestion,
    Intervention,
    LibraryInterventionLogs,
    Patient,
    PatientInterventionLogs,
    PatientType,
    RehabilitationPlan,
    Therapist,
    User,
)

# ---------------------------------------------------------------------------
# Client / fixtures
# ---------------------------------------------------------------------------

client = Client()


@pytest.fixture(autouse=True, scope="function")
def mongo_mock():
    """Isolated in-memory MongoDB for every test."""
    from mongoengine import connect, disconnect
    from mongoengine.connection import _connections

    # Reset the module-level star_q_ids cache so each test sees a fresh DB.
    import utils.interventions as interventions_utils

    interventions_utils._star_q_ids_cache.update({"ids": None, "ts": 0.0})

    alias = "default"
    if alias in _connections:
        disconnect(alias)

    conn = connect(
        "mongoenginetest",
        alias=alias,
        host="mongodb://localhost",
        mongo_client_class=mongomock.MongoClient,
    )
    yield conn
    disconnect(alias)


# ---------------------------------------------------------------------------
# Factory helpers
# ---------------------------------------------------------------------------


def make_upload(name="test.mp4", content=b"Fake video data", content_type="video/mp4"):
    return SimpleUploadedFile(name=name, content=content, content_type=content_type)


def create_intervention(external_id="test_stretch_001", language="en"):
    return Intervention(
        external_id=external_id,
        language=language,
        title="Stretching",
        description="Full body stretching session.",
        content_type="Video",
        patient_types=[],
        keywords=["Stretch"],
    ).save()


def create_therapist_and_intervention():
    user = User(
        username="therapist",
        email="t@example.com",
        phone="123",
        createdAt="2023-01-01",
        isActive=True,
    ).save()
    therapist = Therapist(
        userId=user,
        name="Therapist",
        first_name="Test",
        specializations=["Cardiology"],
        clinics=["Inselspital"],
        default_recommendations=[],
    ).save()
    intervention = create_intervention()
    return therapist, intervention


def add_default_recommendation_block(therapist, intervention, diagnosis="Heart Attack"):
    """Add a properly structured DiagnosisAssignmentSettings block to a therapist."""
    block = DiagnosisAssignmentSettings(
        active=True,
        interval=1,
        unit="week",
        selected_days=["Monday"],
        end_type="count",
        count_limit=7,
        start_day=1,
        end_day=7,
    )
    therapist.default_recommendations.append(
        DefaultInterventions(
            recommendation=intervention,
            diagnosis_assignments={diagnosis: [block]},
        )
    )
    therapist.save()


# ===========================================================================
# list_all_interventions  —  GET /api/interventions/all/
# ===========================================================================


def test_list_all_interventions_success(mongo_mock):
    """
    GET /api/interventions/all/ with at least one Intervention in the
    database returns HTTP 200 and a JSON list containing an item with a
    ``title`` field.
    """
    create_intervention()
    resp = client.get("/api/interventions/all/", HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert any("title" in item for item in data)


def test_list_all_interventions_empty_db(mongo_mock):
    """
    GET /api/interventions/all/ with no Interventions returns HTTP 200
    with an empty JSON list.  The endpoint must not crash on an empty DB.
    """
    resp = client.get("/api/interventions/all/", HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200
    assert resp.json() == []


def test_list_all_interventions_response_item_shape(mongo_mock):
    """
    Each item in the list response must contain the keys the frontend
    relies on: ``_id``, ``title``, ``content_type``, and ``is_private``.
    """
    create_intervention()
    resp = client.get("/api/interventions/all/", HTTP_AUTHORIZATION="Bearer test")
    items = resp.json()
    assert len(items) >= 1
    item = items[0]
    for key in ("_id", "title", "content_type", "is_private"):
        assert key in item, f"Expected key '{key}' missing from list item"


# ===========================================================================
# add_new_intervention  —  POST /api/interventions/add/
# ===========================================================================


def test_add_new_intervention_success(mongo_mock):
    """
    POST with all required fields and a valid external media URL returns
    HTTP 200 with ``success: true``.
    """
    payload = {
        "title": "Yoga Session",
        "description": "A yoga session",
        "contentType": "video",
        "duration": "30",
        "external_id": "test_yoga_001",
        "language": "en",
        "media": json.dumps(
            [
                {
                    "kind": "external",
                    "media_type": "website",
                    "url": "https://example.com/yoga",
                }
            ]
        ),
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["success"] is True


@patch("core.views.recomendation_views.default_storage.save")
def test_add_new_intervention_with_file_upload(mock_save, mongo_mock):
    """
    POST with a multipart file upload returns HTTP 200 with ``success: true``.
    ``default_storage.save`` is mocked to avoid filesystem access.
    """
    mock_save.return_value = "videos/test.mp4"
    dummy_file = make_upload()

    resp = client.post(
        "/api/interventions/add/",
        data={
            "title": "Pilates",
            "description": "A pilates class",
            "contentType": "video",
            "language": "en",
            "duration": "30",
            "media_file": dummy_file,
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["success"] is True


def test_add_new_intervention_missing_title(mongo_mock):
    """
    Omitting ``title`` returns 400 with ``field_errors.title``.
    Title is the primary human-readable identifier of an intervention.
    """
    payload = {
        "description": "Missing title",
        "contentType": "video",
        "duration": "30",
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "title" in resp.json().get("field_errors", {})


def test_add_new_intervention_missing_description(mongo_mock):
    """
    Omitting ``description`` returns 400 with ``field_errors.description``.
    """
    payload = {
        "title": "Test",
        "contentType": "video",
        "duration": "30",
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "description" in resp.json().get("field_errors", {})


def test_add_new_intervention_missing_content_type(mongo_mock):
    """
    Omitting ``contentType`` returns 400 with ``field_errors.contentType``.
    The content type determines how the media is rendered in the frontend.
    """
    payload = {
        "title": "Test",
        "description": "desc",
        "duration": "30",
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "contentType" in resp.json().get("field_errors", {})


def test_add_new_intervention_duration_zero_or_missing(mongo_mock):
    """
    Providing ``duration=0`` (or omitting it) returns 400 with
    ``field_errors.duration``.  Zero-duration interventions are meaningless.
    """
    payload = {
        "title": "Test",
        "description": "desc",
        "contentType": "video",
        "duration": "0",
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "duration" in resp.json().get("field_errors", {})


def test_add_new_intervention_duplicate_external_id(mongo_mock):
    """
    Creating an Intervention with an ``external_id`` + ``language`` pair
    that already exists returns 400.  The ``external_id`` is a stable
    cross-system identifier and must be unique per language.
    """
    create_intervention(external_id="test_dup_001", language="en")

    payload = {
        "external_id": "test_dup_001",
        "language": "en",
        "title": "Duplicate",
        "description": "Same external_id",
        "contentType": "video",
        "duration": "30",
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    # The duplicate-check early-return path returns {"error": "..."} without a success key.
    assert "error" in resp.json()


def test_add_new_intervention_missing_language(mongo_mock):
    """
    POST without ``language`` returns HTTP 400 with a ``language`` field error
    instead of saving the intervention as English.
    """
    payload = {
        "title": "Atemübungen",
        "description": "Übungen für die Atmung",
        "contentType": "video",
        "duration": "10",
        "media": json.dumps([{"kind": "external", "media_type": "website", "url": "https://example.com/a"}]),
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "language" in resp.json()["field_errors"]
    assert Intervention.objects(title="Atemübungen").count() == 0


def test_add_new_intervention_unsupported_language(mongo_mock):
    """POST with a language the app doesn't support returns HTTP 400 with a ``language`` field error."""
    payload = {
        "title": "Atemübungen",
        "description": "Übungen für die Atmung",
        "contentType": "video",
        "duration": "10",
        "language": "german",
        "media": json.dumps([{"kind": "external", "media_type": "website", "url": "https://example.com/a"}]),
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "language" in resp.json()["field_errors"]


def test_add_new_intervention_get_method_not_allowed(mongo_mock):
    """
    GET to the add-intervention endpoint returns 405.  Only POST is accepted.
    """
    resp = client.get("/api/interventions/add/", HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 405


def test_add_new_intervention_missing_duration(mongo_mock):
    """
    Omitting the ``duration`` key entirely returns 400 with ``field_errors.duration``.

    Regression test: the AddInterventionPopup frontend form previously did not send
    ``duration`` at all, causing every manual upload to fail silently with a generic
    error.  This test pins the backend's validation path so the error is explicit.
    """
    payload = {
        "title": "Duration Missing",
        "description": "No duration key in payload",
        "contentType": "video",
        # duration intentionally omitted
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 400
    assert "duration" in resp.json().get("field_errors", {})


@patch("core.views.recomendation_views.default_storage.save")
def test_add_new_intervention_arbitrary_filename(mock_save, mongo_mock):
    """
    The manual-upload endpoint (/api/interventions/add/) accepts files with
    arbitrary, human-readable names — unlike the batch import endpoint which
    enforces a strict {id}_{format}_{lang}.{ext} naming convention.

    Regression test: uploading 'Combinatieoefeningen 1.MP4' (real Dutch exercise
    video used in acceptance testing) must succeed end-to-end when all other
    required fields are provided.
    """
    mock_save.return_value = "videos/Combinatieoefeningen 1.MP4"

    video_file = SimpleUploadedFile(
        name="Combinatieoefeningen 1.MP4",
        content=b"fake-mp4-content",
        content_type="video/mp4",
    )
    payload = {
        "title": "Combinatieoefeningen",
        "description": "Combination exercises video.",
        "contentType": "video",
        "duration": "30",
        "language": "nl",
        "media_file": video_file,
    }
    resp = client.post(
        "/api/interventions/add/",
        data=payload,
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["success"] is True

    iv = Intervention.objects().first()
    assert iv is not None
    assert iv.duration == 30
    assert iv.language == "nl"
    assert len(iv.media) == 1
    assert iv.media[0].media_type == "video"
    assert iv.media[0].file_path == "videos/Combinatieoefeningen 1.MP4"


_MEDIA_URL = json.dumps([{"kind": "external", "media_type": "video", "url": "https://example.com/v"}])
_MEDIA_WEB = json.dumps([{"kind": "external", "media_type": "website", "url": "https://example.com"}])


def test_add_new_intervention_language_pt(mongo_mock):
    """
    Language 'pt' (Portuguese) is accepted and stored.
    Regression test: PT was missing from the frontend dropdown and must
    round-trip correctly through the API.
    """
    payload = {
        "title": "Yoga em Português",
        "description": "Sessão de yoga",
        "contentType": "video",
        "duration": "30",
        "language": "pt",
        "media": _MEDIA_URL,
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["success"] is True
    iv = Intervention.objects(language="pt").first()
    assert iv is not None
    assert iv.language == "pt"


def test_add_new_intervention_language_nl(mongo_mock):
    """
    Language 'nl' (Dutch) is accepted and stored.
    Regression test: NL was missing from the frontend dropdown and must
    round-trip correctly through the API.
    """
    payload = {
        "title": "Yoga in het Nederlands",
        "description": "Yoga sessie",
        "contentType": "video",
        "duration": "30",
        "language": "nl",
        "media": _MEDIA_URL,
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["success"] is True
    iv = Intervention.objects(language="nl").first()
    assert iv is not None
    assert iv.language == "nl"


def test_add_new_intervention_new_format_external_id(mongo_mock):
    """
    External ID in the new {4-digit}_{format} format (e.g. '3500_web') is
    stored as-is; language is provided separately.
    """
    payload = {
        "title": "Web Intervention",
        "description": "A web-based intervention",
        "contentType": "website",
        "duration": "15",
        "external_id": "3500_web",
        "language": "de",
        "media": _MEDIA_WEB,
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    iv = Intervention.objects(external_id="3500_web", language="de").first()
    assert iv is not None
    assert iv.external_id == "3500_web"
    assert iv.language == "de"


def test_add_new_intervention_self_made_external_id(mongo_mock):
    """
    External ID with 5-digit prefix (self-made content, e.g. '30500_vid')
    is accepted with any supported language including 'pt'.
    """
    payload = {
        "title": "Custom Video",
        "description": "A self-made video",
        "contentType": "video",
        "duration": "20",
        "external_id": "30500_vid",
        "language": "pt",
        "media": _MEDIA_URL,
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    iv = Intervention.objects(external_id="30500_vid", language="pt").first()
    assert iv is not None
    assert iv.external_id == "30500_vid"


def test_add_new_intervention_primary_diagnosis_stored_as_list(mongo_mock):
    """
    primary_diagnosis sent as a JSON array in the taxonomy field is stored
    as a list in MongoDB (ListField), not collapsed to a string.
    """
    payload = {
        "title": "Multi-diagnosis intervention",
        "description": "Applies to several diagnoses",
        "contentType": "video",
        "language": "en",
        "duration": "30",
        "media": _MEDIA_URL,
        "taxonomy": json.dumps({"primary_diagnosis": ["Stroke", "Arrhythmia"]}),
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    iv = Intervention.objects(title="Multi-diagnosis intervention").first()
    assert iv is not None
    assert isinstance(iv.primary_diagnosis, list)
    assert "Stroke" in iv.primary_diagnosis
    assert "Arrhythmia" in iv.primary_diagnosis


def test_add_new_intervention_primary_diagnosis_single_string_still_works(mongo_mock):
    """
    primary_diagnosis sent as a single string (legacy) is coerced to a list.
    """
    payload = {
        "title": "Single diagnosis",
        "description": "One diagnosis",
        "contentType": "video",
        "language": "en",
        "duration": "30",
        "media": _MEDIA_URL,
        "taxonomy": json.dumps({"primary_diagnosis": "Stroke"}),
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    iv = Intervention.objects(title="Single diagnosis").first()
    assert iv is not None
    assert isinstance(iv.primary_diagnosis, list)
    assert "Stroke" in iv.primary_diagnosis


def test_add_new_intervention_direct_list_fields_are_capped(mongo_mock):
    """
    Taxonomy lists sent as direct POST fields (no ``taxonomy`` blob) are
    parsed, capped at 30 items, and each item truncated to 80 characters.
    """
    payload = {
        "title": "Direct fields",
        "description": "Legacy form fields",
        "contentType": "video",
        "language": "en",
        "duration": "30",
        "media": _MEDIA_URL,
        "topic": "Balance, Strength",
        "keywords": json.dumps(["x" * 100] + [f"kw{i}" for i in range(40)]),
    }
    resp = client.post("/api/interventions/add/", data=payload, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200, resp.content.decode()
    iv = Intervention.objects(title="Direct fields").first()
    assert iv.topic == ["Balance", "Strength"]
    assert iv.keywords == ["x" * 80] + [f"kw{i}" for i in range(29)]


@patch("core.views.recomendation_views.default_storage.save")
def test_add_new_intervention_unknown_extension_uses_content_type(mock_save, mongo_mock):
    """
    A ``media_file`` with an extension that implies no media type falls back
    to the intervention's content type.
    """
    mock_save.return_value = "others/notes.docx"
    resp = client.post(
        "/api/interventions/add/",
        data={
            "title": "Worksheet",
            "description": "A printable worksheet",
            "contentType": "website",
            "language": "en",
            "duration": "10",
            "media_file": make_upload(name="notes.docx", content_type="application/msword"),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert Intervention.objects(title="Worksheet").first().media[0].media_type == "website"


@patch("core.views.recomendation_views.default_storage.save")
def test_add_new_intervention_media_entry_unknown_extension_uses_entry_type(mock_save, mongo_mock):
    """
    A file referenced from the ``media`` JSON with an unrecognised extension
    keeps the media_type chosen for that entry, not the content type, and is
    not reported as invalid JSON.
    """
    mock_save.return_value = "others/track.flac"
    resp = client.post(
        "/api/interventions/add/",
        data={
            "title": "Breathing track",
            "description": "Guided breathing",
            "contentType": "text",
            "language": "en",
            "duration": "10",
            "media": json.dumps([{"kind": "file", "media_type": "audio", "file_field": "upload_0"}]),
            "upload_0": make_upload(name="track.flac", content_type="audio/flac"),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert Intervention.objects(title="Breathing track").first().media[0].media_type == "audio"


# ===========================================================================
# get_intervention_detail  —  GET /api/interventions/<id>/
# ===========================================================================


def test_get_intervention_detail_success(mongo_mock):
    """
    GET /api/interventions/<id>/ for an existing Intervention returns 200
    with a body that contains the ``recommendation`` key.
    """
    intervention = create_intervention()
    resp = client.get(f"/api/interventions/{intervention.id}/", HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 200
    assert "recommendation" in resp.json()


def test_get_intervention_detail_response_shape(mongo_mock):
    """
    The detail response must contain both ``recommendation`` and ``feedback``
    keys.  ``feedback`` is an empty list when no patient logs exist.
    """
    intervention = create_intervention()
    resp = client.get(f"/api/interventions/{intervention.id}/", HTTP_AUTHORIZATION="Bearer test")
    data = resp.json()
    assert "recommendation" in data, "response must have 'recommendation'"
    assert "feedback" in data, "response must have 'feedback'"
    assert isinstance(data["feedback"], list)


def test_get_intervention_detail_lists_plan_and_library_feedback(mongo_mock):
    """Library feedback is listed next to plan feedback, marked by source."""
    intervention = create_intervention()
    question = FeedbackQuestion(questionSubject="Intervention", questionKey="q_detail", answer_type="text").save()
    user = User(username="p_detail", createdAt=datetime.now(), isActive=True).save()
    therapist = Therapist(userId=User(username="t_detail", createdAt=datetime.now()).save()).save()
    patient = Patient(userId=user, patient_code="P_DETAIL", therapist=therapist).save()
    plan = RehabilitationPlan(
        patientId=patient, therapistId=therapist, startDate=datetime.now(), endDate=datetime.now(), status="active"
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now(),
        feedback=[FeedbackEntry(questionId=question, comment="from plan")],
    ).save()
    LibraryInterventionLogs(
        userId=patient,
        interventionId=intervention,
        date=datetime.now(),
        feedback=[FeedbackEntry(questionId=question, comment="from library")],
    ).save()

    resp = client.get(f"/api/interventions/{intervention.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert sorted((f["comment"], f["source"]) for f in resp.json()["feedback"]) == [
        ("from library", "library"),
        ("from plan", "plan"),
    ]


def test_get_intervention_detail_not_found(mongo_mock):
    """
    GET with an ObjectId that matches no Intervention returns 404.
    """
    resp = client.get(f"/api/interventions/{ObjectId()}/", HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 404


def test_get_intervention_detail_method_not_allowed(mongo_mock):
    """
    POST to the detail endpoint returns 405.  The detail view is GET-only.
    """
    intervention = create_intervention()
    resp = client.post(
        f"/api/interventions/{intervention.id}/",
        data="{}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


# ===========================================================================
# list_intervention_diagnoses
# — GET /api/interventions/<id>/assigned-diagnoses/<spec>/therapist/<th_id>/
# ===========================================================================


def test_list_intervention_diagnoses_success(mongo_mock):
    """
    GET for a therapist who has a default recommendation block returns 200
    with a ``diagnoses`` dict and an ``all`` flag.
    """
    therapist, intervention = create_therapist_and_intervention()

    therapist.default_recommendations.append(
        DefaultInterventions(
            recommendation=intervention,
            diagnosis_assignments={
                "Heart Attack": [
                    {
                        "active": True,
                        "interval": 1,
                        "unit": "week",
                        "selected_days": [],
                        "end_type": "count",
                        "count_limit": 14,
                        "start_day": 1,
                        "end_day": 14,
                        "suggested_execution_time": 30,
                    }
                ]
            },
        )
    )
    therapist.save()

    resp = client.get(
        f"/api/interventions/{intervention.id}/assigned-diagnoses/Cardiology/therapist/{therapist.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    assert "diagnoses" in resp.json()


def test_list_intervention_diagnoses_not_found(mongo_mock):
    """
    Passing an ObjectId that matches no Therapist returns 404.
    """
    resp = client.get(
        f"/api/interventions/{ObjectId()}/assigned-diagnoses/Cardiology/therapist/{ObjectId()}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_list_intervention_diagnoses_method_not_allowed(mongo_mock):
    """
    POST to the diagnoses endpoint returns 405.  Only GET is accepted.
    """
    therapist, intervention = create_therapist_and_intervention()
    resp = client.post(
        f"/api/interventions/{intervention.id}/assigned-diagnoses/Cardiology/therapist/{therapist.userId.id}/",
        data="{}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


# ===========================================================================
# assign_intervention_to_types
# — POST /api/therapists/<th_id>/interventions/assign-to-patient-types/
# ===========================================================================

ASSIGN_URL = "/api/therapists/{th_id}/interventions/assign-to-patient-types/"
VALID_ASSIGN_PAYLOAD = {
    "diagnosis": "Heart Attack",
    "interventions": [
        {
            "interval": 2,
            "unit": "week",
            "selectedDays": ["Monday"],
            "start_day": 1,
            "end": {"type": "count", "count": 7},
            "suggested_execution_time": "10",
        }
    ],
}


def test_assign_intervention_to_types_success(mongo_mock):
    """
    POST a complete, valid payload for an existing therapist + intervention
    returns HTTP 200 or 201 with ``success: true``.
    """
    therapist, intervention = create_therapist_and_intervention()
    payload = dict(VALID_ASSIGN_PAYLOAD)
    payload["interventions"] = [
        {
            **VALID_ASSIGN_PAYLOAD["interventions"][0],
            "interventionId": str(intervention.id),
        }
    ]

    resp = client.post(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code in (200, 201), resp.content.decode()
    assert resp.json().get("success") is True


def test_assign_intervention_to_types_all_past_and_future_payload(mongo_mock):
    """
    all_past_and_future scope (sent inside the intervention entry, like the UI does)
    validates auto_apply_starting_from and returns the existing patient apply summary.
    """
    therapist, intervention = create_therapist_and_intervention()

    def post(starting_from):
        payload = dict(VALID_ASSIGN_PAYLOAD)
        payload["interventions"] = [
            {
                **VALID_ASSIGN_PAYLOAD["interventions"][0],
                "interventionId": str(intervention.id),
                "auto_apply_scope": "all_past_and_future",
                "auto_apply_starting_from": starting_from,
            }
        ]
        return client.post(
            ASSIGN_URL.format(th_id=therapist.userId.id),
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer test",
        )

    resp = post("2026-02-01")
    assert resp.status_code in (200, 201), resp.content.decode()
    body = resp.json()
    assert body.get("success") is True
    assert body["existing_patients_applied"] == {"patients_affected": 0, "applied": 0, "sessions_created": 0}

    # The start date is only validated for this scope, so a 400 proves the scope was read.
    resp = post("not-a-date")
    assert resp.status_code == 400
    assert "auto_apply_starting_from" in resp.json()["field_errors"]


def _assign_now_to_existing_patients(schedule):
    """Assigns a block with all_past_and_future from Mon 2026-02-02 and returns the matching patient's session times."""
    therapist, intervention = create_therapist_and_intervention()
    patient_user = User(username="patient", createdAt=datetime(2026, 1, 1), isActive=True).save()
    patient = Patient(
        userId=patient_user,
        patient_code="PAT-AUTO",
        therapist=therapist,
        clinic="Inselspital",
        diagnosis=["Heart Attack"],
        reha_end_date=datetime(2026, 6, 1),
    ).save()
    payload = {
        "diagnosis": "Heart Attack",
        "interventions": [
            {
                "interventionId": str(intervention.id),
                "suggested_execution_time": 600,
                "auto_apply_scope": "all_past_and_future",
                "auto_apply_starting_from": "2026-02-02",
                **schedule,
            }
        ],
    }

    resp = client.post(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code in (200, 201), resp.content.decode()
    assert resp.json()["existing_patients_applied"]["patients_affected"] == 1

    dates = RehabilitationPlan.objects(patientId=patient).first().interventions[0].dates
    local = [timezone.localtime(d if timezone.is_aware(d) else d.replace(tzinfo=dt_timezone.utc)) for d in dates]
    return [d.strftime("%a %d.%m %H:%M") for d in sorted(local)]


def test_assign_intervention_to_types_applies_weekly_block_to_existing_patients(mongo_mock):
    """
    A weekly Mon/Fri block for days 1–14 lands on those weekdays within the
    two weeks from auto_apply_starting_from, at the suggested time.
    """
    sessions = _assign_now_to_existing_patients(
        {
            "unit": "week",
            "interval": 1,
            "selectedDays": ["Mon", "Fri"],
            "start_day": 1,
            "end": {"type": "count", "count": 14},
        }
    )
    assert sessions == ["Mon 02.02 10:00", "Fri 06.02 10:00", "Mon 09.02 10:00", "Fri 13.02 10:00"]


def test_assign_intervention_to_types_applies_daily_block_to_existing_patients(mongo_mock):
    """
    A block every 2 days for days 3–9 starts on day 3 and stops at day 9.
    """
    sessions = _assign_now_to_existing_patients(
        {"unit": "day", "interval": 2, "selectedDays": [], "start_day": 3, "end": {"type": "count", "count": 9}}
    )
    assert sessions == ["Wed 04.02 10:00", "Fri 06.02 10:00", "Sun 08.02 10:00", "Tue 10.02 10:00"]


def test_assign_intervention_to_types_keep_previous_clips_earlier_block(mongo_mock):
    """
    keep_previous=true clips the existing block at the new start_day and appends
    the new block instead of replacing it.
    """
    therapist, intervention = create_therapist_and_intervention()
    add_default_recommendation_block(therapist, intervention)  # days 1-7
    payload = dict(VALID_ASSIGN_PAYLOAD)
    payload["interventions"] = [
        {
            **VALID_ASSIGN_PAYLOAD["interventions"][0],
            "interventionId": str(intervention.id),
            "start_day": 5,
            "keep_previous": True,
        }
    ]

    resp = client.post(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code in (200, 201), resp.content.decode()

    blocks = Therapist.objects.get(id=therapist.id).default_recommendations[0].diagnosis_assignments["Heart Attack"]
    assert [(b.start_day, b.end_day) for b in blocks][0] == (1, 4)
    assert len(blocks) == 2
    assert blocks[1].start_day == 5


def test_assign_intervention_to_types_therapist_not_found(mongo_mock):
    """
    Supplying an unknown therapist ObjectId returns 404.
    """
    therapist, intervention = create_therapist_and_intervention()
    payload = dict(VALID_ASSIGN_PAYLOAD)
    payload["interventions"] = [
        {
            **VALID_ASSIGN_PAYLOAD["interventions"][0],
            "interventionId": str(intervention.id),
        }
    ]

    resp = client.post(
        ASSIGN_URL.format(th_id=ObjectId()),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_assign_intervention_to_types_missing_diagnosis(mongo_mock):
    """
    Omitting ``diagnosis`` returns 400 with ``field_errors.diagnosis``.
    Every assignment must be tied to a specific patient diagnosis.
    """
    therapist, intervention = create_therapist_and_intervention()
    payload = {
        "interventions": [
            {
                "interventionId": str(intervention.id),
                "interval": 1,
                "unit": "week",
                "selectedDays": [],
                "start_day": 1,
                "end": {"type": "count", "count": 7},
            }
        ]
    }
    resp = client.post(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "diagnosis" in resp.json().get("field_errors", {})


def test_assign_intervention_to_types_missing_interventions_list(mongo_mock):
    """
    Omitting the ``interventions`` list returns 400 with
    ``field_errors.interventions``.  At least one entry is required.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        data=json.dumps({"diagnosis": "Heart Attack"}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "interventions" in resp.json().get("field_errors", {})


def test_assign_intervention_to_types_malformed_json(mongo_mock):
    """
    Sending a body that is not valid JSON returns 400.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        data="{bad json}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400


def test_assign_intervention_to_types_get_method_not_allowed(mongo_mock):
    """
    GET to the assign endpoint returns 405.  Only POST is accepted.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.get(
        ASSIGN_URL.format(th_id=therapist.userId.id),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


# ===========================================================================
# remove_intervention_from_types
# — POST /api/therapists/<th_id>/interventions/remove-from-patient-types/
# ===========================================================================

REMOVE_URL = "/api/therapists/{th_id}/interventions/remove-from-patient-types/"


def test_remove_intervention_from_types_success(mongo_mock):
    """
    POST with a valid therapist, a valid intervention ID that has an existing
    recommendation block for the given diagnosis, returns 200 with
    ``success: true``.
    """
    therapist, intervention = create_therapist_and_intervention()
    add_default_recommendation_block(therapist, intervention, diagnosis="Heart Attack")

    payload = {
        "intervention_id": str(intervention.id),
        "diagnosis": "Heart Attack",
    }
    resp = client.post(
        REMOVE_URL.format(th_id=therapist.userId.id),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json().get("success") is True


def test_remove_intervention_from_types_no_recommendation(mongo_mock):
    """
    Removing an intervention that has no default recommendation entry for
    the therapist returns 404.
    """
    therapist, intervention = create_therapist_and_intervention()
    payload = {
        "intervention_id": str(intervention.id),
        "diagnosis": "Heart Attack",
    }
    resp = client.post(
        REMOVE_URL.format(th_id=therapist.userId.id),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_remove_intervention_from_types_therapist_not_found(mongo_mock):
    """
    Supplying an unknown therapist ObjectId returns 404.
    """
    therapist, intervention = create_therapist_and_intervention()
    payload = {
        "intervention_id": str(intervention.id),
        "diagnosis": "Heart Attack",
    }
    resp = client.post(
        REMOVE_URL.format(th_id=ObjectId()),
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_remove_intervention_from_types_missing_intervention_id(mongo_mock):
    """
    Omitting ``intervention_id`` returns 400 with
    ``field_errors.intervention_id``.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        REMOVE_URL.format(th_id=therapist.userId.id),
        data=json.dumps({"diagnosis": "Heart Attack"}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "intervention_id" in resp.json().get("field_errors", {})


def test_remove_intervention_from_types_missing_diagnosis(mongo_mock):
    """
    Omitting ``diagnosis`` returns 400 with ``field_errors.diagnosis``.
    """
    therapist, intervention = create_therapist_and_intervention()
    resp = client.post(
        REMOVE_URL.format(th_id=therapist.userId.id),
        data=json.dumps({"intervention_id": str(intervention.id)}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "diagnosis" in resp.json().get("field_errors", {})


def test_remove_intervention_from_types_malformed_json(mongo_mock):
    """
    Sending a body that is not valid JSON returns 400.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        REMOVE_URL.format(th_id=therapist.userId.id),
        data="{bad json}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400


def test_remove_intervention_from_types_get_method_not_allowed(mongo_mock):
    """
    GET to the remove endpoint returns 405.  Only POST is accepted.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.get(
        REMOVE_URL.format(th_id=therapist.userId.id),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


# ===========================================================================
# create_patient_group  —  POST /api/recomendation/add/patientgroup/
# ===========================================================================

GROUP_URL = "/api/recomendation/add/patientgroup/"


def test_create_patient_group_success(mongo_mock):
    """
    POST a complete payload with a valid ``interventionId`` returns 200
    with ``success: true``.  A new ``PatientType`` entry is appended to
    the Intervention document.
    """
    intervention = create_intervention()
    payload = {
        "interventionId": str(intervention.id),
        "diagnosis": "Stroke",
        "speciality": "Cardiology",
        "frequency": "Weekly",
    }
    resp = client.post(
        GROUP_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    assert resp.json()["success"] is True


def test_create_patient_group_missing_fields(mongo_mock):
    """
    Sending a body that omits required fields (``interventionId``,
    ``diagnosis``, ``speciality``, ``frequency``) returns 400 with
    ``field_errors`` naming the missing keys.
    """
    resp = client.post(
        GROUP_URL,
        data=json.dumps({"diagnosis": "Stroke"}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    errors = resp.json().get("field_errors", {})
    assert "interventionId" in errors
    assert "speciality" in errors
    assert "frequency" in errors


def test_create_patient_group_not_found(mongo_mock):
    """
    Supplying a valid ObjectId that matches no Intervention returns 404.
    """
    payload = {
        "interventionId": str(ObjectId()),
        "diagnosis": "Stroke",
        "speciality": "Cardiology",
        "frequency": "Weekly",
    }
    resp = client.post(
        GROUP_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_create_patient_group_duplicate_returns_400(mongo_mock):
    """
    Creating a second patient group with the same (``diagnosis`` +
    ``speciality``) combination on the same Intervention returns 400.
    Duplicate groups would produce ambiguous recommendations.
    """
    intervention = create_intervention()
    payload = {
        "interventionId": str(intervention.id),
        "diagnosis": "Stroke",
        "speciality": "Cardiology",
        "frequency": "Weekly",
    }
    # First creation — should succeed
    client.post(
        GROUP_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    # Second creation — must be rejected
    resp = client.post(
        GROUP_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert resp.json().get("success") is False


def test_create_patient_group_invalid_objectid(mongo_mock):
    """
    Sending a malformed ObjectId string for ``interventionId`` returns 400.
    """
    payload = {
        "interventionId": "not-an-objectid",
        "diagnosis": "Stroke",
        "speciality": "Cardiology",
        "frequency": "Weekly",
    }
    resp = client.post(
        GROUP_URL,
        data=json.dumps(payload),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400


def test_create_patient_group_get_method_not_allowed(mongo_mock):
    """
    GET to the patient-group endpoint returns 405.  Only POST is accepted.
    """
    resp = client.get(GROUP_URL, HTTP_AUTHORIZATION="Bearer test")
    assert resp.status_code == 405


# ===========================================================================
# template_plan_preview  —  GET /api/therapists/<th_id>/template-plan
# ===========================================================================

PREVIEW_URL = "/api/therapists/{th_id}/template-plan"


def test_template_plan_preview_success(mongo_mock):
    """
    GET the template plan preview for an existing therapist returns 200 with
    ``horizon_days`` and ``items`` keys.  When no recommendations exist,
    ``items`` is an empty list.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.get(
        PREVIEW_URL.format(th_id=therapist.userId.id),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "horizon_days" in data
    assert "items" in data
    assert isinstance(data["items"], list)


def test_template_plan_preview_with_recommendation(mongo_mock):
    """
    When the therapist has at least one default recommendation block,
    the preview ``items`` list is non-empty and each item has
    ``intervention``, ``diagnosis``, ``schedule``, and ``occurrences``.
    """
    therapist, intervention = create_therapist_and_intervention()
    intervention.external_id = "EXT-PREVIEW"
    intervention.save()
    add_default_recommendation_block(therapist, intervention, diagnosis="Heart Attack")

    resp = client.get(
        PREVIEW_URL.format(th_id=therapist.userId.id),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    items = resp.json().get("items", [])
    assert len(items) >= 1
    item = items[0]
    for key in ("intervention", "diagnosis", "schedule", "occurrences"):
        assert key in item, f"Expected key '{key}' in template preview item"
    assert item["intervention"]["external_id"] == "EXT-PREVIEW"
    assert item["intervention"]["language"] == intervention.language


def test_template_plan_preview_therapist_not_found(mongo_mock):
    """
    GET with an unknown therapist ObjectId returns 404.
    """
    resp = client.get(
        PREVIEW_URL.format(th_id=ObjectId()),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


# ===========================================================================
# apply_template_to_patient
# — POST /api/therapists/<th_id>/templates/apply
# ===========================================================================

APPLY_URL = "/api/therapists/{th_id}/templates/apply"


def test_apply_template_missing_required_fields(mongo_mock):
    """
    POST with an empty body returns 400 with ``field_errors`` naming the
    three required fields: ``patientId``, ``diagnosis``, ``effectiveFrom``.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        APPLY_URL.format(th_id=therapist.userId.id),
        data=json.dumps({}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    errors = resp.json().get("field_errors", {})
    assert "patientId" in errors
    assert "diagnosis" in errors
    assert "effectiveFrom" in errors


def test_apply_template_therapist_not_found(mongo_mock):
    """
    Supplying an unknown therapist ObjectId returns 404 before even
    looking up the patient.
    """
    resp = client.post(
        APPLY_URL.format(th_id=ObjectId()),
        data=json.dumps(
            {
                "patientId": str(ObjectId()),
                "diagnosis": "Heart Attack",
                "effectiveFrom": "2025-01-01",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_apply_template_patient_not_found(mongo_mock):
    """
    Supplying a valid therapist but an unknown patientId returns 404.
    The view must not create partial rehabilitation plans.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        APPLY_URL.format(th_id=therapist.userId.id),
        data=json.dumps(
            {
                "patientId": str(ObjectId()),
                "diagnosis": "Heart Attack",
                "effectiveFrom": "2025-01-01",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_apply_template_invalid_effective_date(mongo_mock):
    """
    Sending an ``effectiveFrom`` value that cannot be parsed as a date
    returns 400 with ``field_errors.effectiveFrom``.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.post(
        APPLY_URL.format(th_id=therapist.userId.id),
        data=json.dumps(
            {
                "patientId": str(ObjectId()),
                "diagnosis": "Heart Attack",
                "effectiveFrom": "not-a-date",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "effectiveFrom" in resp.json().get("field_errors", {})


def test_apply_template_success_creates_plan(mongo_mock):
    """
    Applying a diagnosis template with a matching default recommendation
    writes the intervention into the patient's rehabilitation plan.
    """
    therapist, intervention = create_therapist_and_intervention()
    add_default_recommendation_block(therapist, intervention)
    patient_user = User(username="patient", createdAt=datetime.now(), isActive=True).save()
    patient = Patient(
        userId=patient_user,
        patient_code="PAT-APPLY",
        name="Patient",
        first_name="Test",
        age="30",
        therapist=therapist,
        sex="Male",
        diagnosis=["Heart Attack"],
        function=["Cardiology"],
        level_of_education="High School",
        professional_status="Employed Full-Time",
        marital_status="Single",
        lifestyle=[],
        personal_goals=[],
        reha_end_date=datetime.now() + timedelta(days=60),
    ).save()

    resp = client.post(
        APPLY_URL.format(th_id=therapist.userId.id),
        data=json.dumps(
            {
                "patientId": str(patient.id),
                "diagnosis": "Heart Attack",
                "effectiveFrom": datetime.now().date().isoformat(),
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    plan = RehabilitationPlan.objects(patientId=patient).first()
    assert plan is not None
    assert len(plan.interventions) == 1


def test_apply_template_get_method_not_allowed(mongo_mock):
    """
    GET to the apply-template endpoint returns 405.  Only POST is accepted.
    """
    therapist, _ = create_therapist_and_intervention()
    resp = client.get(
        APPLY_URL.format(th_id=therapist.userId.id),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405

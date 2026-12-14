"""
Therapist views tests
=====================

Endpoints covered
-----------------
``GET  /api/therapists/<therapist_id>/patients/`` → ``list_therapist_patients``
``POST /api/analytics/log``                        → ``create_log``

Coverage goals
--------------
Happy-path
  * Therapist can list active assigned patients.
  * Response includes profile fields used by the therapist UI.
  * Analytics log entries can be created for a valid user.

Input validation / branch coverage
  * Invalid therapist ObjectId returns HTTP 400.
  * Non-existent therapist returns HTTP 404.
  * Wrong method on patient list returns HTTP 405.
  * Inactive patients are excluded from therapist list.
  * Invalid analytics payloads return HTTP 400/404 with error response.

Test setup
----------
The ``mongo_mock`` autouse fixture provides an isolated in-memory mongomock
connection for every test function.
"""

import json
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

import mongomock
import pytest
from bson import ObjectId
from django.test import Client
from django.utils import timezone

from core.models import (
    AnswerOption,
    FeedbackEntry,
    FeedbackQuestion,
    FitbitData,
    FitbitUserToken,
    GeneralFeedback,
    GoogleHealthData,
    GoogleHealthUserToken,
    HealthQuestionnaire,
    Intervention,
    InterventionAssignment,
    Logs,
    Patient,
    PatientComment,
    PatientICFRating,
    PatientInterventionLogs,
    PatientThresholds,
    QuestionnaireAssignment,
    RehabilitationPlan,
    SleepData,
    Therapist,
    Translation,
    User,
)
from core.views.therapist_views import (
    _adherence,
    _avg,
    _day_key,
    _feedback_computing,
    _sum_points_for_day,
)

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


def create_therapist_with_patient(*, patient_active=True):
    therapist_user = User(
        username="therapist",
        email="t@example.com",
        phone="123",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    therapist = Therapist(
        userId=therapist_user,
        name="Therapist",
        first_name="John",
        specializations=["Cardiology"],
        clinics=["Inselspital"],
    ).save()

    patient_user = User(
        username="patient",
        email="p@example.com",
        phone="456",
        createdAt=datetime.now(),
        isActive=patient_active,
    ).save()
    patient = Patient(
        userId=patient_user,
        patient_code=f"PAT-{str(ObjectId())[-6:]}",
        name="Doe",
        first_name="Jane",
        age="30",
        therapist=therapist,
        clinic="Inselspital",
        sex="Male",
        diagnosis=["Stroke"],
        function=["Cardiology"],
        level_of_education="High School",
        professional_status="Employed Full-Time",
        marital_status="Single",
        lifestyle=["Moderate Exercise"],
        personal_goals=["Improved Mobility"],
        reha_end_date=datetime.now() + timedelta(days=30),
        wearable_device="fitbit",
    ).save()

    return therapist, patient


def _make_therapist(username, clinics):
    """Helper: create a therapist user + Therapist with given clinics."""
    u = User(
        username=username,
        email=f"{username}@example.com",
        phone="000",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    return Therapist(
        userId=u,
        name="T",
        first_name="F",
        specializations=["Cardiology"],
        clinics=clinics,
    ).save()


def _make_patient(username, therapist, clinic):
    """Helper: create a patient user + Patient with given clinic."""
    u = User(
        username=username,
        email=f"{username}@example.com",
        phone="000",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    return Patient(
        userId=u,
        patient_code=f"PAT-{str(ObjectId())[-6:]}",
        name="Doe",
        first_name=username,
        age="30",
        therapist=therapist,
        clinic=clinic,
        sex="Male",
        diagnosis=["Stroke"],
        function=["Cardiology"],
        level_of_education="High School",
        professional_status="Employed Full-Time",
        marital_status="Single",
        lifestyle=[],
        personal_goals=[],
    ).save()


def test_list_therapist_patients_success():
    therapist, patient = create_therapist_with_patient()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert any(p["username"] == patient.userId.username for p in data)


def test_list_therapist_patients_not_found():
    resp = client.get(f"/api/therapists/{ObjectId()}/patients/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.status_code == 404
    assert resp.json()["error"] == "Therapist not found"


def test_list_therapist_patients_invalid_id_returns_400():
    resp = client.get(
        "/api/therapists/not-an-object-id/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 400
    assert resp.json()["error"] == "Invalid therapist ID"


def test_list_therapist_patients_method_not_allowed():
    therapist, _ = create_therapist_with_patient()

    resp = client.post(
        f"/api/therapists/{therapist.userId.id}/patients/",
        data={},
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 405


def test_list_therapist_patients_excludes_inactive_users():
    therapist, patient = create_therapist_with_patient(patient_active=False)

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert all(row["_id"] != str(patient.id) for row in data)


def test_list_therapist_patients_includes_rehab_end_date():
    """rehab_end_date must be present in the response (kept for backwards compatibility)."""
    therapist, patient = create_therapist_with_patient()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    data = resp.json()
    row = next((p for p in data if p["_id"] == str(patient.id)), None)
    assert row is not None, "Patient should appear in the list"
    assert "rehab_end_date" in row, "rehab_end_date must be included in the response"
    assert row["rehab_end_date"] is not None, "Patient fixture has reha_end_date set — must not be null"


def test_list_therapist_patients_rehab_end_date_null_for_active_patient():
    """Patients without an end date should have rehab_end_date: null."""
    therapist_user = User(
        username=f"th-{ObjectId()}",
        email=f"th-{ObjectId()}@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    therapist = Therapist(
        userId=therapist_user,
        name="Therapist",
        first_name="John",
        clinics=["Inselspital"],
    ).save()
    pt_user = User(
        username=f"pt-{ObjectId()}",
        email=f"pt-{ObjectId()}@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    Patient(
        userId=pt_user,
        patient_code=f"PAT-{ObjectId()}",
        therapist=therapist,
        clinic="Inselspital",
        reha_end_date=None,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist_user.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    data = resp.json()
    row = next((p for p in data if p.get("username") == pt_user.username), None)
    assert row is not None
    assert "rehab_end_date" in row
    assert row["rehab_end_date"] is None


def test_list_therapist_patients_includes_study_end_date():
    """study_end_date drives the active/completed split on the frontend."""
    therapist_user = User(
        username=f"th-{ObjectId()}",
        email=f"th-{ObjectId()}@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    therapist = Therapist(
        userId=therapist_user,
        name="Therapist",
        first_name="John",
        clinics=["Inselspital"],
    ).save()
    pt_user = User(
        username=f"pt-{ObjectId()}",
        email=f"pt-{ObjectId()}@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    study_end = datetime(2026, 6, 1)
    Patient(
        userId=pt_user,
        patient_code=f"PAT-{ObjectId()}",
        therapist=therapist,
        clinic="Inselspital",
        study_end_date=study_end,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist_user.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    data = resp.json()
    row = next((p for p in data if p.get("username") == pt_user.username), None)
    assert row is not None
    assert "study_end_date" in row
    assert row["study_end_date"] is not None
    assert row["study_end_date"].startswith("2026-06-01")


def test_list_therapist_patients_study_end_date_null_when_not_set():
    therapist_user = User(
        username=f"th-{ObjectId()}",
        email=f"th-{ObjectId()}@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    therapist = Therapist(
        userId=therapist_user,
        name="Therapist",
        first_name="John",
        clinics=["Inselspital"],
    ).save()
    pt_user = User(
        username=f"pt-{ObjectId()}",
        email=f"pt-{ObjectId()}@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    Patient(
        userId=pt_user,
        patient_code=f"PAT-{ObjectId()}",
        therapist=therapist,
        clinic="Inselspital",
        study_end_date=None,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist_user.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    data = resp.json()
    row = next((p for p in data if p.get("username") == pt_user.username), None)
    assert row is not None
    assert "study_end_date" in row
    assert row["study_end_date"] is None


def test_list_therapist_patients_includes_last_online_and_biomarker_fields():
    therapist, patient = create_therapist_with_patient()

    Logs(userId=patient.userId, action="LOGIN", actor_role="Patient").save()
    FitbitData(
        user=patient.userId,
        date=datetime.now() - timedelta(days=1),
        steps=1000,
        active_minutes=20,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    payload = resp.json()
    patient_row = next(row for row in payload if row["_id"] == str(patient.id))
    assert patient_row["last_online"] is not None
    assert "biomarker" in patient_row
    assert patient_row["biomarker"]["steps_avg"] == 1000.0
    assert patient_row["biomarker"]["activity_min"] == 20.0


def test_last_online_uses_most_recent_patient_activity_not_just_login():
    therapist, patient = create_therapist_with_patient()

    # Older LOGIN log
    Logs(
        userId=patient.userId,
        action="LOGIN",
        actor_role="Patient",
        timestamp=datetime(2026, 1, 1),
    ).save()
    # More recent non-login activity
    Logs(
        userId=patient.userId,
        action="INTERVENTION_VIEW",
        actor_role="Patient",
        timestamp=datetime(2026, 3, 15),
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    payload = resp.json()
    patient_row = next(row for row in payload if row["_id"] == str(patient.id))
    assert patient_row["last_online"].startswith("2026-03-15")


def test_create_log_success_for_existing_user():
    user = User(
        username="logger",
        email="logger@example.com",
        createdAt=datetime.now(),
        isActive=True,
    ).save()

    long_details = "x" * 700
    resp = client.post(
        "/api/analytics/log",
        data=json.dumps(
            {
                "user": str(user.id),
                "action": "REHATABLE",
                "started": datetime.now().isoformat(),
                "ended": datetime.now().isoformat(),
                "details": long_details,
                "userAgent": "pytest-agent",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "ok"
    log = Logs.objects.get(id=ObjectId(body["log_id"]))
    assert log.userId.id == user.id
    assert len(log.details) == 500


def test_create_log_without_user_returns_400():
    resp = client.post(
        "/api/analytics/log",
        data=json.dumps({"action": "REHATABLE"}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 400
    assert Logs.objects.count() == 0


def test_create_log_with_patient_reference():
    therapist, patient = create_therapist_with_patient()

    resp = client.post(
        "/api/analytics/log",
        data=json.dumps(
            {
                "user": str(therapist.userId.id),
                "patient": str(patient.id),
                "action": "HEALTH_PAGE",
                "userAgent": "pytest-agent",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 201
    body = resp.json()
    log = Logs.objects.get(id=ObjectId(body["log_id"]))
    assert log.patient is not None
    assert str(log.patient.id) == str(patient.id)


def test_create_log_invalid_json_returns_400():
    resp = client.post(
        "/api/analytics/log",
        data="not-json",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 400
    assert "error" in resp.json()


def test_create_log_unknown_user_returns_404():
    resp = client.post(
        "/api/analytics/log",
        data=json.dumps(
            {
                "user": str(ObjectId()),
                "action": "OTHER",
                "userAgent": "pytest-agent",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 404
    assert "error" in resp.json()


def _build_q(question_key):
    return FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey=question_key,
        translations=[Translation(language="en", text=question_key)],
        possibleAnswers=[
            AnswerOption(key="1", translations=[Translation(language="en", text="1")]),
            AnswerOption(key="2", translations=[Translation(language="en", text="2")]),
        ],
        answer_type="select",
    ).save()


def test_helper_avg_filters_non_numeric_values():
    assert _avg([1, 2, "x", None]) == 1.5
    assert _avg(["x", None]) is None


def test_helper_day_key_returns_date_component():
    dt = datetime(2026, 1, 1, 12, 30)
    assert _day_key(dt).isoformat() == "2026-01-01"


def test_sum_points_for_day_ignores_non_numeric_zero_and_other_questions():
    q = _build_q(f"qk-{ObjectId()}")
    other_q = _build_q(f"qk-{ObjectId()}")

    rating_doc = type("DummyRating", (), {})()
    rating_doc.feedback_entries = [
        FeedbackEntry(questionId=q, answerKey=[AnswerOption(key="2")]),
        FeedbackEntry(questionId=q, answerKey=[AnswerOption(key="0")]),
        FeedbackEntry(questionId=q, answerKey=[AnswerOption(key="bad")]),
        FeedbackEntry(questionId=other_q, answerKey=[AnswerOption(key="4")]),
    ]

    points = _sum_points_for_day([rating_doc], {str(q.id)})
    assert points == 2


def test_adherence_uses_schedule_when_plan_exists():
    therapist, patient = create_therapist_with_patient()
    intervention = Intervention(
        external_id=f"e-{ObjectId()}",
        language="en",
        title="Breathing",
        description="Breathing exercise",
        content_type="Video",
    ).save()

    # Noon, so reading plan dates as UTC never shifts them onto another local day.
    now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=now - timedelta(days=10),
        endDate=now + timedelta(days=10),
        status="active",
        interventions=[
            InterventionAssignment(
                interventionId=intervention,
                dates=[
                    now - timedelta(days=1),
                    now - timedelta(days=2),
                    now + timedelta(days=1),
                ],
            )
        ],
    ).save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=now - timedelta(days=1),
        status=["completed"],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=now - timedelta(days=2),
        status=["skipped"],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=now - timedelta(days=20),
        status=["completed"],
    ).save()

    adherence_7, adherence_total = _adherence(patient)
    assert adherence_7 == 50
    # Orphaned log (now-20) is NOT on a scheduled day, so it must not inflate the
    # numerator. Only 1 of 2 past scheduled days has a completed log → 50 %.
    assert adherence_total == 50


def test_adherence_falls_back_to_logs_when_no_schedule():
    therapist, patient = create_therapist_with_patient()
    intervention = Intervention(
        external_id=f"e-{ObjectId()}",
        language="en",
        title="Relaxation",
        description="Relaxation exercise",
        content_type="Audio",
    ).save()
    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=5),
        endDate=datetime.now() + timedelta(days=5),
        status="active",
        interventions=[],
    ).save()

    # No scheduled denominator: fallback to completed/(completed+skipped).
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=1),
        status=["completed"],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=2),
        status=["skipped"],
    ).save()

    adherence_7, adherence_total = _adherence(patient)
    assert adherence_7 == 50
    assert adherence_total == 50


def test_adherence_returns_none_when_no_logs_and_no_schedule():
    _, patient = create_therapist_with_patient()
    adherence_7, adherence_total = _adherence(patient)
    assert adherence_7 is None
    assert adherence_total is None


def test_feedback_computing_returns_empty_without_assignments():
    _, patient = create_therapist_with_patient()
    summary, last = _feedback_computing(patient)
    assert summary == []
    assert last is None


def test_feedback_computing_handles_questionnaire_without_questions():
    therapist, patient = create_therapist_with_patient()
    qn = HealthQuestionnaire(key=f"HN-{ObjectId()}", title="No Questions", questions=[]).save()
    RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=7),
        endDate=datetime.now() + timedelta(days=7),
        status="active",
        questionnaires=[
            QuestionnaireAssignment(
                questionnaireId=qn,
                dates=[datetime.now() - timedelta(days=1)],
            )
        ],
    ).save()

    summary, last = _feedback_computing(patient)
    assert len(summary) == 1
    assert summary[0]["title"] == "No Questions"
    assert summary[0]["expected_total"] == 0
    assert summary[0]["answered_total"] == 0
    assert summary[0]["low_score"] is False
    assert last is None


def test_feedback_computing_scores_and_adherence_for_two_answer_days():
    therapist, patient = create_therapist_with_patient()
    q1 = _build_q(f"qk-{ObjectId()}")
    q2 = _build_q(f"qk-{ObjectId()}")
    qn = HealthQuestionnaire(
        key=f"HN-{ObjectId()}",
        title="Health Weekly",
        questions=[q1, q2],
    ).save()

    now = datetime.now()
    RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=now - timedelta(days=10),
        endDate=now + timedelta(days=10),
        status="active",
        questionnaires=[
            QuestionnaireAssignment(
                questionnaireId=qn,
                dates=[now - timedelta(days=2), now - timedelta(days=1)],
            )
        ],
    ).save()

    PatientICFRating(
        questionId=q1,
        patientId=patient,
        icfCode="b280",
        date=now - timedelta(days=1),
        feedback_entries=[
            FeedbackEntry(questionId=q1, answerKey=[AnswerOption(key="1")]),
            FeedbackEntry(questionId=q2, answerKey=[AnswerOption(key="1")]),
        ],
    ).save()
    PatientICFRating(
        questionId=q1,
        patientId=patient,
        icfCode="b280",
        date=now - timedelta(days=2),
        feedback_entries=[FeedbackEntry(questionId=q1, answerKey=[AnswerOption(key="2")])],
    ).save()

    summary, last = _feedback_computing(patient)
    assert len(summary) == 1
    item = summary[0]
    assert item["title"] == "Health Weekly"
    assert item["expected_total"] == 2
    assert item["expected_7"] == 2
    assert item["answered_total"] == 2
    assert item["answered_7"] == 2
    assert item["adherence_total"] == 100
    assert item["adherence_7"] == 100
    assert item["last_score"] == 2
    assert item["prev_score"] == 2
    assert item["delta_score"] == 0
    assert item["low_score"] is True
    assert item["last_answered_at"] is not None
    assert last is not None


# ---------------------------------------------------------------------------
# Clinic-based patient filtering tests
# ---------------------------------------------------------------------------


def test_patient_same_clinic_appears_in_list(mongo_mock):
    """Patient whose clinic matches the therapist's clinic is returned."""
    therapist = _make_therapist("th_clinic1", ["Inselspital"])
    patient = _make_patient("pat_clinic1", therapist, "Inselspital")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    ids = [row["_id"] for row in resp.json()]
    assert str(patient.id) in ids


def test_patient_different_clinic_excluded_from_list(mongo_mock):
    """Patient at a different clinic does not appear in the therapist's list."""
    therapist = _make_therapist("th_clinic2", ["Inselspital"])
    other_therapist = _make_therapist("th_other", ["Berner Reha Centrum"])
    patient = _make_patient("pat_other_clinic", other_therapist, "Berner Reha Centrum")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    ids = [row["_id"] for row in resp.json()]
    assert str(patient.id) not in ids


def test_patient_no_clinic_excluded_from_list(mongo_mock):
    """Patient with no clinic set does not appear in any therapist's list."""
    therapist = _make_therapist("th_clinic3", ["Inselspital"])
    patient = _make_patient("pat_no_clinic", therapist, "")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    ids = [row["_id"] for row in resp.json()]
    assert str(patient.id) not in ids


def test_therapist_no_clinics_returns_empty_list(mongo_mock):
    """Therapist with no clinics configured sees an empty patient list."""
    therapist = _make_therapist("th_no_clinics", [])
    _make_patient("pat_insel", therapist, "Inselspital")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    assert resp.json() == []


def test_therapist_multiple_clinics_shows_patients_from_all(mongo_mock):
    """Therapist with multiple clinics sees patients from every assigned clinic."""
    therapist = _make_therapist("th_multi", ["Inselspital", "Berner Reha Centrum"])
    p_insel = _make_patient("pat_insel2", therapist, "Inselspital")
    p_bern = _make_patient("pat_bern", therapist, "Berner Reha Centrum")
    p_other = _make_patient("pat_leuven", therapist, "Leuven")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    ids = [row["_id"] for row in resp.json()]
    assert str(p_insel.id) in ids
    assert str(p_bern.id) in ids
    assert str(p_other.id) not in ids


def test_list_therapist_patients_includes_clinic_field(mongo_mock):
    """Response rows expose the patient's clinic, used by the overview clinic filter."""
    therapist = _make_therapist("th_clinic_field", ["Inselspital", "Berner Reha Centrum"])
    p_insel = _make_patient("pat_clinic_field_insel", therapist, "Inselspital")
    p_bern = _make_patient("pat_clinic_field_bern", therapist, "Berner Reha Centrum")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    by_id = {row["_id"]: row for row in resp.json()}
    assert by_id[str(p_insel.id)]["clinic"] == "Inselspital"
    assert by_id[str(p_bern.id)]["clinic"] == "Berner Reha Centrum"


def test_list_therapist_patients_includes_comment_summary(mongo_mock):
    """Rows carry the comment count and newest comment time for the overview's comments badge."""
    therapist = _make_therapist("th_comment_summary", ["Inselspital"])
    p_with = _make_patient("pat_comment_with", therapist, "Inselspital")
    p_without = _make_patient("pat_comment_without", therapist, "Inselspital")
    older = datetime(2026, 1, 1, 9, 0, tzinfo=dt_timezone.utc)
    newer = datetime(2026, 1, 2, 9, 0, tzinfo=dt_timezone.utc)
    p_with.comments = [
        PatientComment(text="newer", created_at=newer, commented_by="A"),
        PatientComment(text="older", created_at=older, commented_by="B"),
    ]
    p_with.save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    by_id = {row["_id"]: row for row in resp.json()}
    assert by_id[str(p_with.id)]["comment_count"] == 2
    assert datetime.fromisoformat(by_id[str(p_with.id)]["last_comment_at"]) == newer
    assert by_id[str(p_without.id)]["comment_count"] == 0
    assert by_id[str(p_without.id)]["last_comment_at"] is None


def test_patients_from_same_clinic_visible_across_therapists(mongo_mock):
    """Two therapists at the same clinic both see a patient registered there."""
    therapist_a = _make_therapist("th_a", ["Inselspital"])
    therapist_b = _make_therapist("th_b", ["Inselspital"])
    patient = _make_patient("shared_patient", therapist_a, "Inselspital")

    resp_a = client.get(
        f"/api/therapists/{therapist_a.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    resp_b = client.get(
        f"/api/therapists/{therapist_b.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert str(patient.id) in [row["_id"] for row in resp_a.json()]
    assert str(patient.id) in [row["_id"] for row in resp_b.json()]


# ---------------------------------------------------------------------------
# Wear time and sleep biomarker fields
# ---------------------------------------------------------------------------


def test_biomarker_includes_wear_time_fields():
    """Biomarker exposes wear_time_avg_min and wear_time_days_since."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    _utcnow = timezone.now().replace(tzinfo=None)
    FitbitData(
        user=user,
        date=_utcnow - timedelta(days=1),
        wear_time_minutes=720,
    ).save()
    FitbitData(
        user=user,
        date=_utcnow - timedelta(days=2),
        wear_time_minutes=480,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    bio = row["biomarker"]
    assert bio["wear_time_avg_min"] == pytest.approx(600.0, rel=1e-3)
    # worn 1 day ago → days_since = 1
    assert bio["wear_time_days_since"] == 1


def test_biomarker_wear_time_none_when_no_fitbit_data():
    """wear_time_avg_min and wear_time_days_since are None without FitbitData."""
    therapist, patient = create_therapist_with_patient()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    bio = row["biomarker"]
    assert bio["wear_time_avg_min"] is None
    assert bio["wear_time_days_since"] is None


def test_biomarker_fitbit_revoked_false_when_no_token(mongo_mock):
    """fitbit_revoked is False when the patient has no FitbitUserToken at all."""
    therapist, patient = create_therapist_with_patient()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["fitbit_revoked"] is False


def test_biomarker_fitbit_no_token_false_when_no_historical_data(mongo_mock):
    """fitbit_no_token is False when the patient has never synced Fitbit (no token AND no data)."""
    therapist, patient = create_therapist_with_patient()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["fitbit_no_token"] is False


def test_biomarker_fitbit_no_token_true_when_data_exists_but_no_token(mongo_mock):
    """fitbit_no_token is True when there is recent FitbitData but no token — patient needs to reconnect."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    FitbitData(
        user=user,
        date=timezone.now().replace(tzinfo=None) - timedelta(days=3),
        steps=5000,
        wear_time_minutes=600,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    bio = row["biomarker"]
    assert bio["fitbit_no_token"] is True
    assert bio["fitbit_revoked"] is False


def test_biomarker_fitbit_no_token_false_when_active_token_present(mongo_mock):
    """fitbit_no_token is False when the patient has a valid token (even with data)."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId
    FitbitUserToken(
        user=user,
        access_token="tok",
        refresh_token="ref",
        fitbit_user_id="fu",
        expires_at=timezone.now() + timedelta(days=7),
    ).save()
    FitbitData(
        user=user,
        date=timezone.now().replace(tzinfo=None) - timedelta(days=1),
        steps=3000,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["fitbit_no_token"] is False


def test_biomarker_fitbit_revoked_false_when_token_active(mongo_mock):
    """fitbit_revoked is False when the patient has a valid, non-revoked token."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId
    FitbitUserToken(
        user=user,
        access_token="tok",
        refresh_token="ref",
        fitbit_user_id="fu",
        expires_at=timezone.now() + timedelta(days=7),
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["fitbit_revoked"] is False


def test_biomarker_fitbit_revoked_true_when_token_revoked(mongo_mock):
    """fitbit_revoked is True when the patient's FitbitUserToken has is_revoked=True."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId
    FitbitUserToken(
        user=user,
        access_token="tok",
        refresh_token="ref",
        fitbit_user_id="fu",
        expires_at=timezone.now() - timedelta(days=1),
        is_revoked=True,
        revoked_at=timezone.now() - timedelta(days=7),
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["fitbit_revoked"] is True


def test_biomarker_gh_not_linked_when_google_account_not_linked(mongo_mock):
    therapist, patient = create_therapist_with_patient()
    GoogleHealthUserToken(
        user=patient.userId,
        access_token="tok",
        refresh_token="ref",
        expires_at=timezone.now() + timedelta(hours=1),
        sync_error="not_linked",
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["gh_not_linked"] is True
    assert row["biomarker"]["fitbit_revoked"] is False


def test_biomarker_gh_not_linked_false_for_revoked_google_token(mongo_mock):
    """A revoked token needs a reconnect first; "Disconnected" is the right advice then."""
    therapist, patient = create_therapist_with_patient()
    GoogleHealthUserToken(
        user=patient.userId,
        access_token="tok",
        refresh_token="ref",
        expires_at=timezone.now() + timedelta(hours=1),
        sync_error="not_linked",
        is_revoked=True,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["gh_not_linked"] is False
    assert row["biomarker"]["fitbit_revoked"] is True


def test_biomarker_uses_google_health_data_for_fitbit_labelled_patient(mongo_mock):
    """Merged wearable query surfaces GoogleHealthData even when wearable_device is 'fitbit'.

    This is the regression test for the overview 'no data' bug: previously the endpoint
    branched on wearable_device and queried only FitbitData for non-google_health patients,
    silently returning no data for patients whose records live in GoogleHealthData.
    """
    therapist, patient = create_therapist_with_patient()
    user = patient.userId
    patient.wearable_device = "fitbit"
    patient.save()

    _now = timezone.now().replace(tzinfo=None)
    GoogleHealthData(
        user=user,
        date=_now - timedelta(days=1),
        steps=8000,
        active_minutes=45,
        wear_time_minutes=600,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    bio = row["biomarker"]
    assert bio["wear_time_avg_min"] == pytest.approx(600.0, rel=1e-3)
    assert bio["wear_time_days_since"] == 1
    assert bio["steps_avg"] == pytest.approx(8000.0, rel=1e-3)
    assert bio["activity_min"] == pytest.approx(45.0, rel=1e-3)


def test_biomarker_includes_data_from_25_days_ago(mongo_mock):
    """Biomarker lookback is 30 days — FitbitData from 25 days ago must be included."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    _now = timezone.now().replace(tzinfo=None)
    FitbitData(
        user=user,
        date=_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=25),
        wear_time_minutes=600,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    bio = row["biomarker"]
    # Data from 25 days ago must be within the 30-day window
    assert bio["wear_time_avg_min"] == pytest.approx(600.0, rel=1e-3)
    assert bio["wear_time_days_since"] == 25


def test_biomarker_includes_data_from_exactly_lookback_boundary(mongo_mock):
    """Data stored at midnight on exactly LOOKBACK_DAYS ago must be included (midnight truncation fix)."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    _now = timezone.now().replace(tzinfo=None)
    boundary_midnight = _now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=30)
    FitbitData(
        user=user,
        date=boundary_midnight,
        wear_time_minutes=500,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    bio = row["biomarker"]
    # Boundary day must NOT be excluded due to time-of-day in the 'since' datetime
    assert bio["wear_time_avg_min"] == pytest.approx(500.0, rel=1e-3)


def test_biomarker_sleep_avg_h_uses_minutes_asleep():
    """sleep_avg_h is derived from minutes_asleep when available."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    # 8h in bed, only 7h (420 min) actually asleep
    FitbitData(
        user=user,
        date=datetime.now() - timedelta(days=1),
        sleep=SleepData(sleep_duration=28800000, minutes_asleep=420),
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    # sleep_avg_h must reflect actual sleep (7h), not time in bed (8h)
    assert row["biomarker"]["sleep_avg_h"] == pytest.approx(7.0, rel=1e-3)


def test_biomarker_sleep_falls_back_to_duration_when_no_minutes_asleep():
    """sleep_avg_h falls back to sleep_duration when minutes_asleep is absent."""
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    # No minutes_asleep set; only duration (7.5h = 27000000 ms)
    FitbitData(
        user=user,
        date=datetime.now() - timedelta(days=1),
        sleep=SleepData(sleep_duration=27000000),
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["biomarker"]["sleep_avg_h"] == pytest.approx(7.5, rel=1e-3)


def test_list_therapist_patients_exposes_thresholds_and_non_questionnaire_feedback():
    therapist, patient = create_therapist_with_patient()
    user = patient.userId

    patient.thresholds = PatientThresholds(
        steps_goal=12000,
        active_minutes_green=90,
        active_minutes_yellow=60,
        sleep_green_min=480,
        sleep_yellow_min=420,
    )
    patient.save()

    intervention = Intervention(
        external_id=f"ext-{ObjectId()}",
        language="en",
        title="Breathing",
        description="desc",
        content_type="Audio",
        patient_types=[],
    ).save()
    feedback_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey=f"rating_stars_{ObjectId()}",
        translations=[Translation(language="en", text="How did it go?")],
        possibleAnswers=[],
        answer_type="select",
    ).save()
    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=7),
        endDate=datetime.now() + timedelta(days=7),
        status="active",
        interventions=[InterventionAssignment(interventionId=intervention, dates=[datetime.now() - timedelta(days=1)])],
    ).save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=1),
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=feedback_question,
                answerKey=[
                    AnswerOption(key="4", translations=[Translation(language="en", text="4")]),
                    AnswerOption(key="5", translations=[Translation(language="en", text="5")]),
                ],
            )
        ],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=3),
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=feedback_question,
                answerKey=[AnswerOption(key="2", translations=[Translation(language="en", text="2")])],
            )
        ],
    ).save()

    GeneralFeedback(patient_id=patient, feedback_entries=[]).save()

    FitbitData(
        user=user,
        date=datetime.now() - timedelta(days=1),
        steps=7000,
        active_minutes=80,
        bp_sys=133,
        bp_dia=88,
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["thresholds"]["steps_goal"] == 12000
    assert row["thresholds"]["active_minutes_green"] == 90
    assert row["biomarker"]["bp_sys_avg"] == pytest.approx(133.0, rel=1e-3)
    assert row["biomarker"]["bp_dia_avg"] == pytest.approx(88.0, rel=1e-3)
    assert row["last_feedback_at"] is not None
    assert "intervention_feedback" in row
    assert row["intervention_feedback"]["answered_days_total"] >= 2
    assert row["intervention_feedback"]["recent_avg_score"] is not None
    assert row["intervention_feedback"]["last_answered_at"] is not None


def test_list_therapist_patients_skips_feedback_entry_with_deleted_question():
    therapist, patient = create_therapist_with_patient()

    intervention = Intervention(
        external_id=f"ext-{ObjectId()}",
        language="en",
        title="Breathing",
        description="desc",
        content_type="Audio",
        patient_types=[],
    ).save()
    live_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey=f"rating_stars_{ObjectId()}",
        translations=[Translation(language="en", text="How did it go?")],
        possibleAnswers=[],
        answer_type="select",
    ).save()
    stale_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey=f"rating_stars_{ObjectId()}",
        translations=[Translation(language="en", text="Old question")],
        possibleAnswers=[],
        answer_type="select",
    ).save()
    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=7),
        endDate=datetime.now() + timedelta(days=7),
        status="active",
        interventions=[InterventionAssignment(interventionId=intervention, dates=[datetime.now() - timedelta(days=1)])],
    ).save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=1),
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=stale_question,
                answerKey=[AnswerOption(key="5", translations=[Translation(language="en", text="5")])],
            )
        ],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=2),
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=live_question,
                answerKey=[AnswerOption(key="4", translations=[Translation(language="en", text="4")])],
            )
        ],
    ).save()

    # A re-seed of feedback questions deletes and recreates them by key, leaving
    # old logs holding a dangling questionId reference.
    FeedbackQuestion.objects(id=stale_question.id).delete()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    # The dangling entry must be skipped, not blow up the whole summary.
    assert row["intervention_feedback"]["recent_avg_score"] == pytest.approx(4.0, rel=1e-3)


def test_list_therapist_patients_excludes_out_of_range_numeric_answer_key():
    """
    Regression: a FeedbackEntry on a rating_stars_* question with a numeric but
    out-of-range answerKey (e.g. a malformed/direct API submission, not the 1-5
    star widget) must not feed recent_avg_score / the traffic-light logic.
    """
    therapist, patient = create_therapist_with_patient()

    intervention = Intervention(
        external_id=f"ext-{ObjectId()}",
        language="en",
        title="Breathing",
        description="desc",
        content_type="Audio",
        patient_types=[],
    ).save()
    star_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey=f"rating_stars_{ObjectId()}",
        translations=[Translation(language="en", text="How did it go?")],
        possibleAnswers=[],
        answer_type="select",
    ).save()
    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=7),
        endDate=datetime.now() + timedelta(days=7),
        status="active",
        interventions=[InterventionAssignment(interventionId=intervention, dates=[datetime.now() - timedelta(days=1)])],
    ).save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.now() - timedelta(days=1),
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="4", translations=[Translation(language="en", text="4")])],
            ),
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="99999999999999", translations=[Translation(language="en", text="x")])],
            ),
        ],
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )

    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["intervention_feedback"]["recent_avg_score"] == pytest.approx(
        4.0, rel=1e-3
    ), "Out-of-range answerKey leaked into recent_avg_score"


# ---------------------------------------------------------------------------
# Project-based access filtering
# ---------------------------------------------------------------------------


def _make_therapist_with_projects(username, clinics, projects):
    u = User(
        username=username,
        email=f"{username}@example.com",
        phone="000",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    return Therapist(
        userId=u,
        name="T",
        first_name="F",
        specializations=["Cardiology"],
        clinics=clinics,
        projects=projects,
    ).save()


def _make_patient_with_project(username, therapist, clinic, project):
    u = User(
        username=username,
        email=f"{username}@example.com",
        phone="000",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    return Patient(
        userId=u,
        patient_code=f"PAT-{str(ObjectId())[-6:]}",
        name="Doe",
        first_name=username,
        age="30",
        therapist=therapist,
        clinic=clinic,
        project=project,
        sex="Male",
        diagnosis=["Stroke"],
        function=["Cardiology"],
        level_of_education="High School",
        professional_status="Employed Full-Time",
        marital_status="Single",
        lifestyle=[],
        personal_goals=[],
    ).save()


def test_project_filter_hides_other_project_patients():
    """Therapist in COPAIN@Inselspital must NOT see COMPASS@Inselspital patients."""
    therapist = _make_therapist_with_projects("th_copain", ["Inselspital"], ["COPAIN"])
    copain_pt = _make_patient_with_project("pt_copain", therapist, "Inselspital", "COPAIN")
    _make_patient_with_project("pt_compass", therapist, "Inselspital", "COMPASS")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    ids = [r["_id"] for r in resp.json()]
    assert str(copain_pt.id) in ids, "COPAIN patient should be visible"
    assert not any(
        r.get("username") == "pt_compass" for r in resp.json()
    ), "COMPASS patient must not be visible to a COPAIN-only therapist"


def test_project_filter_shows_all_assigned_projects():
    """Therapist with COPAIN+COMPASS@Inselspital sees patients from both projects."""
    therapist = _make_therapist_with_projects("th_both", ["Inselspital"], ["COPAIN", "COMPASS"])
    copain_pt = _make_patient_with_project("pt_copain2", therapist, "Inselspital", "COPAIN")
    compass_pt = _make_patient_with_project("pt_compass2", therapist, "Inselspital", "COMPASS")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    ids = [r["_id"] for r in resp.json()]
    assert str(copain_pt.id) in ids
    assert str(compass_pt.id) in ids


def test_project_filter_respects_clinic_boundary():
    """Therapist at Inselspital/COPAIN must NOT see Berner Reha/COPAIN patients."""
    therapist = _make_therapist_with_projects("th_insel", ["Inselspital"], ["COPAIN"])
    insel_pt = _make_patient_with_project("pt_insel", therapist, "Inselspital", "COPAIN")
    _make_patient_with_project("pt_brc", therapist, "Berner Reha Centrum", "COPAIN")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    ids = [r["_id"] for r in resp.json()]
    assert str(insel_pt.id) in ids
    assert not any(
        r.get("username") == "pt_brc" for r in resp.json()
    ), "Patient at a different clinic must not be visible"


def test_no_projects_assigned_falls_back_to_clinic_filter():
    """Therapist with projects=[] (legacy) still sees all patients at their clinic."""
    therapist = _make_therapist_with_projects("th_legacy", ["Inselspital"], [])
    pt = _make_patient_with_project("pt_legacy", therapist, "Inselspital", "COPAIN")

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    ids = [r["_id"] for r in resp.json()]
    assert str(pt.id) in ids, "Legacy therapist (no projects) should see clinic patients"


# ---------------------------------------------------------------------------
# Adherence rate via the full patient-list endpoint (regression for #481)
# ---------------------------------------------------------------------------
#
# Root cause of #481: _adherence used `since = now - timedelta(days=7)` (exact
# UTC moment) as the window start.  Sessions scheduled early on the boundary
# day (e.g. 08:00 UTC = 10:00 Zurich) and their logs (stored as naive-local →
# treated as UTC, so also 10:00 UTC) both fell *before* `since` when `since`
# was later in the day, so denom_7 > 0 but comp_7 = 0 → adh_7 = 0 %.
# Fix: snap `since` to local midnight of (today − lookback_days).
#


def test_adherence_boundary_day_session_is_counted():
    """
    A session scheduled on the boundary day (day-7) at a time that is before the
    exact 'now - 7 days' UTC moment must still be counted.

    Old behaviour: `since = now - timedelta(days=7)`.  A session at, e.g., 01:00
    on day-7 would have been excluded when `now` was 14:00, because
    01:00 on day-7 < 14:00 on day-7.

    New behaviour: `since` is snapped to local midnight of day-7, so any session
    on that calendar day is included.  We simulate this by placing the date 6 days
    and 23 hours ago (which is 1 hour into the boundary day, but would be before
    the exact now-7d moment).
    """
    therapist, patient = create_therapist_with_patient()
    intervention = Intervention(
        external_id=f"e-{ObjectId()}",
        language="en",
        title="Morning Exercise",
        description="Early session",
        content_type="Video",
    ).save()

    now = timezone.now()
    # 6 days and 23 hours ago: this is on the 7th-ago calendar day but BEFORE
    # the exact `now - timedelta(days=7)` moment (which is 7 * 24 h ago).
    # With the old approach this would be EXCLUDED from the 7d window.
    # With the fix (since = midnight of day-7) it must be INCLUDED.
    early_boundary = now - timedelta(days=6, hours=23)
    # _adherence() reads plan dates as naive-UTC and log dates as naive-local, so derive each from the same instant.
    early_boundary_plan = early_boundary.astimezone(dt_timezone.utc).replace(tzinfo=None)
    early_boundary_log = early_boundary.astimezone(timezone.get_current_timezone()).replace(tzinfo=None)

    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=now - timedelta(days=10),
        endDate=now + timedelta(days=10),
        status="active",
        interventions=[
            InterventionAssignment(
                interventionId=intervention,
                dates=[early_boundary_plan],
            )
        ],
    ).save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=early_boundary_log,
        status=["completed"],
    ).save()

    adh_7, adh_total = _adherence(patient)
    assert adh_7 == 100, f"Session within the boundary calendar day must be counted; got adh_7={adh_7}"


def test_adherence_rate_via_endpoint_one_of_three():
    """
    Regression for #481: patient with 1/3 completed sessions must show ~33%
    through the full patient-list endpoint (which loads patients with
    .only().no_dereference() and then calls _adherence).
    """
    therapist, patient = create_therapist_with_patient()
    intervention = Intervention(
        external_id=f"e-{ObjectId()}",
        language="en",
        title="Exercise",
        description="Exercise",
        content_type="Video",
    ).save()

    now = timezone.now()
    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=now - timedelta(days=10),
        endDate=now + timedelta(days=10),
        status="active",
        interventions=[
            InterventionAssignment(
                interventionId=intervention,
                dates=[
                    now - timedelta(days=1),
                    now - timedelta(days=3),
                    now - timedelta(days=5),
                ],
            )
        ],
    ).save()

    # Only 1 of the 3 sessions completed
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        # Log dates are naive local time, as mark_intervention_completed stores them.
        date=timezone.localtime(now - timedelta(days=1)).replace(tzinfo=None),
        status=["completed"],
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["adherence_rate"] == 33, f"Expected 33% adherence (1/3 completed) but got {row['adherence_rate']}"


def test_adherence_rate_via_endpoint_none_when_no_schedule_no_logs():
    """Patient with no plan and no logs must return null adherence_rate."""
    therapist, patient = create_therapist_with_patient()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["adherence_rate"] is None


def test_adherence_rate_via_endpoint_zero_when_scheduled_but_not_done():
    """Patient with 3 scheduled sessions and 0 completions must show 0%."""
    therapist, patient = create_therapist_with_patient()
    intervention = Intervention(
        external_id=f"e-{ObjectId()}",
        language="en",
        title="Exercise",
        description="Exercise",
        content_type="Video",
    ).save()

    now = timezone.now()
    RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=now - timedelta(days=10),
        endDate=now + timedelta(days=10),
        status="active",
        interventions=[
            InterventionAssignment(
                interventionId=intervention,
                dates=[
                    now - timedelta(days=1),
                    now - timedelta(days=3),
                    now - timedelta(days=5),
                ],
            )
        ],
    ).save()

    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/patients/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["_id"] == str(patient.id))
    assert row["adherence_rate"] == 0

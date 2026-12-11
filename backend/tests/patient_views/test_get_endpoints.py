"""
Patient GET-endpoint tests
===========================

Endpoints covered
-----------------
``GET /api/patients/rehabilitation-plan/patient/<patient_id>/``  → ``get_patient_plan``
``GET /api/patients/rehabilitation-plan/therapist/<patient_id>/`` → ``get_patient_plan_for_therapist``
``GET /api/patients/get-questions/<type>/<patient_id>/``          → ``get_feedback_questions``
``GET /api/patients/get-questions/<type>/<patient_id>/<iid>/``    → ``get_feedback_questions`` (with intervention)

Coverage goals
--------------
Happy-path
  * Retrieving the patient plan (with plan, without plan).
  * Retrieving the therapist view of a patient's plan.
  * Fetching feedback questions for 'Intervention' and 'Healthstatus' types.
  * Fetching questions with the optional ``intervention_id`` path segment.

Resource not found (404)
  * Unknown patient ObjectId for all three endpoints.

Input validation (400)
  * Unsupported ``questionaire_type`` string → 400.
  * Malformed ``patient_id`` (non-ObjectId) → 400.

HTTP method enforcement (405)
  * Each endpoint refuses POST requests.

Test setup
----------
The ``mongo_mock`` autouse fixture provides a fresh in-memory MongoDB for
every test.  ``setup_basic_plan(with_plan=True|False)`` creates the full
User → Therapist → Patient → optional RehabilitationPlan chain.
"""

from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from unittest.mock import patch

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
    GoogleHealthData,
    HealthQuestionnaire,
    HeartRateZone,
    Intervention,
    InterventionAssignment,
    LibraryInterventionLogs,
    Logs,
    Patient,
    PatientICFRating,
    PatientInterventionLogs,
    PatientVitals,
    QuestionnaireAssignment,
    RehabilitationPlan,
    SleepData,
    Therapist,
    Translation,
    User,
)

client = Client()


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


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


def setup_basic_plan(with_plan=True):
    """
    Create User → Therapist → Patient and optionally a RehabilitationPlan.

    Returns ``(patient, therapist, intervention, plan)``; ``plan`` is ``None``
    when ``with_plan=False``.
    """
    therapist_user = User(
        username="t1",
        email="t1@example.com",
        phone="123",
        createdAt=datetime.now(),
        isActive=True,
    )
    therapist_user.save()
    therapist = Therapist(
        userId=therapist_user,
        name="Doe",
        first_name="John",
        specializations=["Cardiology"],
        clinics=["Inselspital"],
    )
    therapist.save()

    patient_user = User(
        username="p1",
        email="p1@example.com",
        phone="456",
        createdAt=datetime.now(),
        isActive=True,
    )
    patient_user.save()
    patient = Patient(
        userId=patient_user,
        patient_code="PAT001",
        name="Patient",
        first_name="One",
        age="30",
        therapist=therapist,
        sex="Male",
        diagnosis=["Stroke"],
        function=["Cardiology"],
        level_of_education="High School",
        professional_status="Employed Full-Time",
        marital_status="Single",
        lifestyle=["Moderate Exercise"],
        personal_goals=["Improved Mobility"],
        reha_end_date=datetime.now() + timedelta(days=30),
    )
    patient.save()

    intervention = Intervention(
        title="Stretching",
        description="desc",
        content_type="Video",
        external_id="TEST-EXT-001",
        language="en",
    )
    intervention.save()

    plan = None
    if with_plan:
        assignment = InterventionAssignment(
            interventionId=intervention,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=i) for i in range(3)],
        )
        plan = RehabilitationPlan(
            patientId=patient,
            therapistId=therapist,
            startDate=datetime.now(),
            endDate=datetime.now() + timedelta(days=30),
            status="active",
            interventions=[assignment],
        )
        plan.save()

    return patient, therapist, intervention, plan


def _patient_rating(body, item):
    """The patient's rating for a plan item, looked up in patient_ratings by external_id, else _id."""
    ref = item.get("external_id") or item["_id"]
    return next(
        (r for r in body["patient_ratings"] if (r["external_id"] or r["_id"]) == ref),
        {"ratingCount": 0, "averageRating": 0},
    )


# ===========================================================================
# get_patient_plan  —  GET /api/patients/rehabilitation-plan/patient/<id>/
# ===========================================================================


def test_get_patient_plan_success(mongo_mock):
    """
    GET for an existing patient with an active plan returns 200 with a
    JSON body (list or dict).
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    assert isinstance(resp.json(), list) or isinstance(resp.json(), dict)


def test_get_patient_plan_patient_not_found(mongo_mock):
    """
    GET with an unknown patient ObjectId returns 404 with 'Patient not found'.
    """
    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{ObjectId()}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404
    assert "Patient not found" in resp.content.decode()


def test_get_patient_plan_post_method_not_allowed(mongo_mock):
    """
    POST to the patient-plan endpoint returns 405.  Only GET is accepted.
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.post(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        data="{}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


def test_get_patient_plan_skips_dangling_intervention_reference(mongo_mock):
    """
    Regression: an InterventionAssignment whose referenced Intervention
    document was deleted (dangling ReferenceField) must be skipped, not crash
    the whole patient-facing plan view with an uncaught DoesNotExist on
    dereference.
    """
    patient, _, intervention, plan = setup_basic_plan()

    dangling_intervention = Intervention(
        title="Deleted later",
        description="desc",
        content_type="Video",
        external_id="TEST-EXT-DANGLING",
        language="en",
    ).save()
    plan.interventions.append(
        InterventionAssignment(
            interventionId=dangling_intervention,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=i) for i in range(3)],
        )
    )
    plan.save()
    dangling_intervention.delete()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    ext_ids = {iv.get("intervention", {}).get("external_id") for iv in body}
    assert intervention.external_id in ext_ids
    assert "TEST-EXT-DANGLING" not in ext_ids


# ===========================================================================
# get_patient_plan_for_therapist
# — GET /api/patients/rehabilitation-plan/therapist/<patient_id>/
# ===========================================================================


def test_get_patient_plan_for_therapist_success(mongo_mock):
    """
    GET for a patient (identified by Patient ObjectId) with an active plan
    returns 200 with an ``interventions`` key or a success body.  Therapists
    use this view to see adherence-annotated intervention lists.
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert "interventions" in body or "message" in body


def test_get_patient_plan_for_therapist_skips_dangling_intervention_reference(mongo_mock):
    """
    Regression: an InterventionAssignment whose referenced Intervention
    document was deleted (dangling ReferenceField) must be skipped, not crash
    the whole therapist plan view with an uncaught DoesNotExist on dereference.
    """
    patient, _, intervention, plan = setup_basic_plan()

    dangling_intervention = Intervention(
        title="Deleted later",
        description="desc",
        content_type="Video",
        external_id="TEST-EXT-DANGLING",
        language="en",
    ).save()
    plan.interventions.append(
        InterventionAssignment(
            interventionId=dangling_intervention,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=i) for i in range(3)],
        )
    )
    plan.save()
    dangling_intervention.delete()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    ext_ids = {iv.get("external_id") for iv in body.get("interventions", [])}
    assert intervention.external_id in ext_ids
    assert "TEST-EXT-DANGLING" not in ext_ids


def test_get_patient_plan_for_therapist_patient_not_found(mongo_mock):
    """
    GET with an unknown Patient ObjectId returns 404 with 'Patient not found'.
    """
    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{ObjectId()}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404
    assert "Patient not found" in resp.content.decode()


def test_get_patient_plan_for_therapist_no_plan(mongo_mock):
    """
    GET for a patient who has no RehabilitationPlan returns 200 with a
    'No rehabilitation plan found' message.  The therapist view must not
    crash for new patients who have not yet been assigned a plan.
    """
    patient, _, _, _ = setup_basic_plan(with_plan=False)
    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    assert "No rehabilitation plan found" in resp.content.decode()


def test_therapist_plan_includes_rating_count(mongo_mock):
    """
    patient_ratings must expose each intervention's ``ratingCount`` (the number of star
    ratings the ``averageRating`` was computed from) alongside the average,
    so the frontend can display "4.5 (3 ratings)" instead of a bare average.
    """
    patient, therapist, intervention, plan = setup_basic_plan()
    assignment = plan.interventions[0]

    question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=str(i))]) for i in range(1, 6)
        ],
        answer_type="select",
    )
    question.save()

    for i, day in enumerate(assignment.dates):
        # Mirror mark_intervention_completed's naive-local storage convention, not the raw assignment date.
        log_date = timezone.localtime(timezone.make_aware(day, dt_timezone.utc)).replace(tzinfo=None)
        PatientInterventionLogs(
            userId=patient,
            interventionId=intervention,
            rehabilitationPlanId=plan,
            date=log_date,
            status=["completed"],
            feedback=[
                FeedbackEntry(
                    questionId=question,
                    answerKey=[
                        AnswerOption(
                            key=str(4 if i < 2 else 2),
                            translations=[Translation(language="en", text="x")],
                        )
                    ],
                )
            ],
        ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    entry = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention.id))
    assert _patient_rating(body, entry)["ratingCount"] == 3
    assert _patient_rating(body, entry)["averageRating"] == round((4 + 4 + 2) / 3, 1)


def test_therapist_plan_counts_a_shared_day_log_rating_once(mongo_mock):
    """Two sessions planned on one day share that day's log; its rating counts once, not per session."""
    patient, therapist, intervention, plan = setup_basic_plan()
    assignment = plan.interventions[0]
    morning = timezone.make_aware(datetime(2026, 9, 17, 8, 0)).astimezone(dt_timezone.utc).replace(tzinfo=None)
    assignment.dates = [morning, morning + timedelta(hours=4), morning + timedelta(days=1)]
    plan.save()

    question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_shared_day",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=str(i))]) for i in range(1, 6)
        ],
        answer_type="select",
    )
    question.save()

    for day, stars in ((datetime(2026, 9, 17, 9, 0), 2), (datetime(2026, 9, 18, 9, 0), 5)):
        PatientInterventionLogs(
            userId=patient,
            interventionId=intervention,
            rehabilitationPlanId=plan,
            date=day,
            status=["completed"],
            feedback=[
                FeedbackEntry(
                    questionId=question,
                    answerKey=[AnswerOption(key=str(stars), translations=[Translation(language="en", text="x")])],
                )
            ],
        ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    entry = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention.id))
    assert _patient_rating(body, entry)["ratingCount"] == 2
    assert _patient_rating(body, entry)["averageRating"] == 3.5
    # Both sessions on the shared day still show its feedback.
    assert [len(d["feedback"]) for d in entry["dates"]] == [1, 1, 1]


def test_therapist_plan_rating_count_excludes_non_star_feedback(mongo_mock):
    """
    Regression: only ``rating_stars_*`` questions must feed the patient's
    ratingCount / averageRating. A non-star question with a numeric-looking answer key
    (e.g. a difficulty scale) must not be counted as a rating.
    """
    patient, therapist, intervention, plan = setup_basic_plan()
    assignment = plan.interventions[0]

    star_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=str(i))]) for i in range(1, 6)
        ],
        answer_type="select",
    )
    star_question.save()

    difficulty_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="difficulty_scale",
        translations=[Translation(language="en", text="How difficult?")],
        possibleAnswers=[AnswerOption(key="3", translations=[Translation(language="en", text="Medium")])],
        answer_type="select",
    )
    difficulty_question.save()

    day = assignment.dates[0]
    log_date = timezone.localtime(timezone.make_aware(day, dt_timezone.utc)).replace(tzinfo=None)
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=log_date,
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="5", translations=[Translation(language="en", text="x")])],
            ),
            FeedbackEntry(
                questionId=difficulty_question,
                answerKey=[AnswerOption(key="3", translations=[Translation(language="en", text="x")])],
            ),
        ],
    ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    entry = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention.id))
    assert (
        _patient_rating(body, entry)["ratingCount"] == 1
    ), f"Expected only the star rating to count, got {_patient_rating(body, entry)['ratingCount']}"
    assert (
        _patient_rating(body, entry)["averageRating"] == 5.0
    ), f"Difficulty answer leaked into averageRating: {_patient_rating(body, entry)['averageRating']}"


def test_therapist_plan_rating_count_excludes_out_of_range_numeric_answer_key(mongo_mock):
    """
    Regression: a FeedbackEntry on a rating_stars_* question with a numeric but
    out-of-range answerKey (e.g. a malformed/direct API submission, not the 1-5
    star widget) must be excluded from the patient's ratingCount/averageRating, not counted.
    """
    patient, therapist, intervention, plan = setup_basic_plan()
    assignment = plan.interventions[0]

    star_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=str(i))]) for i in range(1, 6)
        ],
        answer_type="select",
    )
    star_question.save()

    day = assignment.dates[0]
    log_date = timezone.localtime(timezone.make_aware(day, dt_timezone.utc)).replace(tzinfo=None)
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=log_date,
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="5", translations=[Translation(language="en", text="x")])],
            ),
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="99999999999999", translations=[Translation(language="en", text="x")])],
            ),
        ],
    ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    entry = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention.id))
    assert (
        _patient_rating(body, entry)["ratingCount"] == 1
    ), f"Out-of-range answerKey counted as a rating: {_patient_rating(body, entry)['ratingCount']}"
    assert (
        _patient_rating(body, entry)["averageRating"] == 5.0
    ), f"Out-of-range answerKey diluted averageRating: {_patient_rating(body, entry)['averageRating']}"


def test_get_patient_plan_for_therapist_skips_feedback_entry_with_deleted_question(mongo_mock):
    """
    Regression: a FeedbackEntry whose questionId was deleted (e.g. a reseed
    that deletes and recreates rating_stars_* questions by key) must be
    skipped, not crash the whole therapist plan view with an uncaught
    DoesNotExist on dereference.
    """
    patient, therapist, intervention, plan = setup_basic_plan()
    assignment = plan.interventions[0]

    live_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=str(i))]) for i in range(1, 6)
        ],
        answer_type="select",
    )
    live_question.save()

    stale_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_old",
        translations=[Translation(language="en", text="Old question")],
        possibleAnswers=[],
        answer_type="select",
    )
    stale_question.save()

    day0, day1 = assignment.dates[0], assignment.dates[1]
    stale_log_date = timezone.localtime(timezone.make_aware(day0, dt_timezone.utc)).replace(tzinfo=None)
    live_log_date = timezone.localtime(timezone.make_aware(day1, dt_timezone.utc)).replace(tzinfo=None)
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=stale_log_date,
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=stale_question,
                answerKey=[AnswerOption(key="5", translations=[Translation(language="en", text="x")])],
            )
        ],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=live_log_date,
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=live_question,
                answerKey=[AnswerOption(key="4", translations=[Translation(language="en", text="x")])],
            )
        ],
    ).save()

    # A re-seed of feedback questions deletes and recreates them by key, leaving
    # old logs holding a dangling questionId reference.
    FeedbackQuestion.objects(id=stale_question.id).delete()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    entry = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention.id))
    # The dangling entry must be skipped, not blow up the whole plan view.
    assert _patient_rating(body, entry)["ratingCount"] == 1
    assert _patient_rating(body, entry)["averageRating"] == 4.0
    all_feedback = [fb for d in entry["dates"] for fb in d["feedback"]]
    assert len(all_feedback) == 1
    assert all_feedback[0]["question"]["id"] == str(live_question.id)


def test_get_patient_plan_for_therapist_multiple_interventions_ratings_stay_separate(mongo_mock):
    """
    Regression: feedback/ratings for one intervention in a plan must not leak
    into another when the therapist plan view batches its log and
    FeedbackQuestion lookups across the whole plan instead of per intervention.
    """
    patient, therapist, intervention_a, plan = setup_basic_plan()

    intervention_b = Intervention(
        title="Balance",
        description="desc",
        content_type="Video",
        external_id="TEST-EXT-002",
        language="en",
    )
    intervention_b.save()
    plan.interventions.append(
        InterventionAssignment(
            interventionId=intervention_b,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=i) for i in range(3)],
        )
    )
    plan.save()

    star_question = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=str(i))]) for i in range(1, 6)
        ],
        answer_type="select",
    )
    star_question.save()

    day_a = plan.interventions[0].dates[0]
    log_date_a = timezone.localtime(timezone.make_aware(day_a, dt_timezone.utc)).replace(tzinfo=None)
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention_a,
        rehabilitationPlanId=plan,
        date=log_date_a,
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="5", translations=[Translation(language="en", text="x")])],
            )
        ],
    ).save()

    day_b = plan.interventions[1].dates[0]
    log_date_b = timezone.localtime(timezone.make_aware(day_b, dt_timezone.utc)).replace(tzinfo=None)
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention_b,
        rehabilitationPlanId=plan,
        date=log_date_b,
        status=["completed"],
        feedback=[
            FeedbackEntry(
                questionId=star_question,
                answerKey=[AnswerOption(key="2", translations=[Translation(language="en", text="x")])],
            )
        ],
    ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()

    entry_a = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention_a.id))
    entry_b = next(iv for iv in body["interventions"] if iv["_id"] == str(intervention_b.id))

    assert _patient_rating(body, entry_a)["ratingCount"] == 1
    assert _patient_rating(body, entry_a)["averageRating"] == 5.0
    assert _patient_rating(body, entry_b)["ratingCount"] == 1
    assert _patient_rating(body, entry_b)["averageRating"] == 2.0

    feedback_a = [fb for d in entry_a["dates"] for fb in d["feedback"]]
    feedback_b = [fb for d in entry_b["dates"] for fb in d["feedback"]]
    assert len(feedback_a) == 1 and feedback_a[0]["answer"][0]["key"] == "5"
    assert len(feedback_b) == 1 and feedback_b[0]["answer"][0]["key"] == "2"


def test_get_patient_plan_for_therapist_post_method_not_allowed(mongo_mock):
    """
    POST to the therapist-plan endpoint returns 405.  Only GET is accepted.
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.post(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        data="{}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


def test_therapist_plan_completed_date_uses_log_created_at(mongo_mock):
    """
    For a completed session the ``datetime`` in the response must be the log's
    ``createdAt`` (the actual submission time), not the scheduled date.

    Bug #306: the endpoint always returned the scheduled time (e.g. 06:00 AM)
    so the therapist could never see when the patient actually completed the
    intervention.
    """
    patient, therapist, intervention, plan = setup_basic_plan()

    scheduled_dt = datetime(2026, 5, 13, 6, 0, 0)  # 06:00 — scheduled time
    plan.interventions[0].dates = [scheduled_dt]
    plan.save()

    # Simulate patient completing the session at a later time.
    actual_completion_time = datetime(2026, 5, 13, 10, 6, 36)
    log = PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=scheduled_dt,
        status=["completed"],
        feedback=[],
        comments="",
    )
    log.createdAt = actual_completion_time
    log.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    dates = body["interventions"][0]["dates"]
    assert len(dates) == 1
    assert dates[0]["status"] == "completed"
    # datetime must reflect actual completion time, not scheduled 06:00
    assert "10:06" in dates[0]["datetime"] or "10-06" in dates[0]["datetime"]
    assert dates[0]["planned_datetime"] == scheduled_dt.replace(tzinfo=dt_timezone.utc).isoformat()


def test_therapist_plan_upcoming_date_uses_scheduled_time(mongo_mock):
    """
    For sessions without a completion log the ``datetime`` stays as the
    scheduled time from the assignment.
    """
    patient, therapist, intervention, plan = setup_basic_plan()

    future_dt = datetime.now() + timedelta(days=5)
    future_dt = future_dt.replace(hour=8, minute=0, second=0, microsecond=0)
    plan.interventions[0].dates = [future_dt]
    plan.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    dates = body["interventions"][0]["dates"]
    assert len(dates) == 1
    assert dates[0]["status"] == "upcoming"
    assert "08:00" in dates[0]["datetime"]
    assert "planned_datetime" not in dates[0]


def _local_noon_utc(days_offset):
    """Local noon N days from today as naive UTC, the way assignment dates come back from Mongo."""
    day = timezone.localdate() + timedelta(days=days_offset)
    noon = timezone.make_aware(datetime.combine(day, datetime.min.time()).replace(hour=12))
    return noon.astimezone(dt_timezone.utc).replace(tzinfo=None), day


def _log_view(patient, ref, day=None, timestamp=None):
    Logs(
        userId=patient.userId,
        action="INTERVENTION_VIEW",
        actor_role="Patient",
        patient=patient,
        details=f"intervention_id={ref} date={day.isoformat() if day else ''} seconds=12",
        **({"timestamp": timestamp} if timestamp else {}),
    ).save()


def test_therapist_plan_marks_opened_but_not_completed_sessions_as_accessed(mongo_mock):
    """
    A session the patient opened but did not mark complete shows as ``accessed``; completion still wins,
    and an unopened past session stays ``missed``. The view log may name the intervention by external_id.
    """
    patient, _, intervention, plan = setup_basic_plan()
    (opened_dt, opened_day), (missed_dt, _), (done_dt, done_day) = (_local_noon_utc(d) for d in (-3, -2, -1))
    plan.interventions[0].dates = [opened_dt, missed_dt, done_dt]
    plan.save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.combine(done_day, datetime.min.time()),
        status=["completed"],
    ).save()
    _log_view(patient, intervention.external_id, opened_day)
    _log_view(patient, str(intervention.id), done_day)

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    entry = resp.json()["interventions"][0]
    assert [d["status"] for d in entry["dates"]] == ["accessed", "missed", "completed"]
    assert entry["currentTotalCount"] == 3
    assert entry["completedCount"] == 1


def _log_reschedule(patient, ext_id, from_dt, to_dt, timestamp):
    Logs(
        userId=patient.userId,
        action="INTERVENTION_RESCHEDULE",
        actor_role="Patient",
        patient=patient,
        timestamp=timestamp,
        details=f"from={from_dt.isoformat()}+00:00 to={to_dt.isoformat()}+00:00 intervention_id={ext_id} intervention=x",
    ).save()


def test_therapist_plan_carries_accessed_through_a_reschedule(mongo_mock):
    """
    Opening a session and then moving it keeps it ``accessed`` on its new day, across a chain of moves and when
    the view log lands just after the move (the detail page logs on close). A view long after the move doesn't count.
    """
    patient, _, intervention, plan = setup_basic_plan()
    (a_dt, a_day), (b_dt, _), (c_dt, _), (d_dt, d_day), (e_dt, _) = (_local_noon_utc(d) for d in (1, 2, 3, 4, 5))
    plan.interventions[0].dates = [c_dt, e_dt]
    plan.startDate = datetime.utcnow() - timedelta(days=7)
    plan.save()
    moved_at = datetime.utcnow() - timedelta(days=1)

    # Opened on A, moved A -> B -> C: C stays accessed.
    _log_view(patient, str(intervention.id), a_day, timestamp=moved_at - timedelta(hours=1))
    _log_reschedule(patient, intervention.external_id, a_dt, b_dt, moved_at)
    _log_reschedule(patient, intervention.external_id, b_dt, c_dt, moved_at + timedelta(hours=1))
    # Moved D -> E, opened on D only a day later: E isn't carried.
    _log_reschedule(patient, intervention.external_id, d_dt, e_dt, moved_at)
    _log_view(patient, str(intervention.id), d_day, timestamp=moved_at + timedelta(days=1))

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert [d["status"] for d in resp.json()["interventions"][0]["dates"]] == ["accessed", "upcoming"]


def test_therapist_plan_does_not_leave_the_vacated_day_accessed_after_a_reschedule(mongo_mock):
    """The view moves with the session: a session later placed on the old day hasn't been opened."""
    patient, _, intervention, plan = setup_basic_plan()
    (a_dt, a_day), (b_dt, _) = _local_noon_utc(1), _local_noon_utc(2)
    plan.interventions[0].dates = [a_dt, b_dt]
    plan.startDate = datetime.utcnow() - timedelta(days=7)
    plan.save()
    moved_at = datetime.utcnow()
    _log_view(patient, str(intervention.id), a_day, timestamp=moved_at - timedelta(minutes=5))
    _log_reschedule(patient, intervention.external_id, a_dt, b_dt, moved_at)

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert [d["status"] for d in resp.json()["interventions"][0]["dates"]] == ["upcoming", "accessed"]


def test_therapist_plan_shows_where_a_patient_moved_a_session_from(mongo_mock):
    """
    A session the patient moved carries the day it was planned on, followed back through a chain of moves.
    A therapist's move, a move back to the original day and an unmoved session carry nothing.
    """
    patient, _, intervention, plan = setup_basic_plan()
    days = [_local_noon_utc(d) for d in range(1, 9)]
    (a_dt, a_day), (b_dt, _), (c_dt, _), (d_dt, _), (e_dt, _), (f_dt, _), (g_dt, _), (h_dt, _) = days
    plan.interventions[0].dates = [c_dt, e_dt, f_dt, h_dt]
    plan.startDate = datetime.utcnow() - timedelta(days=7)
    plan.save()
    at = datetime.utcnow() - timedelta(days=1)
    ext = intervention.external_id

    _log_reschedule(patient, ext, a_dt, b_dt, at)
    _log_reschedule(patient, ext, b_dt, c_dt, at + timedelta(hours=1))
    Logs(
        userId=patient.userId,
        action="INTERVENTION_RESCHEDULE",
        actor_role="Therapist",
        patient=patient,
        timestamp=at,
        details=f"from={d_dt.isoformat()}+00:00 to={e_dt.isoformat()}+00:00 intervention_id={ext} intervention=x",
    ).save()
    _log_reschedule(patient, ext, f_dt, g_dt, at)
    _log_reschedule(patient, ext, g_dt, f_dt, at + timedelta(hours=1))

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert [d.get("moved_from") for d in resp.json()["interventions"][0]["dates"]] == [
        a_day.isoformat(),
        None,
        None,
        None,
    ]


def test_therapist_plan_drops_a_patient_move_the_therapist_moved_on(mongo_mock):
    """A therapist moving a patient-moved session re-plans it: its new day is the planned one."""
    patient, _, intervention, plan = setup_basic_plan()
    (a_dt, _), (b_dt, _), (c_dt, _) = (_local_noon_utc(d) for d in (1, 2, 3))
    plan.interventions[0].dates = [c_dt]
    plan.startDate = datetime.utcnow() - timedelta(days=7)
    plan.save()
    at = datetime.utcnow() - timedelta(days=1)
    _log_reschedule(patient, intervention.external_id, a_dt, b_dt, at)
    Logs(
        userId=patient.userId,
        action="INTERVENTION_RESCHEDULE",
        actor_role="Therapist",
        patient=patient,
        timestamp=at + timedelta(hours=1),
        details=f"from={b_dt.isoformat()}+00:00 to={c_dt.isoformat()}+00:00 "
        f"intervention_id={intervention.external_id} intervention=x",
    ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert "moved_from" not in resp.json()["interventions"][0]["dates"][0]


def test_accessed_ignores_logs_from_before_the_plan_started(mongo_mock):
    """Views older than the plan can't belong to its sessions, and reading them grew every plan load."""
    patient, _, intervention, plan = setup_basic_plan()
    plan.startDate = datetime.utcnow() - timedelta(days=2)
    plan.save()
    old_at, old_day = _local_noon_utc(-5)
    _log_view(patient, str(intervention.id), old_day, timestamp=old_at)

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["viewed_interventions"] == []

    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.json()[0]["accessed_dates"] == []


def test_accessed_counts_a_view_from_after_plan_creation_but_before_its_start(mongo_mock):
    """A plan can start in the future: opening its first session ahead of the start still counts."""
    patient, _, intervention, plan = setup_basic_plan()
    start_dt, start_day = _local_noon_utc(2)
    plan.createdAt = datetime.utcnow() - timedelta(days=1)
    plan.startDate = start_dt
    plan.interventions[0].dates = [start_dt]
    plan.save()
    _log_view(patient, str(intervention.id), start_day)

    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()[0]["accessed_dates"] == [start_day.isoformat()]


def test_therapist_plan_shows_a_non_completed_session_with_a_log_at_its_planned_slot(mongo_mock):
    """Only a completed session moves to its log's createdAt; any other keeps the slot drag and remove rely on."""
    patient, _, intervention, plan = setup_basic_plan()
    scheduled_dt, day = _local_noon_utc(2)
    plan.interventions[0].dates = [scheduled_dt]
    plan.save()
    # Kept after an uncomplete because it has a comment.
    log = PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.combine(day, datetime.min.time()),
        status=[],
        comments="note",
    )
    log.createdAt = datetime(2026, 1, 1, 9, 0)
    log.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    entry = resp.json()["interventions"][0]["dates"][0]
    assert entry["status"] == "upcoming"
    assert entry["datetime"] == scheduled_dt.replace(tzinfo=dt_timezone.utc).isoformat()
    assert "planned_datetime" not in entry


def test_patient_plan_carries_accessed_to_the_new_day_but_not_a_view_logged_after_the_move(mongo_mock):
    """Views are logged on open, so only one logged before the move belongs to the moved session."""
    patient, _, intervention, plan = setup_basic_plan()
    plan.startDate = datetime.utcnow() - timedelta(days=7)
    plan.save()
    (a_dt, a_day), (b_dt, b_day), (c_dt, c_day), (d_dt, d_day) = (_local_noon_utc(d) for d in (1, 2, 3, 4))
    moved_at = datetime.utcnow()
    _log_view(patient, str(intervention.id), a_day, timestamp=moved_at - timedelta(seconds=30))
    _log_reschedule(patient, intervention.external_id, a_dt, b_dt, moved_at)
    _log_reschedule(patient, intervention.external_id, c_dt, d_dt, moved_at)
    _log_view(patient, str(intervention.id), c_day, timestamp=moved_at + timedelta(seconds=5))

    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    accessed = resp.json()[0]["accessed_dates"]
    assert b_day.isoformat() in accessed
    assert d_day.isoformat() not in accessed


def test_plans_load_for_a_patient_whose_user_record_is_gone(mongo_mock):
    """Views are looked up by patient, so a dangling userId doesn't take both plan views down."""
    patient, _, intervention, _ = setup_basic_plan()
    _log_view(patient, str(intervention.id), timezone.localdate())
    patient.userId.delete()

    for role in ("patient", "therapist"):
        resp = client.get(
            f"/api/patients/rehabilitation-plan/{role}/{patient.id}/",
            HTTP_AUTHORIZATION="Bearer test",
        )
        assert resp.status_code == 200, (role, resp.content.decode())


def test_therapist_plan_lists_every_viewed_intervention_including_unplanned(mongo_mock):
    """
    ``viewed_interventions`` holds everything the patient opened - library views of unplanned interventions too -
    as external_ids, so the therapist's Accessed filter can match any catalog language variant.
    """
    patient, _, intervention, _ = setup_basic_plan()
    unplanned_de = Intervention(
        title="Atmung", description="d", content_type="Video", external_id="TEST-EXT-LIB", language="de"
    ).save()
    _log_view(patient, str(unplanned_de.id))
    _log_view(patient, intervention.external_id, timezone.localdate())

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json()["viewed_interventions"] == ["TEST-EXT-001", "TEST-EXT-LIB"]


def test_patient_plan_returns_accessed_dates_from_view_logs(mongo_mock):
    """
    ``accessed_dates`` lists the session days the patient opened from the plan. A library open (no ``date``) marks
    no session, even one planned that day, and views of other interventions don't count.
    """
    patient, _, intervention, plan = setup_basic_plan()
    plan.startDate = datetime.utcnow() - timedelta(days=7)
    plan.save()
    other = Intervention(
        title="Other", description="d", content_type="Video", external_id="TEST-EXT-OTHER", language="en"
    ).save()
    _, scheduled_day = _local_noon_utc(1)

    _log_view(patient, str(intervention.id), scheduled_day)
    _log_view(patient, intervention.external_id)
    _log_view(patient, str(other.id), timezone.localdate())

    resp = client.get(
        f"/api/patients/rehabilitation-plan/patient/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    rows = resp.json()
    assert rows[0]["accessed_dates"] == [scheduled_day.isoformat()]


# ===========================================================================
# get_feedback_questions  —  GET /api/patients/get-questions/<type>/<id>/
# ===========================================================================


def test_fetch_feedback_questions_intervention_type(mongo_mock):
    """
    GET for type 'Intervention' returns 200.  The frontend uses this list to
    build the post-session feedback form shown after each intervention.
    """
    q = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="q1",
        translations=[Translation(language="en", text="How was it?")],
        answer_type="text",
    )
    q.save()
    patient, _, _, _ = setup_basic_plan()

    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    assert isinstance(resp.json(), list) or "questions" in resp.json()


def test_fetch_feedback_questions_healthstatus_type(mongo_mock):
    """
    GET for type 'Healthstatus' returns 200.  The Healthstatus questionnaire
    is shown periodically (not after every intervention) and collects ICF-based
    wellbeing ratings.
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200


def test_fetch_healthstatus_questions_prefers_due_assigned_questionnaire(mongo_mock):
    """
    If the therapist assigned a due Healthstatus questionnaire to the patient,
    the endpoint should return those assigned questions.
    """
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="99_assigned_q1",
        translations=[Translation(language="en", text="Assigned Q1?")],
        answer_type="text",
    ).save()
    q2 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="99_assigned_q2",
        translations=[Translation(language="en", text="Assigned Q2?")],
        answer_type="select",
        possibleAnswers=[AnswerOption(key="1", translations=[Translation(language="en", text="1")])],
    ).save()

    hq = HealthQuestionnaire(
        key="99_assigned",
        title="Assigned 99",
        questions=[q1, q2],
    ).save()

    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Monthly",
            dates=[datetime.now() - timedelta(days=1)],
            notes="",
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    questions = body if isinstance(body, list) else body.get("questions", [])
    keys = [q.get("questionKey") for q in questions]

    assert "99_assigned_q1" in keys
    assert "99_assigned_q2" in keys


def test_fetch_healthstatus_questions_treats_today_schedule_as_due_even_before_start_time(mongo_mock):
    """
    A questionnaire assigned for the current local day should be shown even when
    its scheduled clock time has not passed yet.
    """
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="97_assigned_q1",
        translations=[Translation(language="en", text="Assigned today?")],
        answer_type="text",
    ).save()
    hq = HealthQuestionnaire(
        key="97_assigned",
        title="Assigned 97",
        questions=[q1],
    ).save()

    scheduled_later_today = timezone.localtime().replace(hour=23, minute=30, second=0, microsecond=0)
    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Daily",
            dates=[scheduled_later_today],
            notes="",
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    questions = body if isinstance(body, list) else body.get("questions", [])
    keys = [q.get("questionKey") for q in questions]
    assert "97_assigned_q1" in keys


def test_fetch_healthstatus_questions_reads_an_early_morning_slot_on_its_local_day(mongo_mock):
    """00:30 local tomorrow is stored as naive UTC on today's date and must not be due yet."""
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="93_early_q1",
        translations=[Translation(language="en", text="Early?")],
        answer_type="text",
    ).save()
    hq = HealthQuestionnaire(key="93_early", title="Early 93", questions=[q1]).save()

    tomorrow_early = (timezone.localtime() + timedelta(days=1)).replace(hour=0, minute=30, second=0, microsecond=0)
    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Monthly",
            dates=[tomorrow_early.astimezone(dt_timezone.utc).replace(tzinfo=None)],
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    questions = body if isinstance(body, list) else body.get("questions", [])
    assert "93_early_q1" not in [q.get("questionKey") for q in questions]


def test_fetch_healthstatus_questions_treats_null_only_dates_as_undated(mongo_mock):
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="92_nulldates_q1",
        translations=[Translation(language="en", text="Null dates?")],
        answer_type="text",
    ).save()
    hq = HealthQuestionnaire(key="92_nulldates", title="Null 92", questions=[q1]).save()

    plan.questionnaires = [QuestionnaireAssignment(questionnaireId=hq, frequency="Monthly", dates=[None])]
    plan.save(validate=False)

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    questions = body if isinstance(body, list) else body.get("questions", [])
    assert "92_nulldates_q1" in [q.get("questionKey") for q in questions]


def test_fetch_healthstatus_questions_hides_due_assignment_after_answered(mongo_mock):
    """
    Once the assigned questionnaire has been answered on/after its due date,
    it should not be returned again immediately.
    """
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="98_assigned_q1",
        translations=[Translation(language="en", text="Assigned Q?")],
        answer_type="select",
        possibleAnswers=[AnswerOption(key="1", translations=[Translation(language="en", text="1")])],
    ).save()
    hq = HealthQuestionnaire(
        key="98_assigned",
        title="Assigned 98",
        questions=[q1],
    ).save()

    due_date = datetime.now() - timedelta(days=2)
    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Monthly",
            dates=[due_date],
            notes="",
        )
    ]
    plan.save()

    entry = FeedbackEntry(
        questionId=q1,
        answerKey=[AnswerOption(key="1", translations=[Translation(language="en", text="1")])],
        comment="",
        date=datetime.now() - timedelta(days=1),
    )
    PatientICFRating(
        questionId=q1,
        patientId=patient,
        icfCode=q1.icfCode,
        date=datetime.now() - timedelta(days=1),
        rating=1,
        feedback_entries=[entry],
        notes="",
    ).save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    questions = body if isinstance(body, list) else body.get("questions", [])
    keys = [q.get("questionKey") for q in questions]
    assert "98_assigned_q1" not in keys


def test_fetch_healthstatus_response_includes_description(mongo_mock):
    """
    When the assigned HealthQuestionnaire has a description, the endpoint
    should include it in the response under the 'description' key.
    """
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="96_desc_q1",
        translations=[Translation(language="en", text="Q1?")],
        answer_type="text",
    ).save()
    hq = HealthQuestionnaire(
        key="96_desc",
        title="Desc Test",
        description="Please read this before answering.",
        questions=[q1],
    ).save()

    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Monthly",
            dates=[datetime.now() - timedelta(days=1)],
            description_snapshot="Please read this before answering.",
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("description") == "Please read this before answering."


def test_fetch_healthstatus_response_uses_description_snapshot_over_live(mongo_mock):
    """
    description_snapshot on the assignment takes priority over the live
    questionnaire description, preserving the text as it was at assignment time.
    """
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="95_snap_q1",
        translations=[Translation(language="en", text="Q?")],
        answer_type="text",
    ).save()
    hq = HealthQuestionnaire(
        key="95_snap",
        title="Snap Test",
        description="Updated live description",
        questions=[q1],
    ).save()

    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Monthly",
            dates=[datetime.now() - timedelta(days=1)],
            description_snapshot="Original description at assignment time",
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("description") == "Original description at assignment time"


def test_fetch_healthstatus_response_description_empty_when_none(mongo_mock):
    """
    When the questionnaire has no description and no snapshot, 'description'
    in the response should be an empty string (not None or missing).
    """
    patient, _, _, plan = setup_basic_plan()

    q1 = FeedbackQuestion(
        questionSubject="Healthstatus",
        questionKey="94_nodesc_q1",
        translations=[Translation(language="en", text="Q?")],
        answer_type="text",
    ).save()
    hq = HealthQuestionnaire(
        key="94_nodesc",
        title="No Desc",
        questions=[q1],
    ).save()

    plan.questionnaires = [
        QuestionnaireAssignment(
            questionnaireId=hq,
            frequency="Monthly",
            dates=[datetime.now() - timedelta(days=1)],
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/get-questions/Healthstatus/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("description") == ""


def test_fetch_feedback_questions_with_intervention_id_in_url(mongo_mock):
    """
    GET with the optional ``intervention_id`` path segment returns 200.
    When an intervention id is supplied the view can append a video-feedback
    question if the assignment's ``require_video_feedback`` flag is set.
    """
    q = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="q_vid",
        translations=[Translation(language="en", text="Rate this?")],
        answer_type="text",
    )
    q.save()
    patient, _, intervention, _ = setup_basic_plan()
    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/{intervention.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200


def test_fetch_feedback_questions_invalid_type(mongo_mock):
    """
    GET with an unrecognised ``questionaire_type`` returns 400 with
    'Invalid questionnaire type'.  The type controls which question bank is
    loaded; an unknown value must be rejected before any DB query.
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.get(
        f"/api/patients/get-questions/InvalidType/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "Invalid questionnaire type" in resp.content.decode()


def test_fetch_feedback_questions_patient_not_found(mongo_mock):
    """
    GET with an unknown patient ObjectId returns 404 with 'Patient not found'.
    """
    resp = client.get(
        f"/api/patients/get-questions/Intervention/{ObjectId()}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404
    assert "Patient not found" in resp.content.decode()


def test_fetch_feedback_questions_post_method_not_allowed(mongo_mock):
    """
    POST to the questions endpoint returns 405.  Only GET is accepted.
    """
    patient, _, _, _ = setup_basic_plan()
    resp = client.post(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        data="{}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


def test_fetch_feedback_questions_invalid_patient_id(mongo_mock):
    """
    GET with a ``patient_id`` that is not a valid ObjectId returns 400 with
    'Invalid patient id'.  The endpoint must validate the format before
    attempting a DB lookup.
    """
    resp = client.get(
        "/api/patients/get-questions/Intervention/not-an-objectid/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400


# ===========================================================================
# Star rating (Frage 1) — get_feedback_questions
# ===========================================================================


def _make_star_questions():
    """Seed the two canonical star-rating questions and the core 'All' questions."""
    from core.models import AnswerOption

    star_education = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_education",
        answer_type="select",
        applicable_types=["Education", "Instruction", "Text", "PDF", "Video", "Audio", "Website", "Apps"],
        translations=[
            Translation(language="en", text="How did you like the content?"),
            Translation(language="de", text="Wie fandest du den Inhalt?"),
        ],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=f"{i}/5")]) for i in range(1, 6)
        ],
    )
    star_education.save()

    star_exercise = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        answer_type="select",
        applicable_types=["Exercise", "Exercises", "Physiotherapy", "Training", "Movement"],
        translations=[
            Translation(language="en", text="How did you like the exercise?"),
            Translation(language="de", text="Wie fandest du die Übung?"),
        ],
        possibleAnswers=[
            AnswerOption(key=str(i), translations=[Translation(language="en", text=f"{i}/5")]) for i in range(1, 6)
        ],
    )
    star_exercise.save()

    difficulty = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="difficulty_scale",
        answer_type="select",
        applicable_types=["All"],
        translations=[Translation(language="en", text="The content was…")],
        possibleAnswers=[
            AnswerOption(key="too_difficult", translations=[Translation(language="en", text="Too difficult")]),
            AnswerOption(key="just_right", translations=[Translation(language="en", text="Just right")]),
            AnswerOption(key="too_easy", translations=[Translation(language="en", text="Too easy")]),
        ],
    )
    difficulty.save()

    open_fb = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="open_feedback",
        answer_type="text",
        applicable_types=["All"],
        translations=[Translation(language="en", text="Any additional feedback?")],
        possibleAnswers=[],
    )
    open_fb.save()

    return star_education, star_exercise, difficulty, open_fb


def test_star_rating_returned_when_intervention_in_plan(mongo_mock):
    """
    GET /api/patients/get-questions/Intervention/<patient_id>/?interventionId=<iv_id>
    returns the star-rating question when the intervention IS in the patient's
    rehabilitation plan.

    This is the standard Reha-Table path: a patient opens feedback immediately
    after completing an assigned session.
    """
    _make_star_questions()
    patient, _, intervention, _ = setup_basic_plan()  # intervention.content_type = "Video"

    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        data={"interventionId": str(intervention.id)},
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    keys = [q["questionKey"] for q in (body if isinstance(body, list) else body.get("questions", []))]
    assert "rating_stars_education" in keys, f"Star rating missing from {keys}"


def test_star_rating_returned_without_rehab_plan(mongo_mock):
    """
    GET /api/patients/get-questions/Intervention/<patient_id>/?interventionId=<iv_id>
    returns the star-rating question even when the intervention is NOT in any
    rehabilitation plan (library-browse path).

    Previously, ``intervention_type`` resolved to ``None`` because the plan
    lookup found no assignment, causing only the 'All' questions to be returned.
    The fix adds a fallback direct Intervention document lookup.
    """
    _make_star_questions()
    patient, _, _, _ = setup_basic_plan(with_plan=False)

    # Create a standalone exercise intervention — not in any plan.
    exercise_iv = Intervention(
        title="Squats",
        description="Lower body",
        content_type="Exercise",
        external_id="EXT-SQ-001",
        language="de",
    )
    exercise_iv.save()

    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        data={"interventionId": str(exercise_iv.id)},
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    keys = [q["questionKey"] for q in (body if isinstance(body, list) else body.get("questions", []))]
    assert "rating_stars_exercise" in keys, (
        f"Star rating missing from {keys}. " "Fallback Intervention lookup may not be working."
    )


def test_star_rating_is_first_question(mongo_mock):
    """
    The star-rating question (Frage 1) must appear *before* the difficulty-scale
    question (Frage 2) in the response list.

    The backend returns type-specific questions (star) first, then core/All
    questions (difficulty, open feedback), matching the agreed UI order:
    Frage 1 → Frage 2 → open feedback.
    """
    _make_star_questions()
    patient, _, intervention, _ = setup_basic_plan()  # content_type = "Video"

    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        data={"interventionId": str(intervention.id)},
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    questions = body if isinstance(body, list) else body.get("questions", [])
    keys = [q["questionKey"] for q in questions]

    assert "rating_stars_education" in keys, f"Star rating not present: {keys}"
    assert "difficulty_scale" in keys, f"Difficulty scale not present: {keys}"
    assert keys.index("rating_stars_education") < keys.index(
        "difficulty_scale"
    ), f"Expected star rating before difficulty; got order: {keys}"


def test_correct_star_question_selected_for_exercise(mongo_mock):
    """
    An intervention with content_type='Exercise' must return
    ``rating_stars_exercise``, not ``rating_stars_education``.

    Each content category has its own star-rating question with an
    aim-appropriate label ("Wie fandest du die Übung?" vs
    "Wie fandest du den Inhalt?").
    """
    _make_star_questions()
    patient, _, _, _ = setup_basic_plan(with_plan=False)

    exercise_iv = Intervention(
        title="Lunges",
        description="Leg exercise",
        content_type="Exercise",
        external_id="EXT-LG-001",
        language="en",
    )
    exercise_iv.save()

    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        data={"interventionId": str(exercise_iv.id)},
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    keys = [q["questionKey"] for q in (body if isinstance(body, list) else body.get("questions", []))]

    assert "rating_stars_exercise" in keys, f"Exercise star rating missing: {keys}"
    assert "rating_stars_education" not in keys, f"Wrong star rating included: {keys}"


def test_star_rating_absent_when_no_intervention_id(mongo_mock):
    """
    GET without an interventionId query param returns only the generic 'All'
    questions (difficulty_scale, open_feedback) — no star rating.

    Without a content_type the backend cannot select the correct star variant,
    so it deliberately omits both ``rating_stars_*`` questions.
    """
    _make_star_questions()
    patient, _, _, _ = setup_basic_plan()

    resp = client.get(
        f"/api/patients/get-questions/Intervention/{patient.userId.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    keys = [q["questionKey"] for q in (body if isinstance(body, list) else body.get("questions", []))]

    assert "rating_stars_education" not in keys
    assert "rating_stars_exercise" not in keys
    assert "difficulty_scale" in keys, f"Core questions missing: {keys}"


# ===========================================================================
# Regression tests for issue #347 — multilingual intervention bugs
# ===========================================================================


def test_therapist_plan_deduplicates_multilingual_assignments(mongo_mock):
    """
    Fix #347 Bug 1: if the same external_id was assigned in two language
    variants, the therapist plan view must return only ONE entry (not two).
    Dates from both assignments must be merged so no session is lost.
    """
    patient, therapist, _, plan = setup_basic_plan()

    int_de = Intervention(
        title="Blutdruck Grundlagen",
        description="DE",
        content_type="Video",
        external_id="MULTI-001",
        language="de",
    )
    int_de.save()
    int_en = Intervention(
        title="Blood Pressure Basics",
        description="EN",
        content_type="Video",
        external_id="MULTI-001",
        language="en",
    )
    int_en.save()

    tomorrow = datetime.now() + timedelta(days=1)
    day_after = datetime.now() + timedelta(days=2)

    plan.interventions = [
        InterventionAssignment(
            interventionId=int_de,
            frequency="Daily",
            notes="",
            dates=[tomorrow],
        ),
        InterventionAssignment(
            interventionId=int_en,
            frequency="Daily",
            notes="",
            dates=[day_after],
        ),
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    interventions = body["interventions"]

    # Must be deduplicated to one entry
    assert len(interventions) == 1
    # Both dates must be present (merged)
    assert interventions[0]["totalCount"] == 2


def _plan_with_two_variant_assignments(dates_a, dates_b):
    """A plan holding one external_id twice, each assignment carrying the given stored dates."""
    patient, therapist, _, plan = setup_basic_plan()
    int_de = Intervention(
        title="Blutdruck", description="DE", content_type="Video", external_id="TZ-001", language="de"
    ).save()
    int_en = Intervention(
        title="Blood Pressure", description="EN", content_type="Video", external_id="TZ-001", language="en"
    ).save()
    plan.interventions = [
        InterventionAssignment(interventionId=int_de, frequency="Daily", notes="", dates=dates_a),
        InterventionAssignment(interventionId=int_en, frequency="Daily", notes="", dates=dates_b),
    ]
    plan.save()
    return patient


def _therapist_plan_rows(patient):
    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    return resp.json()["interventions"]


def test_therapist_plan_keeps_sibling_sessions_that_cross_local_midnight(mongo_mock):
    """
    Regression: assignment dates are stored as UTC instants, so merging siblings on the raw
    ``d.date()`` compared UTC days while every consumer reads local ones. Two sessions on one UTC day
    that fall either side of local midnight are two days to the patient - merging them dropped the
    later one, and it vanished from the plan entirely.
    """
    base = (datetime.now() + timedelta(days=10)).replace(hour=12, minute=0, second=0, microsecond=0)
    # 23:30 UTC is the next local day at every Zurich offset (+1 and +2), so this is DST-independent.
    patient = _plan_with_two_variant_assignments([base], [base.replace(hour=23, minute=30)])

    rows = _therapist_plan_rows(patient)
    assert len(rows) == 1, "The duplicate assignments must still collapse into one row."
    assert rows[0]["totalCount"] == 2, "The session after local midnight must not be dropped."


def test_therapist_plan_merges_sibling_sessions_sharing_a_local_day(mongo_mock):
    """
    The mirror case: two sessions on different UTC days that land on the same local day are one
    session to the patient, and must merge rather than show up as a duplicate row's second date.
    """
    base = (datetime.now() + timedelta(days=10)).replace(hour=23, minute=30, second=0, microsecond=0)
    next_day_noon = (base + timedelta(days=1)).replace(hour=12, minute=0)
    patient = _plan_with_two_variant_assignments([base], [next_day_noon])

    rows = _therapist_plan_rows(patient)
    assert len(rows) == 1
    assert rows[0]["totalCount"] == 1, "Both sessions fall on one local day and must merge."


def test_therapist_plan_view_does_not_write_to_database(mongo_mock):
    """
    get_patient_plan_for_therapist is a GET and must stay side-effect-free -
    the merge from Fix #347 above is a display-only trick recomputed on every
    request, so it can't race with a concurrent write to the same plan. Duplicate
    assignments stay on the plan as they are; nothing rewrites them on read.
    """
    patient, therapist, _, plan = setup_basic_plan()

    int_de = Intervention(
        title="Blutdruck Grundlagen",
        description="DE",
        content_type="Video",
        external_id="MULTI-002",
        language="de",
    )
    int_de.save()
    int_en = Intervention(
        title="Blood Pressure Basics",
        description="EN",
        content_type="Video",
        external_id="MULTI-002",
        language="en",
    )
    int_en.save()

    plan.interventions = [
        InterventionAssignment(
            interventionId=int_de,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=1)],
        ),
        InterventionAssignment(
            interventionId=int_en,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=2)],
        ),
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200

    plan.reload()
    assert len(plan.interventions) == 2, "get_patient_plan_for_therapist must not write to the plan it's reading."


def test_therapist_plan_feedback_visible_for_other_language_variant(mongo_mock):
    """
    Fix #347 Bug 3: feedback logged under the DE variant's ObjectId must appear
    in the therapist plan even when the plan references the EN variant.
    """
    patient, therapist, _, plan = setup_basic_plan()

    int_de = Intervention(
        title="Blutdruck Grundlagen",
        description="DE",
        content_type="Video",
        external_id="FEEDBACK-001",
        language="de",
    )
    int_de.save()
    int_en = Intervention(
        title="Blood Pressure Basics",
        description="EN",
        content_type="Video",
        external_id="FEEDBACK-001",
        language="en",
    )
    int_en.save()

    session_date = datetime(2026, 6, 1, 8, 0, 0)
    plan.interventions = [
        InterventionAssignment(
            interventionId=int_en,
            frequency="Daily",
            notes="",
            dates=[session_date],
        )
    ]
    plan.save()

    # Log recorded under the DE variant (different ObjectId)
    PatientInterventionLogs(
        userId=patient,
        interventionId=int_de,
        rehabilitationPlanId=plan,
        date=session_date,
        status=["completed"],
        feedback=[],
        comments="DE variant log",
    ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()

    dates = body["interventions"][0]["dates"]
    completed = [d for d in dates if d["status"] == "completed"]
    assert len(completed) == 1, "log under DE variant must count as completed"


def test_therapist_plan_includes_external_id(mongo_mock):
    """
    Regression for the rehab-table filter/feedback/delete mismatch.

    The catalog endpoint picks the preferred-language variant and returns ITS
    ObjectId.  The plan endpoint stored the assigned variant's ObjectId.  When
    the two variants differ the frontend merge failed because it matched only
    by _id.

    Fix: plan response must include external_id so the frontend can fall back
    to it when _id lookup misses.
    """
    patient, therapist, _, plan = setup_basic_plan()

    int_en = Intervention(
        title="Blood Pressure Basics",
        description="EN",
        content_type="Video",
        external_id="MISMATCH-001",
        language="en",
    )
    int_en.save()

    plan.interventions = [
        InterventionAssignment(
            interventionId=int_en,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=1)],
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["interventions"], "plan must contain at least one intervention"

    entry = body["interventions"][0]
    assert "external_id" in entry, "plan response must include external_id"
    assert entry["external_id"] == "MISMATCH-001", (
        "external_id must match the intervention's external_id so the "
        "frontend can join plan items to catalog items even when the "
        "ObjectIds differ across language variants"
    )


def test_therapist_plan_external_id_enables_cross_variant_merge(mongo_mock):
    """
    Simulates the exact production scenario for patient 934-22:

    * Intervention exists in EN only (no DE variant in DB).
    * Patient's plan assigns the EN ObjectId.
    * Catalog endpoint (list_all_interventions) would return a DIFFERENT
      ObjectId if a DE variant existed.  We verify that external_id is
      present so the frontend fallback merge can locate the entry.

    The plan endpoint must return external_id alongside _id so that
    mergePlanWithCatalog can use it as a secondary key.
    """
    patient, therapist, _, plan = setup_basic_plan()

    # Only one language variant exists (EN) — mirrors the production case
    int_en = Intervention(
        title="Cholesterin – in Kürze",
        description="EN only",
        content_type="Video",
        external_id="PROD-CHOL-001",
        language="en",
    )
    int_en.save()

    plan.interventions = [
        InterventionAssignment(
            interventionId=int_en,
            frequency="Daily",
            notes="",
            dates=[datetime.now() + timedelta(days=1)],
        )
    ]
    plan.save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    entry = resp.json()["interventions"][0]

    # Both identifiers must be present
    assert entry["_id"] == str(int_en.id)
    assert entry["external_id"] == "PROD-CHOL-001"


# ===========================================================================
# get_combined_health_data  —  GET /api/patients/health-combined-history/<id>/
# ===========================================================================


def test_combined_health_adherence_buckets_scheduled_and_completed_on_the_same_day(mongo_mock):
    """
    The daily adherence rows pair a scheduled count with a completed count, and the two come from
    collections storing datetimes under different conventions: assignment dates are naive UTC,
    log dates naive local. Bucketing the scheduled side on its UTC day split a session and its
    own completion across two rows - one showing 0%, the next crediting a completion nothing
    was scheduled for.
    """
    patient, therapist, intervention, _ = setup_basic_plan(with_plan=False)

    # 23:30 UTC is 00:30 (CET, UTC+1) or 01:30 (CEST, UTC+2) local the *next* day in Europe/Zurich.
    day_local = timezone.localdate() - timedelta(days=3)
    scheduled_utc = datetime.combine(day_local - timedelta(days=1), datetime.min.time()).replace(hour=23, minute=30)
    assert timezone.localtime(scheduled_utc.replace(tzinfo=dt_timezone.utc)).date() == day_local

    plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=10),
        endDate=datetime.now() + timedelta(days=10),
        status="active",
        interventions=[InterventionAssignment(interventionId=intervention, frequency="Daily", dates=[scheduled_utc])],
    ).save()

    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.combine(day_local, datetime.min.time()).replace(hour=9),
        status=["completed"],
    ).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()

    rows = {r["date"]: r for r in resp.json().get("adherence", [])}
    row = rows.get(day_local.isoformat())
    assert row is not None, f"no adherence row for {day_local}"
    assert row["scheduled"] == 1, "the session was bucketed on its UTC day, not the local one"
    assert row["completed"] == 1
    assert row["pct"] == 100


def test_combined_health_shows_vitals_on_their_local_day(mongo_mock):
    """Vitals go on their Zurich day, on the wearable row if there is one, and the range covers whole local days."""
    patient, _, _, _ = setup_basic_plan(with_plan=False)
    FitbitData(user=patient.userId, date=datetime(2026, 1, 15), steps=1000).save()
    for date, weight in [
        (datetime(2026, 1, 13, 23, 30), 70),  # 14 Jan, 00:30 local
        (datetime(2026, 1, 14, 23, 30), 71),  # 15 Jan, 00:30 local
        (datetime(2026, 1, 15, 23, 30), 72),  # 16 Jan, outside the range
    ]:
        PatientVitals(patientId=patient, user=patient.userId, date=date, weight_kg=weight).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/?from=2026-01-14&to=2026-01-15",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    rows = [(r["date"], r["steps"], r["weight_kg"]) for r in resp.json()["fitbit"]]
    assert rows == [("2026-01-14", None, 70), ("2026-01-15", 1000, 71)]


def test_combined_health_merges_vitals_records_of_the_same_local_day(mongo_mock):
    """Weight and blood pressure from separate records on one Zurich day both show; the later value wins."""
    patient, _, _, _ = setup_basic_plan(with_plan=False)
    for date, values in [
        (datetime(2026, 1, 14, 23, 30), {"weight_kg": 70, "bp_sys": 130, "bp_dia": 85}),  # 15 Jan, 00:30 local
        (datetime(2026, 1, 15, 7, 0), {"bp_sys": 120, "bp_dia": 80}),
    ]:
        PatientVitals(patientId=patient, user=patient.userId, date=date, **values).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/?from=2026-01-15&to=2026-01-15",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    rows = [(r["date"], r["weight_kg"], r["bp_sys"], r["bp_dia"]) for r in resp.json()["fitbit"]]
    assert rows == [("2026-01-15", 70, 120, 80)]


def test_combined_health_includes_light_and_sedentary_minutes(mongo_mock):
    """Wearable days carry light and sedentary minutes; manual-only days carry None."""
    patient, _, _, _ = setup_basic_plan(with_plan=False)
    GoogleHealthData(
        user=patient.userId, date=datetime(2026, 1, 15), steps=1000, lightly_active_minutes=95, inactivity_minutes=610
    ).save()
    PatientVitals(patientId=patient, user=patient.userId, date=datetime(2026, 1, 14, 7, 0), weight_kg=70).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/?from=2026-01-14&to=2026-01-15",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    rows = [(r["date"], r["lightly_active_minutes"], r["inactivity_minutes"]) for r in resp.json()["fitbit"]]
    assert rows == [("2026-01-14", None, None), ("2026-01-15", 95, 610)]


def test_therapist_plan_for_a_patient_with_two_plan_documents(mongo_mock):
    """
    Regression: nothing enforces one RehabilitationPlan per patient and a few patients have two.
    Fetching with .get() raised MultipleObjectsReturned, which no caller handled, so the therapist
    dashboard 500'd for them. Every other plan reader already used .first().
    """
    patient, therapist, intervention, plan = setup_basic_plan()

    RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=10),
        endDate=datetime.now() + timedelta(days=10),
        status="active",
        interventions=[],
    ).save()

    resp = client.get(
        f"/api/patients/rehabilitation-plan/therapist/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()


def test_combined_health_data_includes_minutes_asleep_in_sleep_object(mongo_mock):
    """
    The health-combined-history endpoint must include minutes_asleep in the sleep
    object so the SleepChart can display actual sleep time instead of time-in-bed.

    Regression: the sleep dict was missing minutes_asleep, causing the frontend to
    always fall back to sleep_duration / 60000 (time-in-bed), inflating all values.
    """
    patient, _, _, _ = setup_basic_plan(with_plan=False)

    _now = timezone.now().replace(tzinfo=None)
    GoogleHealthData(
        user=patient.userId,
        date=_now - timedelta(days=1),
        sleep=SleepData(
            sleep_duration=32_520_000,  # 542 min time-in-bed
            minutes_asleep=303,  # actual sleep (901-34 Sep 25 real data)
            sleep_start="2026-09-24T23:00:00.000",
            sleep_end="2026-09-25T07:02:00.000",
        ),
    ).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()

    fitbit_rows = resp.json().get("fitbit", [])
    sleep_rows = [r for r in fitbit_rows if r.get("sleep") is not None]
    assert sleep_rows, "no sleep rows in response"
    s = sleep_rows[0]["sleep"]
    assert s["minutes_asleep"] == 303, "minutes_asleep must be present and correct"
    assert s["sleep_duration"] == 32_520_000
    assert s["minutes_asleep"] != s["sleep_duration"] // 60000


def test_combined_health_data_includes_minutes_asleep_for_fitbit_patient(mongo_mock):
    """
    Fitbit path: minutes_asleep must also be present in the API response for
    Fitbit-sourced records. Same endpoint, same fix.

    Prod reference: 901-28 Sep 30 — bed=17_760_000 ms (296 min), asleep=156 min.
    Without the fix the chart showed 296 min (time-in-bed) for all Fitbit patients.
    """
    patient, _, _, _ = setup_basic_plan(with_plan=False)

    _now = timezone.now().replace(tzinfo=None)
    FitbitData(
        user=patient.userId,
        date=_now - timedelta(days=1),
        sleep=SleepData(
            sleep_duration=17_760_000,  # 296 min time-in-bed (901-28 Sep 30)
            minutes_asleep=156,  # actual sleep
        ),
        wear_time_minutes=360,
        heart_rate_zones=[HeartRateZone(name="Fat Burn", minutes=20, caloriesOut=120, min=100, max=130)],
        exercise={"sessions": [{"name": "Walk", "duration": 1_800_000}]},
    ).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()

    fitbit_rows = resp.json().get("fitbit", [])
    sleep_rows = [r for r in fitbit_rows if r.get("sleep") is not None]
    assert sleep_rows, "no sleep rows in response"
    s = sleep_rows[0]["sleep"]
    assert s["minutes_asleep"] == 156
    assert s["sleep_duration"] == 17_760_000
    assert s["minutes_asleep"] != s["sleep_duration"] // 60000  # 156 != 296
    assert sleep_rows[0]["wear_time_minutes"] == 360
    assert sleep_rows[0]["heart_rate_zones"] == [
        {"name": "Fat Burn", "minutes": 20, "caloriesOut": 120, "min": 100, "max": 130}
    ]
    assert sleep_rows[0]["exercise"] == {"sessions": [{"name": "Walk", "duration": 1_800_000}]}


def test_combined_health_data_inflated_gh_record_passes_through_faithfully(mongo_mock):
    """
    Until the backfill runs, inflated DB records (minutes_asleep == sleep_duration // 60000)
    must be returned as-is — the API must not silently correct them.

    This documents the pre-backfill state: the DB value is wrong (inflated), the API
    faithfully reflects it, and the chart shows the wrong value until backfill is run.

    Prod reference: 901-34 Sep 25 — bed=32_520_000 ms (542 min), asleep=542 (inflated).
    After backfill, minutes_asleep should be ~432.
    """
    patient, _, _, _ = setup_basic_plan(with_plan=False)

    _now = timezone.now().replace(tzinfo=None)
    GoogleHealthData(
        user=patient.userId,
        date=_now - timedelta(days=1),
        sleep=SleepData(
            sleep_duration=32_520_000,  # 542 min
            minutes_asleep=542,  # inflated (== sleep_duration // 60000)
        ),
    ).save()

    resp = client.get(
        f"/api/patients/health-combined-history/{patient.id}/",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()

    s = [r for r in resp.json().get("fitbit", []) if r.get("sleep") is not None][0]["sleep"]
    # API must return the DB value unchanged — backfill is responsible for correction
    assert s["minutes_asleep"] == 542
    assert s["minutes_asleep"] == s["sleep_duration"] // 60000  # inflated: equal


# ---------------------------------------------------------------------------
# Library completions: listed for the therapist apart from the plan, never in it
# ---------------------------------------------------------------------------


def _star_question():
    return FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_video",
        translations=[Translation(language="en", text="Rate this")],
        possibleAnswers=[AnswerOption(key=str(i)) for i in range(1, 6)],
        answer_type="select",
    ).save()


def _library_log(patient, intervention, day, rating=None, question=None, completed=True):
    return LibraryInterventionLogs(
        userId=patient,
        interventionId=intervention,
        date=datetime.combine(day, datetime.min.time()),
        status=["completed"] if completed else [],
        feedback=[FeedbackEntry(questionId=question, answerKey=[AnswerOption(key=str(rating))])] if rating else [],
    ).save()


def test_therapist_plan_keeps_library_completions_out_of_the_plan_and_calendar(mongo_mock):
    """A library completion on a planned session day doesn't complete the session; its rating counts for the patient."""
    patient, _, intervention, plan = setup_basic_plan()
    question = _star_question()
    today = timezone.localdate()
    _library_log(patient, intervention, today, rating=5, question=question)
    unplanned = Intervention(
        title="Breathing", description="d", content_type="Video", external_id="TEST-EXT-LIB", language="en"
    ).save()
    _library_log(patient, unplanned, today - timedelta(days=1))

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    assert [iv["_id"] for iv in body["interventions"]] == [str(intervention.id)], "unplanned never joins the plan"
    planned = body["interventions"][0]
    assert len(planned["dates"]) == len(plan.interventions[0].dates)
    assert all(d["status"] != "completed" for d in planned["dates"])
    assert all("source" not in d for d in planned["dates"])
    assert planned["completedCount"] == 0
    assert _patient_rating(body, planned)["ratingCount"] == 1


def test_therapist_plan_lists_library_completions_with_their_ratings(mongo_mock):
    patient, _, intervention, _ = setup_basic_plan()
    question = _star_question()
    today = timezone.localdate()
    _library_log(patient, intervention, today - timedelta(days=1), rating=4, question=question)
    _library_log(patient, intervention, today, rating=2, question=question)
    rated_only = Intervention(
        title="Breathing", description="d", content_type="Video", external_id="TEST-EXT-LIB", language="en"
    ).save()
    _library_log(patient, rated_only, today, rating=3, question=question, completed=False)

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    by_ref = {c["external_id"]: c for c in resp.json()["library_completions"]}
    planned = by_ref["TEST-EXT-001"]
    assert planned["completedCount"] == 2
    assert planned["ratingCount"] == 2
    assert planned["averageRating"] == 3.0
    assert [d["source"] for d in planned["dates"]] == ["library", "library"]
    assert all(d["status"] == "completed" for d in planned["dates"])
    assert planned["dates"][0]["feedback"][0]["answer"][0]["key"] == "4", "oldest first"
    assert by_ref["TEST-EXT-LIB"]["completedCount"] == 0
    assert by_ref["TEST-EXT-LIB"]["dates"][0]["status"] == ""


def test_therapist_plan_rates_an_intervention_outside_the_plan_from_older_plans_and_library(mongo_mock):
    """An intervention no longer planned still gets the patient's ratings from older plans and the library."""
    patient, therapist, _, _ = setup_basic_plan()
    question = _star_question()
    unplanned = Intervention(
        title="Breathing", description="d", content_type="Video", external_id="TEST-EXT-OLD", language="en"
    ).save()
    unplanned_fr = Intervention(
        title="Respiration", description="d", content_type="Video", external_id="TEST-EXT-OLD", language="fr"
    ).save()
    older_plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=60),
        endDate=datetime.now() - timedelta(days=30),
        status="completed",
        interventions=[],
    ).save()
    for days_ago, variant in ((50, unplanned), (45, unplanned), (40, unplanned_fr)):
        PatientInterventionLogs(
            userId=patient,
            interventionId=variant,
            rehabilitationPlanId=older_plan,
            date=datetime.now() - timedelta(days=days_ago),
            status=["completed"],
            feedback=[FeedbackEntry(questionId=question, answerKey=[AnswerOption(key="2")])],
        ).save()
    _library_log(patient, unplanned, timezone.localdate(), rating=5, question=question)

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    assert "TEST-EXT-OLD" not in [iv.get("external_id") for iv in body["interventions"]]
    rating = _patient_rating(body, {"_id": str(unplanned.id), "external_id": "TEST-EXT-OLD"})
    assert rating["ratingCount"] == 4
    assert rating["averageRating"] == round((2 + 2 + 2 + 5) / 4, 1)


def test_therapist_plan_patient_rating_counts_every_rating_the_patient_gave(mongo_mock):
    """The patient's rating also counts the library, other plans and sessions no longer planned."""
    patient, therapist, intervention, plan = setup_basic_plan()
    question = _star_question()
    # Midday sessions, so the stored UTC date and the log's local day agree at any time of day.
    (first_dt, first_day), (second_dt, second_day), (third_dt, _) = (_local_noon_utc(d) for d in (0, 1, 2))
    plan.interventions[0].dates = [first_dt, second_dt, third_dt]
    plan.save()
    noon = datetime.min.time().replace(hour=12)
    planned_day = datetime.combine(first_day, noon)
    removed_day = planned_day - timedelta(days=10)
    older_plan = RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=60),
        endDate=datetime.now() - timedelta(days=30),
        status="completed",
        interventions=[],
    ).save()
    # The older plan's log falls on one of this plan's session days, so leaking it would complete that session.
    for day, stars, log_plan in (
        (planned_day, 2, plan),
        (removed_day, 4, plan),
        (datetime.combine(second_day, noon), 3, older_plan),
    ):
        PatientInterventionLogs(
            userId=patient,
            interventionId=intervention,
            rehabilitationPlanId=log_plan,
            date=day,
            status=["completed"],
            feedback=[FeedbackEntry(questionId=question, answerKey=[AnswerOption(key=str(stars))])],
        ).save()
    _library_log(patient, intervention, timezone.localdate(), rating=5, question=question)

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    planned = body["interventions"][0]
    assert _patient_rating(body, planned)["ratingCount"] == 4
    assert _patient_rating(body, planned)["averageRating"] == round((2 + 4 + 3 + 5) / 4, 1)
    assert planned["completedCount"] == 1


def test_therapist_plan_counts_a_day_once_even_with_a_duplicate_library_log(mongo_mock):
    """Two language versions written in the same instant can each get a log; the day still counts once."""
    patient, _, intervention, _ = setup_basic_plan()
    intervention_de = Intervention(
        title="Dehnen", description="d", content_type="Video", external_id=intervention.external_id, language="de"
    ).save()
    today = timezone.localdate()
    _library_log(patient, intervention, today)
    _library_log(patient, intervention_de, today)
    _library_log(patient, intervention, today - timedelta(days=1))

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.json()["library_completions"][0]["completedCount"] == 2


def test_therapist_view_shows_library_completions_for_a_patient_without_a_plan(mongo_mock):
    """The library needs no plan, so its completions and ratings still reach the therapist."""
    patient, _, intervention, _ = setup_basic_plan(with_plan=False)
    question = _star_question()
    _library_log(patient, intervention, timezone.localdate(), rating=4, question=question)
    _log_view(patient, str(intervention.id))

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    body = resp.json()
    assert body["success"] is False
    assert body["viewed_interventions"] == ["TEST-EXT-001"]
    [completion] = body["library_completions"]
    assert (completion["external_id"], completion["completedCount"], completion["ratingCount"]) == (
        "TEST-EXT-001",
        1,
        1,
    )
    assert body["patient_ratings"] == [
        {"_id": str(intervention.id), "external_id": "TEST-EXT-001", "ratingCount": 1, "averageRating": 4.0}
    ]


def test_therapist_plan_has_no_library_completions_by_default(mongo_mock):
    patient, _, _, _ = setup_basic_plan()

    resp = client.get(f"/api/patients/rehabilitation-plan/therapist/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.json()["library_completions"] == []


def test_patient_plan_ignores_library_completions(mongo_mock):
    patient, _, intervention, _ = setup_basic_plan()
    _library_log(patient, intervention, timezone.localdate())

    resp = client.get(f"/api/patients/rehabilitation-plan/patient/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.json()[0]["completion_dates"] == []


def test_combined_health_adherence_ignores_library_completions(mongo_mock):
    patient, therapist, intervention, _ = setup_basic_plan(with_plan=False)
    day = timezone.localdate() - timedelta(days=2)
    scheduled = timezone.make_aware(datetime.combine(day, datetime.min.time()).replace(hour=12))
    RehabilitationPlan(
        patientId=patient,
        therapistId=therapist,
        startDate=datetime.now() - timedelta(days=10),
        endDate=datetime.now() + timedelta(days=10),
        status="active",
        interventions=[InterventionAssignment(interventionId=intervention, frequency="Daily", dates=[scheduled])],
    ).save()
    _library_log(patient, intervention, day)

    resp = client.get(f"/api/patients/health-combined-history/{patient.id}/", HTTP_AUTHORIZATION="Bearer test")

    row = {r["date"]: r for r in resp.json()["adherence"]}[day.isoformat()]
    assert row["scheduled"] == 1
    assert row["completed"] == 0


def test_fetch_feedback_questions_from_library_omits_the_requested_video(mongo_mock):
    patient, _, intervention, plan = setup_basic_plan()
    plan.interventions[0].require_video_feedback = True
    plan.save()
    url = f"/api/patients/get-questions/Intervention/{patient.userId.id}/{intervention.id}/"

    from_plan = client.get(url, HTTP_AUTHORIZATION="Bearer test").json()["questions"]
    from_library = client.get(f"{url}?source=library", HTTP_AUTHORIZATION="Bearer test").json()["questions"]

    assert "video_example" in [q["questionKey"] for q in from_plan]
    assert "video_example" not in [q["questionKey"] for q in from_library]


# ---------------------------------------------------------------------------
# get_library_status  —  GET /api/patients/library-status/<id>/
# ---------------------------------------------------------------------------


def _library_status(patient):
    return client.get(f"/api/patients/library-status/{patient.userId.id}/", HTTP_AUTHORIZATION="Bearer test")


def test_library_status_marks_completions_from_the_library_and_the_plan(mongo_mock):
    patient, _, intervention, plan = setup_basic_plan()
    today = timezone.localdate()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.combine(today - timedelta(days=2), datetime.min.time()),
        status=["completed"],
    ).save()
    from_library = Intervention(
        title="Breathing", description="d", content_type="Video", external_id="TEST-EXT-LIB", language="de"
    ).save()
    _library_log(patient, from_library, today - timedelta(days=3))
    _library_log(patient, from_library, today - timedelta(days=1))

    resp = _library_status(patient)

    assert resp.status_code == 200, resp.content.decode()
    body = resp.json()
    assert body["completed"] == ["TEST-EXT-001", "TEST-EXT-LIB"]
    assert body["last_completed"] == {
        "TEST-EXT-001": (today - timedelta(days=2)).isoformat(),
        "TEST-EXT-LIB": (today - timedelta(days=1)).isoformat(),
    }
    assert body["last_library_completed"] == {"TEST-EXT-LIB": (today - timedelta(days=1)).isoformat()}


def test_library_status_last_completed_takes_the_later_of_plan_and_library(mongo_mock):
    """The latest completion from anywhere is shown as last done; the library one alone drives the library button."""
    patient, _, intervention, plan = setup_basic_plan()
    today = timezone.localdate()
    _library_log(patient, intervention, today - timedelta(days=5))
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.combine(today - timedelta(days=1), datetime.min.time()).replace(hour=9),
        status=["completed"],
    ).save()
    PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=plan,
        date=datetime.combine(today, datetime.min.time()),
        status=["skipped"],
    ).save()

    body = _library_status(patient).json()

    assert body["last_completed"] == {"TEST-EXT-001": (today - timedelta(days=1)).isoformat()}
    assert body["last_library_completed"] == {"TEST-EXT-001": (today - timedelta(days=5)).isoformat()}


def test_library_status_lists_opened_but_never_completed_as_viewed(mongo_mock):
    patient, _, intervention, _ = setup_basic_plan()
    opened = Intervention(
        title="Breathing", description="d", content_type="Video", external_id="TEST-EXT-LIB", language="en"
    ).save()
    _log_view(patient, str(opened.id))
    _log_view(patient, str(intervention.id), timezone.localdate())
    _library_log(patient, intervention, timezone.localdate())

    body = _library_status(patient).json()

    assert body["viewed"] == ["TEST-EXT-LIB"]
    assert body["completed"] == ["TEST-EXT-001"]


def test_library_status_skips_uncompleted_logs_and_other_patients(mongo_mock):
    patient, _, intervention, _ = setup_basic_plan()
    _library_log(patient, intervention, timezone.localdate(), completed=False)
    other_user = User(username="p2", createdAt=datetime.now(), isActive=True).save()
    other = Patient(userId=other_user, patient_code="PAT002", therapist=patient.therapist).save()
    _library_log(other, intervention, timezone.localdate())

    assert _library_status(patient).json() == {
        "completed": [],
        "viewed": [],
        "last_completed": {},
        "last_library_completed": {},
    }


def test_library_status_patient_not_found(mongo_mock):
    resp = client.get(f"/api/patients/library-status/{ObjectId()}/", HTTP_AUTHORIZATION="Bearer test")

    assert resp.status_code == 404


def test_library_status_refuses_an_unrelated_caller(mongo_mock):
    from types import SimpleNamespace

    from django.test import override_settings
    from rest_framework.test import APIRequestFactory, force_authenticate

    from core.views.patient_views import get_library_status

    patient, _, _, _ = setup_basic_plan()
    request = APIRequestFactory().get(f"/api/patients/library-status/{patient.userId.id}/")
    force_authenticate(request, user=SimpleNamespace(is_authenticated=True, id=str(ObjectId())))

    with override_settings(TESTING=False):
        resp = get_library_status(request, str(patient.userId.id))

    assert resp.status_code == 403

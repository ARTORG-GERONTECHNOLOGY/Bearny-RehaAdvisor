"""
Vitals and health-history endpoint tests
=========================================

Endpoints covered
-----------------
``POST /api/patients/vitals/manual/<patient_id>/``        → ``add_manual_vitals``
``GET  /api/patients/healthstatus-history/<patient_id>/`` → ``get_patient_healthstatus_history``

Coverage goals
--------------
Happy-path
  * Recording blood-pressure and weight measurements.
  * Fetching the empty health-status history for a new patient.

Input validation (400)
  * Missing vitals fields (no weight, bp_sys, or bp_dia provided).
  * Malformed ``date`` body parameter.

Resource not found (404)
  * Unknown patient ObjectId for both endpoints.

HTTP method enforcement (405)
  * Each endpoint refuses wrong HTTP verbs.

Response shape verification
  * ``add_manual_vitals`` returns ``ok: true`` and the new record ``id``.
  * ``get_patient_healthstatus_history`` returns ``{"history": [...]}``.

Test setup
----------
The ``mongo_mock`` autouse fixture provides an isolated in-memory mongomock
connection for every test.  ``create_patient()`` builds the minimum User →
Therapist → Patient chain required by each endpoint.
"""

import json
from datetime import datetime

import mongomock
import pytest
from bson import ObjectId
from django.test import Client

from core.models import Logs, Patient, PatientVitals, Therapist, User

client = Client()


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True, scope="function")
def mongo_mock():
    """Isolated in-memory MongoDB for every test."""
    from mongoengine import connect, disconnect
    from mongoengine.connection import _connections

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


def create_patient():
    """Create a minimal User → Therapist → Patient chain."""
    therapist_user = User(
        username="th_vit",
        email="th_vit@example.com",
        phone="111",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    therapist = Therapist(
        userId=therapist_user,
        name="Doe",
        first_name="Jane",
        specializations=["Cardiology"],
        clinics=["Inselspital"],
    ).save()
    patient_user = User(
        username="p_vit",
        email="p_vit@example.com",
        phone="222",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    return Patient(
        userId=patient_user,
        patient_code="PAT_VIT",
        therapist=therapist,
    ).save()


VITALS_URL = "/api/patients/vitals/manual/{patient_id}/"
HISTORY_URL = "/api/patients/healthstatus-history/{patient_id}/"


# ===========================================================================
# add_manual_vitals  —  POST /api/patients/vitals/manual/<patient_id>/
# ===========================================================================


def test_add_manual_vitals_success_with_bp(mongo_mock):
    """
    POST with valid blood-pressure readings (``bp_sys``, ``bp_dia``) returns
    200 with ``ok: true`` and the newly created record ``id``.  Blood pressure
    data is the primary vital sign recorded during cardiac rehabilitation.
    """
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({"bp_sys": 120, "bp_dia": 80}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    data = resp.json()
    assert data.get("ok") is True
    assert "id" in data


def test_add_manual_vitals_rounds_blood_pressure(mongo_mock):
    """Fractional blood pressure is rounded, not truncated, in both the record and the audit log."""
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({"bp_sys": 120.6, "bp_dia": 79.7}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    rec = PatientVitals.objects(patientId=patient).first()
    assert (rec.bp_sys, rec.bp_dia) == (121, 80)
    assert Logs.objects(action="VITALS_SUBMIT").first().details == "bp_sys=121, bp_dia=80"


def test_add_manual_vitals_success_with_weight(mongo_mock):
    """
    POST with a valid ``weight_kg`` returns 200 with ``ok: true``.  Weight is
    an independent vital sign that may be recorded without blood pressure.
    """
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({"weight_kg": 72.5}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()
    assert resp.json().get("ok") is True


def test_add_manual_vitals_no_vitals_provided(mongo_mock):
    """
    POST with an empty body (no ``weight_kg``, ``bp_sys``, or ``bp_dia``)
    returns 400.  At least one measurement is required for the record to be
    clinically meaningful.
    """
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "No vitals provided" in resp.content.decode()


def test_add_manual_vitals_patient_not_found(mongo_mock):
    """
    Supplying an unknown patient ObjectId returns 404.  The endpoint must not
    create orphaned vitals records with no associated patient.
    """
    resp = client.post(
        VITALS_URL.format(patient_id=str(ObjectId())),
        data=json.dumps({"weight_kg": 70}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_add_manual_vitals_invalid_value_names_field_and_range(mongo_mock):
    """The 400 names the field and its range."""
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({"bp_sys": 300, "bp_dia": 80}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert resp.json() == {"error": "Invalid 'bp_sys' (must be between 60 and 250)."}


def test_add_manual_vitals_malformed_patient_id(mongo_mock):
    """A patient id that is not an ObjectId returns 404, not a 500."""
    resp = client.post(
        VITALS_URL.format(patient_id="not-an-id"),
        data=json.dumps({"weight_kg": 70}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        '{"weight_kg": NaN}',
        '{"bp_sys": Infinity, "bp_dia": 80}',
        '{"weight_kg": -70}',
        '{"weight_kg": 24.9}',
        '{"weight_kg": 401}',
        '{"bp_sys": 1e20, "bp_dia": 80}',
        '{"bp_sys": 120, "bp_dia": 151}',
        '{"bp_sys": 70, "bp_dia": 140}',
        '{"bp_sys": 100, "bp_dia": 100}',
        '{"bp_sys": 120}',
        '{"bp_dia": 80, "weight_kg": 70}',
        '{"weight_kg": ' + "9" * 400 + "}",
        '{"weight_kg": true}',
        '{"weight_kg": "abc", "bp_sys": 120}',
        "[1, 2]",
    ],
)
def test_add_manual_vitals_rejects_invalid_values(mongo_mock, body):
    """Non-numeric, non-finite or out-of-range vitals return 400 and store nothing."""
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=body,
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400, resp.content.decode()
    assert PatientVitals.objects(patientId=patient).count() == 0


def test_add_manual_vitals_invalid_date(mongo_mock):
    """
    Supplying a ``date`` value that cannot be parsed as ISO 8601 returns 400.
    Correctly formatted dates are essential for accurate trend analysis.
    """
    patient = create_patient()
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({"weight_kg": 70, "date": "not-a-date"}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400


def _post_weight(patient, weight_kg, date):
    resp = client.post(
        VITALS_URL.format(patient_id=str(patient.id)),
        data=json.dumps({"weight_kg": weight_kg, "date": date}),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200, resp.content.decode()


def test_add_manual_vitals_after_local_midnight_keeps_previous_day(mongo_mock):
    """00:30 Zurich is 23:30 UTC the day before, but must not overwrite that day's reading."""
    patient = create_patient()
    _post_weight(patient, 70, "2026-01-14T07:00:00Z")
    _post_weight(patient, 71, "2026-01-14T23:30:00Z")
    assert [v.weight_kg for v in PatientVitals.objects(patientId=patient).order_by("date")] == [70, 71]

    # The date picker sends the chosen day as 00:00 UTC: same local day as the 00:30 entry.
    _post_weight(patient, 72, "2026-01-15T00:00:00.000Z")
    assert [v.weight_kg for v in PatientVitals.objects(patientId=patient).order_by("date")] == [70, 72]


def test_add_manual_vitals_accepts_date_without_timezone(mongo_mock):
    """A date without a timezone is read as UTC."""
    patient = create_patient()
    _post_weight(patient, 70, "2026-01-15")
    assert PatientVitals.objects(patientId=patient).first().date == datetime(2026, 1, 15)


def test_add_manual_vitals_get_method_not_allowed(mongo_mock):
    """
    GET to the manual-vitals endpoint returns 405.  Only POST is accepted.
    """
    patient = create_patient()
    resp = client.get(
        VITALS_URL.format(patient_id=str(patient.id)),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405


# ===========================================================================
# get_patient_healthstatus_history
# — GET /api/patients/healthstatus-history/<patient_id>/
# ===========================================================================


def test_get_healthstatus_history_success_empty(mongo_mock):
    """
    GET for a patient who has no ICF-rating records returns 200 with an empty
    ``history`` list.  The endpoint must not crash on an empty database.
    """
    patient = create_patient()
    resp = client.get(
        HISTORY_URL.format(patient_id=str(patient.userId.id)),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "history" in data
    assert data["history"] == []


def test_get_healthstatus_history_patient_not_found(mongo_mock):
    """
    Supplying an unknown patient ObjectId returns 404.
    """
    resp = client.get(
        HISTORY_URL.format(patient_id=str(ObjectId())),
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 404


def test_get_healthstatus_history_post_method_not_allowed(mongo_mock):
    """
    POST to the healthstatus-history endpoint returns 405.  Only GET is accepted.
    """
    patient = create_patient()
    resp = client.post(
        HISTORY_URL.format(patient_id=str(patient.userId.id)),
        data="{}",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 405

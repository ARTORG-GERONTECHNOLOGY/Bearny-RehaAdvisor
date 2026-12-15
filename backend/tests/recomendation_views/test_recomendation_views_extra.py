import json
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import mongomock
import pytest
from bson import ObjectId
from django.test import Client, RequestFactory

from core.models import Therapist, User
from core.views.recomendation_views import list_intervention_diagnoses

client = Client()
rf = RequestFactory()


@pytest.fixture(autouse=True, scope="function")
def mongo_mock():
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


def _make_therapist():
    u = User(
        username=f"th-{ObjectId()}",
        role="Therapist",
        createdAt=datetime.now(),
        isActive=True,
    ).save()
    return Therapist(userId=u, default_recommendations=[]).save()


def test_apply_template_invalid_json_returns_400():
    therapist = _make_therapist()
    resp = client.post(
        f"/api/therapists/{therapist.userId.id}/templates/apply",
        data="{",
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert resp.json()["message"] == "Validation error."


def test_apply_template_invalid_start_time_returns_400():
    therapist = _make_therapist()
    resp = client.post(
        f"/api/therapists/{therapist.userId.id}/templates/apply",
        data=json.dumps(
            {
                "patientId": str(ObjectId()),
                "diagnosis": "Stroke",
                "effectiveFrom": "2025-01-01",
                "startTime": "99:99",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 400
    assert "startTime" in resp.json().get("field_errors", {})


def test_template_plan_preview_invalid_horizon_returns_500():
    therapist = _make_therapist()
    resp = client.get(
        f"/api/therapists/{therapist.userId.id}/template-plan?horizon=bad",
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp.status_code == 500
    assert "error" in resp.json()


def test_add_new_intervention_invalid_taxonomy_json_and_patient_types_json():
    base = {
        "title": "X",
        "description": "Y",
        "contentType": "video",
        "duration": "10",
        "language": "en",
        "media": json.dumps(
            [
                {
                    "kind": "external",
                    "media_type": "video",
                    "url": "https://example.com/v",
                }
            ]
        ),
    }
    resp_tax = client.post(
        "/api/interventions/add/",
        data={**base, "taxonomy": "not-json"},
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_tax.status_code == 400
    assert "taxonomy" in resp_tax.json()["field_errors"]

    resp_pt = client.post(
        "/api/interventions/add/",
        data={**base, "patientTypes": "{bad"},
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_pt.status_code == 400
    assert "patientTypes" in resp_pt.json()["field_errors"]


def test_add_new_intervention_private_requires_valid_patient():
    resp_missing = client.post(
        "/api/interventions/add/",
        data={
            "title": "Private one",
            "description": "D",
            "contentType": "video",
            "duration": "10",
            "language": "en",
            "isPrivate": "true",
            "media": json.dumps(
                [
                    {
                        "kind": "external",
                        "media_type": "video",
                        "url": "https://example.com/v",
                    }
                ]
            ),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_missing.status_code == 400
    assert "patientId" in resp_missing.json()["field_errors"]

    resp_invalid = client.post(
        "/api/interventions/add/",
        data={
            "title": "Private two",
            "description": "D",
            "contentType": "video",
            "duration": "10",
            "language": "en",
            "isPrivate": "true",
            "patientId": str(ObjectId()),
            "media": json.dumps(
                [
                    {
                        "kind": "external",
                        "media_type": "video",
                        "url": "https://example.com/v",
                    }
                ]
            ),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_invalid.status_code == 400
    assert "patientId" in resp_invalid.json()["field_errors"]


def test_add_new_intervention_media_validation_branches():
    resp_bad_kind = client.post(
        "/api/interventions/add/",
        data={
            "title": "A",
            "description": "B",
            "contentType": "video",
            "duration": "10",
            "language": "en",
            "media": json.dumps([{"kind": "bad", "media_type": "video", "url": "https://example.com"}]),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_bad_kind.status_code == 400
    assert "media[0].kind" in resp_bad_kind.json()["field_errors"]

    resp_bad_type = client.post(
        "/api/interventions/add/",
        data={
            "title": "A2",
            "description": "B2",
            "contentType": "video",
            "duration": "10",
            "language": "en",
            "media": json.dumps(
                [
                    {
                        "kind": "external",
                        "media_type": "unknown",
                        "url": "https://example.com",
                    }
                ]
            ),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_bad_type.status_code == 400
    assert "media[0].media_type" in resp_bad_type.json()["field_errors"]

    resp_file_without_path = client.post(
        "/api/interventions/add/",
        data={
            "title": "A3",
            "description": "B3",
            "contentType": "video",
            "duration": "10",
            "language": "en",
            "media": json.dumps([{"kind": "file", "media_type": "video"}]),
        },
        HTTP_AUTHORIZATION="Bearer test",
    )
    assert resp_file_without_path.status_code == 400
    assert "media[0].file_path" in resp_file_without_path.json()["field_errors"]


def test_list_intervention_diagnoses_all_flag_and_specific_flag():
    intervention_id = ObjectId()
    fake_rec = SimpleNamespace(
        recommendation=SimpleNamespace(id=intervention_id),
        diagnosis_assignments={
            "all": SimpleNamespace(active=True),
            "Stroke": SimpleNamespace(active=True),
        },
    )
    fake_therapist = SimpleNamespace(default_recommendations=[fake_rec])

    req = rf.get("/api/interventions/x/assigned-diagnoses/Neurology/therapist/y/")
    fake_model = SimpleNamespace(
        objects=SimpleNamespace(get=lambda **kwargs: fake_therapist),
        DoesNotExist=Exception,
    )
    with (
        patch("core.views.recomendation_views.Therapist", new=fake_model),
        patch(
            "core.views.recomendation_views.config",
            {"patientInfo": {"function": {"Neurology": {"diagnosis": ["Stroke", "MS"]}}}},
        ),
    ):
        resp = list_intervention_diagnoses(req, str(intervention_id), "Neurology", str(ObjectId()))
    assert resp.status_code == 200
    body = json.loads(resp.content)
    assert body["all"] is True
    assert body["diagnoses"]["Stroke"] is True
    assert "diagnoses" in body


# ---------------------------------------------------------------------------
# list_intervention_text_feedback
# ---------------------------------------------------------------------------


def _make_feedback_patient(code):
    from datetime import timedelta

    from core.models import Patient

    user = User(username=f"p-{code}-{ObjectId()}", role="Patient", createdAt=datetime.now(), isActive=True).save()
    return Patient(
        userId=user,
        patient_code=code,
        name="Patient",
        first_name="Test",
        age="30",
        therapist=_make_therapist(),
        sex="Male",
        diagnosis=["Stroke"],
        function=["Cardiology"],
        level_of_education="High School",
        professional_status="Employed Full-Time",
        marital_status="Single",
        lifestyle=[],
        personal_goals=[],
        reha_end_date=datetime.now() + timedelta(days=30),
    ).save()


def _text_feedback_world():
    from core.models import AnswerOption, FeedbackQuestion, Intervention, RehabilitationPlan, Translation

    text_q = FeedbackQuestion(questionSubject="Intervention", questionKey="open_feedback", answer_type="text").save()
    star_q = FeedbackQuestion(
        questionSubject="Intervention",
        questionKey="rating_stars_exercise",
        answer_type="select",
        possibleAnswers=[AnswerOption(key="4", translations=[Translation(language="en", text="4")])],
    ).save()
    en = Intervention(external_id="tf1", language="en", title="T", description="D", content_type="Video").save()
    de = Intervention(external_id="tf1", language="de", title="T", description="D", content_type="Video").save()
    other = Intervention(external_id="tf2", language="en", title="O", description="D", content_type="Video").save()
    patient_a = _make_feedback_patient("TFA")
    patient_b = _make_feedback_patient("TFB")
    plans = {
        p.id: RehabilitationPlan(
            patientId=p, therapistId=p.therapist, startDate=datetime.now(), endDate=datetime.now(), status="active"
        ).save()
        for p in (patient_a, patient_b)
    }
    return SimpleNamespace(
        text_q=text_q, star_q=star_q, en=en, de=de, other=other, a=patient_a, b=patient_b, plans=plans
    )


def _text_entry(question, text, when, audio_url=None):
    from core.models import AnswerOption, FeedbackEntry, Translation

    return FeedbackEntry(
        questionId=question,
        answerKey=[AnswerOption(key=text, translations=[Translation(language="en", text=text)])],
        date=when,
        audio_url=audio_url,
    )


def _plan_log(w, patient, intervention, entries):
    from core.models import PatientInterventionLogs

    return PatientInterventionLogs(
        userId=patient,
        interventionId=intervention,
        rehabilitationPlanId=w.plans[patient.id],
        date=datetime.now(),
        status=["completed"],
        feedback=entries,
    ).save()


def _text_feedback(intervention_id, **params):
    resp = client.get(f"/api/interventions/{intervention_id}/text-feedback/", params)
    assert resp.status_code == 200, resp.content
    return resp.json()["feedback"]


def test_text_feedback_returns_only_text_answers_of_all_variants_newest_first():
    from core.models import AnswerOption, FeedbackEntry, LibraryInterventionLogs

    w = _text_feedback_world()
    star = FeedbackEntry(questionId=w.star_q, answerKey=[AnswerOption(key="4")], date=datetime(2026, 12, 3))
    _plan_log(w, w.a, w.en, [_text_entry(w.text_q, "too long", datetime(2026, 12, 1, 9)), star])
    _plan_log(w, w.b, w.de, [_text_entry(w.text_q, "zu schwer", datetime(2026, 12, 2, 9))])
    LibraryInterventionLogs(
        userId=w.a,
        interventionId=w.en,
        date=datetime.now(),
        status=["completed"],
        feedback=[_text_entry(w.text_q, "liked it", datetime(2026, 12, 4, 9))],
    ).save()
    _plan_log(w, w.a, w.other, [_text_entry(w.text_q, "other intervention", datetime(2026, 12, 5, 9))])

    feedback = _text_feedback(str(w.en.id))

    assert [(f["text"], f["source"]) for f in feedback] == [
        ("liked it", "library"),
        ("zu schwer", "plan"),
        ("too long", "plan"),
    ]
    assert feedback[0]["date"] == "2026-12-04T09:00:00+00:00"
    assert set(feedback[0]) == {"text", "audio_url", "date", "source"}, "no patient fields"


def test_text_feedback_drops_blank_answers_and_keeps_voice_answers():
    from core.models import AnswerOption, FeedbackEntry, Translation

    w = _text_feedback_world()
    voice = FeedbackEntry(
        questionId=w.text_q,
        answerKey=[AnswerOption(key="text", translations=[Translation(language="en", text=" ")])],
        date=datetime(2026, 12, 2),
        audio_url="https://example.org/a.webm",
    )
    _plan_log(w, w.a, w.en, [_text_entry(w.text_q, "  ", datetime(2026, 12, 1)), voice])

    feedback = _text_feedback(str(w.en.id))

    assert [(f["text"], f["audio_url"]) for f in feedback] == [("", "https://example.org/a.webm")]


def test_text_feedback_patient_id_limits_to_that_patient():
    w = _text_feedback_world()
    _plan_log(w, w.a, w.en, [_text_entry(w.text_q, "from A", datetime(2026, 12, 1))])
    _plan_log(w, w.b, w.en, [_text_entry(w.text_q, "from B", datetime(2026, 12, 2))])

    assert [f["text"] for f in _text_feedback(str(w.en.id), patient_id=str(w.a.id))] == ["from A"]
    assert [f["text"] for f in _text_feedback(str(w.en.id), patient_id=w.b.patient_code)] == ["from B"]


def test_text_feedback_unknown_intervention_or_patient_is_404():
    w = _text_feedback_world()
    assert client.get("/api/interventions/not-an-id/text-feedback/").status_code == 404
    assert client.get(f"/api/interventions/{ObjectId()}/text-feedback/").status_code == 404
    resp = client.get(f"/api/interventions/{w.en.id}/text-feedback/", {"patient_id": "nobody"})
    assert resp.status_code == 404


def test_text_feedback_makes_a_relative_audio_url_absolute():
    from django.test import override_settings

    w = _text_feedback_world()
    _plan_log(w, w.a, w.en, [_text_entry(w.text_q, "spoken", datetime(2026, 12, 1), audio_url="/media/audio/a.webm")])
    _plan_log(
        w, w.b, w.en, [_text_entry(w.text_q, "full", datetime(2026, 12, 2), audio_url="https://cdn.example.org/b.webm")]
    )

    with override_settings(MEDIA_HOST="https://media.example.org"):
        feedback = _text_feedback(str(w.en.id))

    assert [f["audio_url"] for f in feedback] == [
        "https://cdn.example.org/b.webm",
        "https://media.example.org/media/audio/a.webm",
    ]


def test_text_feedback_without_own_date_uses_the_log_day_in_local_time():
    from core.models import PatientInterventionLogs

    w = _text_feedback_world()
    # Log dates are naive Zurich time: midnight on 1 July is 22:00 UTC the day before.
    log = _plan_log(w, w.a, w.en, [_text_entry(w.text_q, "undated", datetime(2026, 7, 1, 9))])
    log.update(set__date=datetime(2026, 7, 1))
    PatientInterventionLogs._get_collection().update_one({"_id": log.id}, {"$unset": {"feedback.0.date": ""}})

    assert [f["date"] for f in _text_feedback(str(w.en.id))] == ["2026-06-30T22:00:00+00:00"]


def test_text_feedback_limited_to_accessible_patients():
    from django.test import override_settings
    from rest_framework.test import APIRequestFactory, force_authenticate

    from core.views.recomendation_views import list_intervention_text_feedback

    w = _text_feedback_world()
    w.a.update(set__clinic="Inselspital")
    w.b.update(set__clinic="Bern")
    _plan_log(w, w.a, w.en, [_text_entry(w.text_q, "from clinic A", datetime(2026, 12, 1))])
    _plan_log(w, w.b, w.en, [_text_entry(w.text_q, "from clinic B", datetime(2026, 12, 2))])
    th_user = User(username=f"th-{ObjectId()}", role="Therapist", createdAt=datetime.now(), isActive=True).save()
    Therapist(userId=th_user, clinics=["Inselspital"], projects=[]).save()
    admin = User(username=f"ad-{ObjectId()}", role="Admin", createdAt=datetime.now(), isActive=True).save()

    def call(caller, params=None):
        request = APIRequestFactory().get("/", params or {})
        force_authenticate(request, user=SimpleNamespace(is_authenticated=True, id=str(caller.id)))
        with override_settings(TESTING=False):
            return list_intervention_text_feedback(request, str(w.en.id))

    def texts(caller, params=None):
        return sorted(f["text"] for f in json.loads(call(caller, params).content)["feedback"])

    assert texts(th_user) == ["from clinic A"]
    assert texts(admin) == ["from clinic A", "from clinic B"]
    assert texts(th_user, {"patient_id": str(w.a.id)}) == ["from clinic A"]
    assert call(th_user, {"patient_id": str(w.b.id)}).status_code == 403
    assert call(w.a.userId).status_code == 403

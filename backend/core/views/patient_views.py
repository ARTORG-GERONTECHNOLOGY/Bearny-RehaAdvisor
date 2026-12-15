import datetime
import datetime as dt
import json
import logging
import math
import os
import random
import re
import tempfile
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import urljoin

import speech_recognition as sr
from bson import ObjectId
from django.conf import settings
from django.core.files.storage import default_storage
from django.http import JsonResponse
from django.utils import timezone
from mongoengine.errors import DoesNotExist, NotUniqueError
from mongoengine.queryset.visitor import Q
from pydub import AudioSegment
from pydub.utils import which as pd_which
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated

from core.models import Logs  # Ensure this includes action, userId, userAgent, details
from core.models import (
    AnswerOption,
    FeedbackEntry,
    FeedbackQuestion,
    GeneralFeedback,
    GoogleHealthData,
    Intervention,
    InterventionAssignment,
    LibraryInterventionLogs,
    Patient,
    PatientICFRating,
    PatientInterventionLogs,
    PatientVitals,
    RehabilitationPlan,
    Therapist,
    Translation,
    User,
)
from core.permissions import _caller_user, can_access_patient, is_self, is_self_or_admin
from core.views.fitbit_sync import fetch_fitbit_today_for_user
from core.views.wearable_utils import fetch_merged_wearable_records, local_day_bounds
from utils.interventions import (
    _canonical_assignment_for,
    _get_star_q_ids,
    _plan_assignments_for,
    _safe_intervention,
    _star_rating_value,
    _variant_ids_by_external_id,
    _variant_ids_for_external_id,
)
from utils.scheduling import due_day_start, split_occurrences
from utils.utils import (
    _adherence,
    convert_to_serializable,
    generate_custom_id,
    generate_repeat_dates,
    get_labels,
    sanitize_text,
    serialize_datetime,
)

logger = logging.getLogger(__name__)  # Fallback to file-based logger if needed

# How far ahead add and modify may book once a plan's end date has passed (or is missing): about 6 months.
EXPIRED_PLAN_BOOKING_WINDOW = timedelta(days=183)

FILE_TYPE_FOLDERS = {
    "mp4": "videos",
    "mp3": "audio",
    "jpg": "images",
    "png": "images",
    "pdf": "documents",
}
FFMPEG_OK = bool(pd_which("ffmpeg") and pd_which("ffprobe"))

_VIDEO_UPLOAD_NOTE_PREFIX = "Video uploaded at "


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def submit_patient_feedback(request):
    """
    POST /api/patients/feedback/questionaire/
    Handles submission of patient feedback with optional video/audio input.

    Supports optional 'date' (YYYY-MM-DD) from FE to save feedback to that day (past/today).
    With 'source=library' intervention feedback goes to that day's LibraryInterventionLogs entry.
    """

    try:
        user_id = request.POST.get("userId")
        intervention_id = request.POST.get("interventionId", None)

        # ✅ NEW: date from frontend (YYYY-MM-DD)
        date_str = request.POST.get("date")  # optional

        if not user_id:
            return JsonResponse({"error": "Missing userId"}, status=400)

        # Before any upload handling, so refused callers can't store files or spend transcription quota.
        try:
            patient = Patient.objects.get(userId=ObjectId(user_id))
        except Patient.DoesNotExist:
            return JsonResponse({"error": "Patient not found."}, status=404)
        if not can_access_patient(request, patient, allow_self=True):
            return _forbidden_patient()
        # Library feedback is what the patient chose to do themselves; refused before any upload is stored.
        from_library = bool(intervention_id) and request.POST.get("source") == "library"
        if from_library and not is_self(request, patient.userId.id):
            return _forbidden_patient()

        # --- Resolve target day (date-only) ---
        # If FE didn't send it, fallback to "today"
        if date_str:
            try:
                target_day = datetime.datetime.strptime(date_str, "%Y-%m-%d").date()
            except Exception:
                return JsonResponse({"error": "Invalid date format. Expected YYYY-MM-DD."}, status=400)
        else:
            target_day = timezone.localdate()

        # The rest of the library checks need the day and the intervention; still before any upload is stored.
        if from_library:
            if target_day > _latest_library_day():
                return JsonResponse({"error": "Library feedback can't be for a future day."}, status=400)
            library_intervention = (
                Intervention.objects(id=ObjectId(intervention_id)).first()
                if ObjectId.is_valid(intervention_id)
                else None
            )
            if library_intervention is None or _hidden_from_library(library_intervention, patient):
                return JsonResponse({"error": "Intervention not found."}, status=404)

        # Naive local day bounds, matching how PatientInterventionLogs store dates (see
        # mark_intervention_completed). Converting to UTC here shifts the window off the stored values.
        day_start = datetime.datetime.combine(target_day, datetime.time.min)
        day_end = datetime.datetime.combine(target_day, datetime.time.max)

        recognizer = sr.Recognizer()
        recognizer.operation_timeout = 30  # per network call; a hung one would hold a gunicorn thread
        answers = {}

        # =========================
        # FILE answers (audio/video)
        # =========================
        for key, upload in request.FILES.items():
            ct = upload.content_type or ""
            ts = timezone.now().strftime("%Y%m%d%H%M%S")

            # --- Video (unchanged) ---
            if ct.startswith("video/"):
                # Never stored for the library: no log there would point to it, so it could never expire.
                if from_library:
                    continue
                ext = upload.name.rsplit(".", 1)[-1].lower()
                fname = f"{ts}_{upload.name}"
                path = default_storage.save(f"video_feedback/{fname}", upload)
                url = f"{settings.MEDIA_HOST}{default_storage.url(path)}"
                logger.info(f"[submit_patient_feedback] Saved video to {path}")

                normalized_key = re.sub(r"_(video)$", "", key)
                answers[normalized_key] = {
                    "video_url": url,
                    "uploaded_at": timezone.now(),
                }
                continue

            # --- Audio (robust) ---
            ext = upload.name.rsplit(".", 1)[-1].lower()
            folder = FILE_TYPE_FOLDERS.get(ext, "audio")
            fname = f"{ts}_{upload.name}"
            saved_path = default_storage.save(os.path.join(folder, fname), upload)
            public_url = f"{settings.MEDIA_HOST}{default_storage.url(saved_path)}"
            logger.info(f"[submit_patient_feedback] Saved raw audio to {saved_path}")

            normalized_key = re.sub(r"_(audio|file|voice|recording)$", "", key)

            transcription = ""
            converted_ok = False
            try:
                if ext in {"wav", "flac", "aiff", "aif"}:
                    with default_storage.open(saved_path, "rb") as f:
                        with sr.AudioFile(f) as source:
                            audio_data = recognizer.record(source)
                            transcription = recognizer.recognize_google(audio_data)
                    converted_ok = True
                elif FFMPEG_OK:
                    with tempfile.NamedTemporaryFile(delete=False, suffix=f".{ext}") as tmp_in:
                        for chunk in default_storage.open(saved_path).chunks():
                            tmp_in.write(chunk)
                        tmp_in_path = tmp_in.name

                    wav_path = tmp_in_path + ".wav"
                    try:
                        AudioSegment.from_file(tmp_in_path).export(wav_path, format="wav")
                        with sr.AudioFile(wav_path) as source:
                            audio_data = recognizer.record(source)
                            transcription = recognizer.recognize_google(audio_data)
                        converted_ok = True
                    except Exception as e:
                        logger.error(
                            "[submit_patient_feedback] ffmpeg/pydub conversion failed for %s: %s",
                            key,
                            e,
                            exc_info=True,
                        )
                    finally:
                        try:
                            os.remove(tmp_in_path)
                        except Exception:
                            pass
                        try:
                            os.remove(wav_path)
                        except Exception:
                            pass
                else:
                    logger.warning(
                        "[submit_patient_feedback] ffmpeg not available; skipping transcription for %s",
                        key,
                    )
            except (ValueError, sr.UnknownValueError, sr.RequestError, TimeoutError) as e:
                logger.warning("[submit_patient_feedback] Transcription failed for %s: %r", key, e)
            except Exception:
                logger.exception("[submit_patient_feedback] Unexpected transcription error for %s", key)

            answers[normalized_key] = {
                "file_path": saved_path,
                "audio_url": public_url,
                "transcription": transcription,
                "converted_ok": converted_ok,
            }

        # =========================
        # Plain-text answers
        # =========================
        for key, val in request.POST.items():
            # ✅ include "date" in skip keys so it doesn't become an answer
            if key in ("userId", "interventionId", "date", "source"):
                continue
            if key not in answers:
                try:
                    answers[key] = json.loads(val)
                except Exception:
                    answers[key] = val

        logger.info(f"[submit_patient_feedback] Collected answers: {answers}")
        if not answers:
            return JsonResponse({"error": "No feedback responses provided"}, status=400)

        # =========================
        # INTERVENTION feedback path
        # =========================
        if intervention_id:
            # Already loaded and checked for the library above.
            intervention = (
                library_intervention
                if from_library
                else Intervention.objects.filter(id=ObjectId(intervention_id)).first()
            )
            if not intervention:
                return JsonResponse({"error": "Intervention not found."}, status=404)

            if from_library:
                log = _library_log_for_day(patient, intervention, target_day)
                canonical_intervention = log.interventionId
            else:
                plan = RehabilitationPlan.objects(patientId=patient).first()
                if not plan:
                    return JsonResponse({"error": "Rehabilitation plan not found."}, status=404)

                # Resolve via the plan's assignment: a translated variant must land on completion's log.
                _, canonical_intervention, variant_ids = _resolve_plan_assignment(plan, intervention)

                # ✅ use target_day bounds, NOT "today"
                # Scoped, windowed and ordered exactly like mark_intervention_completed, so feedback lands
                # on the very log that endpoint keeps for the day rather than a same-day duplicate.
                log = (
                    PatientInterventionLogs.objects(
                        userId=patient,
                        rehabilitationPlanId=plan,
                        interventionId__in=variant_ids,
                        date__gte=day_start,
                        date__lte=day_end,
                    )
                    .order_by("-date")
                    .first()
                )

                if not log:
                    # ✅ log.date should be within the target day
                    log = PatientInterventionLogs(
                        userId=patient,
                        interventionId=canonical_intervention,
                        rehabilitationPlanId=plan,
                        date=day_start,  # keep consistent day anchor
                        status=[],
                        feedback=[],
                        comments="",
                    )

            for qkey, answer_val in answers.items():
                # keep your special video handling
                # Library logs carry no video; a hand-made video answer is dropped, not attached.
                if qkey == "video_example" and from_library:
                    continue
                if qkey == "video_example" and isinstance(answer_val, dict) and "video_url" in answer_val:
                    log.video_url = answer_val["video_url"]
                    log.video_expired = False
                    # Replace, don't append-with-a-dedup-guard: video_url is always overwritten too.
                    other_lines = [
                        ln for ln in (log.comments or "").splitlines() if not ln.startswith(_VIDEO_UPLOAD_NOTE_PREFIX)
                    ]
                    note = f"{_VIDEO_UPLOAD_NOTE_PREFIX}{answer_val['uploaded_at']:%Y-%m-%d %H:%M}"
                    log.comments = "\n".join(other_lines + [note]).strip()
                    continue

                qobj = FeedbackQuestion.objects.filter(questionKey=qkey).first()
                if not qobj:
                    logger.warning(
                        "[submit_patient_feedback] No FeedbackQuestion found for key: %s",
                        qkey,
                    )
                    continue

                entry_kwargs = {
                    "questionId": qobj,
                    "date": timezone.now(),
                }

                opts = []
                comment = ""

                if isinstance(answer_val, dict) and ("audio_url" in answer_val or "transcription" in answer_val):
                    text_ans = (answer_val.get("transcription") or "").strip()
                    comment = f"Audio saved at {answer_val.get('file_path')}"

                    # ensure at least one option exists
                    opts = [
                        AnswerOption(
                            key="text",
                            translations=[Translation(language="en", text=text_ans or " ")],
                        )
                    ]
                    entry_kwargs["audio_url"] = answer_val.get("audio_url")

                elif isinstance(answer_val, list):
                    for v in answer_val:
                        opt = next((o for o in qobj.possibleAnswers if o.key == v), None)
                        opts.append(
                            opt
                            if opt
                            else AnswerOption(
                                key=str(v),
                                translations=[Translation(language="en", text=str(v))],
                            )
                        )
                else:
                    v = str(answer_val)
                    opt = next((o for o in qobj.possibleAnswers if o.key == v), None)
                    opts = [opt if opt else AnswerOption(key=v, translations=[Translation(language="en", text=v)])]

                entry_kwargs["answerKey"] = opts
                entry_kwargs["comment"] = comment
                log.feedback.append(FeedbackEntry(**entry_kwargs))

            log.updatedAt = timezone.now()
            # Collapse the day onto one variant, so duplicate logs stop accumulating per language.
            log.interventionId = canonical_intervention
            if from_library:
                _save_library_log(log)
            else:
                log.save()

        # =========================
        # HEALTHSTATUS feedback path
        # =========================
        else:
            for qkey, answer_val in answers.items():
                qobj = FeedbackQuestion.objects.filter(questionKey=qkey, questionSubject="Healthstatus").first()
                if not qobj:
                    continue

                if isinstance(answer_val, dict):
                    text_ans = (answer_val.get("transcription") or "").strip()
                    notes = f"Audio saved at {answer_val.get('file_path')}"
                elif isinstance(answer_val, list):
                    text_ans = answer_val[0].strip() if answer_val else ""
                    notes = ""
                else:
                    text_ans = str(answer_val).strip()
                    notes = ""

                if text_ans.startswith("[") and text_ans.endswith("]"):
                    try:
                        text_ans = json.loads(text_ans)[0]
                    except Exception:
                        text_ans = text_ans.strip("[]").strip("'").strip('"')

                opt_match = next((opt for opt in qobj.possibleAnswers if opt.key == text_ans), None)
                translations = opt_match.translations if opt_match else [Translation(language="en", text=text_ans)]

                entry = FeedbackEntry(
                    questionId=qobj,
                    answerKey=[AnswerOption(key=text_ans, translations=translations)],
                    comment=notes,
                    date=timezone.now(),
                )

                rating = PatientICFRating(
                    questionId=qobj,
                    patientId=patient,
                    icfCode=qobj.icfCode,
                    # Naive local, like the day bounds above: the health-overview readers render
                    # this value as stored, so an aware one comes back shifted into the day before.
                    date=day_start,
                    rating=int(text_ans) if text_ans.isdigit() else None,
                    notes=notes,
                    feedback_entries=[entry],
                )
                rating.save()

        try:
            Logs(
                userId=patient.userId,
                action="QUESTIONNAIRE_SUBMIT",
                actor_role="Patient",
                patient=patient,
                details=f"intervention_id={intervention_id} date={target_day.isoformat()}",
            ).save()
        except Exception:
            pass

        return JsonResponse({"message": "Feedback submitted successfully"}, status=200)

    except Exception:
        logger.exception("Unexpected error in submit_patient_feedback")
        return JsonResponse({"error": "Internal server error"}, status=500)


def _merge_duplicate_logs(keep, others):
    """Fold same-day duplicate logs into `keep`. Does not delete them - see _discard_merged_logs.

    Every field has to come across, not just status and feedback: the day query spans an
    intervention's language variants, so a video or note recorded under one variant would
    otherwise be lost when the patient completes the day under another.
    """
    keep.status = list(dict.fromkeys((keep.status or []) + [s for l in others for s in (l.status or [])]))

    merged_feedback = list(keep.feedback or [])
    for l in others:
        merged_feedback.extend(l.feedback or [])
    keep.feedback = merged_feedback

    for l in others:
        other_video = getattr(l, "video_url", None)
        if other_video and not getattr(keep, "video_url", None):
            keep.video_url = other_video
            keep.video_expired = bool(getattr(l, "video_expired", False))
        elif other_video and other_video != keep.video_url:
            # video_url holds one value, so a second, different video can't move there too - logged
            # rather than written into comments, which the therapist reads as the patient's caption.
            logger.warning(
                "[_merge_duplicate_logs] Discarding a second video on merge (log=%s, kept=%s): %s",
                l.id,
                keep.id,
                other_video,
            )
            # l's own "Video uploaded at" line now describes a video that's gone, so drop it before
            # the general comment merge below folds l's remaining text into keep.
            if l.comments:
                l.comments = "\n".join(
                    ln for ln in l.comments.splitlines() if not ln.startswith(_VIDEO_UPLOAD_NOTE_PREFIX)
                ).strip()
        if not getattr(keep, "assistance", None) and getattr(l, "assistance", None):
            keep.assistance = l.assistance
        extra = (getattr(l, "comments", "") or "").strip()
        if extra and extra not in (keep.comments or ""):
            keep.comments = f"{(keep.comments or '').rstrip()}\n{extra}".strip()


def _discard_merged_logs(others):
    """Delete logs whose content has been merged elsewhere.

    Only ever called after the log holding that content is saved: dropping the originals first
    would lose a merged video or note outright if the save then failed.
    """
    for l in others:
        try:
            l.delete()
        except Exception:
            logger.warning("[_discard_merged_logs] Could not delete duplicate log %s", l.id, exc_info=True)


def _library_day_logs(patient, intervention, day):
    """The patient's library logs for any language variant of this intervention on a local day, newest first."""
    variant_ids = _variant_ids_for_external_id(getattr(intervention, "external_id", None)) or [intervention.id]
    return list(
        LibraryInterventionLogs.objects(
            userId=patient,
            interventionId__in=variant_ids,
            date__gte=datetime.datetime.combine(day, datetime.time.min),
            date__lte=datetime.datetime.combine(day, datetime.time.max),
        ).order_by("-date")
    )


def _library_log_for_day(patient, intervention, day):
    """That day's library log, or a new unsaved one anchored on local midnight."""
    logs = _library_day_logs(patient, intervention, day)
    if logs:
        return logs[0]
    return LibraryInterventionLogs(
        userId=patient,
        interventionId=intervention,
        date=datetime.datetime.combine(day, datetime.time.min),
        status=[],
        feedback=[],
    )


def _latest_library_day():
    """Today in Zurich plus one day: the app sends the device's date, which can be a day ahead east of Zurich."""
    return timezone.localdate() + timedelta(days=1)


def _hidden_from_library(intervention, patient) -> bool:
    """Another patient's private intervention: the patient never sees it, so can't complete or rate it."""
    return bool(getattr(intervention, "is_private", False)) and not _is_private_to(intervention, patient)


def _save_library_log(log):
    """Saves a day's library log; if a racing request inserted that day first, merges into its log."""
    try:
        log.save()
    except NotUniqueError:
        existing = LibraryInterventionLogs.objects(
            userId=log.userId, interventionId=log.interventionId, date=log.date
        ).first()
        if existing is None:
            raise
        existing.status = sorted(set(existing.status or []) | set(log.status or []))
        existing.feedback = (existing.feedback or []) + (log.feedback or [])
        existing.updatedAt = timezone.now()
        existing.save()


def _set_library_completion(request, patient, intervention, date_str, completed: bool):
    """Marks or unmarks a library completion for one day. Never touches the plan or its logs."""
    # Only the patient: this records what they chose to do themselves.
    if not is_self(request, patient.userId.id):
        return _forbidden_patient()
    if _hidden_from_library(intervention, patient):
        return JsonResponse({"error": "Intervention not found"}, status=404)
    if date_str:
        try:
            day = datetime.date.fromisoformat(str(date_str))
        except ValueError:
            return JsonResponse({"error": "Invalid date. Expected YYYY-MM-DD."}, status=400)
    else:
        day = timezone.localdate()
    # Undoing stays possible for any day, so a wrong entry can still be removed.
    if completed and day > _latest_library_day():
        return JsonResponse({"error": "A library completion can't be for a future day."}, status=400)

    if completed:
        log = _library_log_for_day(patient, intervention, day)
        if "completed" not in (log.status or []):
            log.status = (log.status or []) + ["completed"]
        log.updatedAt = timezone.now()
        _save_library_log(log)
    else:
        logs = _library_day_logs(patient, intervention, day)
        if not logs:
            return JsonResponse({"message": "No completion log for this day"}, status=200)
        for log in logs:
            log.status = [s for s in (log.status or []) if s != "completed"]
            # A rating is content the patient produced; undoing the completion keeps it.
            if log.feedback:
                log.updatedAt = timezone.now()
                log.save()
            else:
                log.delete()

    Logs(
        userId=patient.userId,
        action="INTERVENTION_COMPLETE" if completed else "INTERVENTION_UNCOMPLETE",
        actor_role="Patient",
        patient=patient,
        details=f"intervention_id={intervention.external_id} intervention={intervention.title} date={day.isoformat()} source=library",
    ).save()
    message = "Marked as completed successfully" if completed else "Unmarked successfully"
    return JsonResponse({"message": message}, status=200)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def mark_intervention_completed(request):
    """
    POST /api/interventions/complete/
    Body: { patient_id, intervention_id, date?: 'YYYY-MM-DD', source?: 'library' }  # date optional; defaults to TODAY (local)
    Ensures only ONE log per (patient, rehab_plan, intervention, day) exists.
    With source='library' the completion goes to LibraryInterventionLogs instead and needs no plan.

    Date storage:
    - Logs are stored with a *naive local* datetime (no UTC conversion).
      Storing UTC midnight of a local day would shift the date backward for
      positive-offset timezones (e.g. UTC+2: local midnight = 22:00 UTC the
      *previous* day), causing an off-by-one-day bug.
    - When the target day matches a scheduled datetime in the rehabilitation
      plan the exact scheduled time is used so back-dated completions align
      with the original session time.
    - Querying uses the naive local day window [00:00, 23:59:59] to remain
      consistent with the stored values.
    """
    try:
        data = json.loads(request.body or "{}")
        patient_id = data.get("patient_id")
        intervention_id = data.get("intervention_id")
        target_date_str = data.get("date")  # optional YYYY-MM-DD
        assistance = data.get("assistance")  # "alone" or "with_help"
        if assistance not in ("alone", "with_help"):
            assistance = None

        if not patient_id or not intervention_id:
            return JsonResponse({"error": "Missing patient_id or intervention_id"}, status=400)

        # Resolve entities
        patient = Patient.objects.get(userId=ObjectId(patient_id))

        if not can_access_patient(request, patient, allow_self=True):
            return _forbidden_patient()

        intervention = Intervention.objects.get(pk=ObjectId(intervention_id))
        if data.get("source") == "library":
            return _set_library_completion(request, patient, intervention, target_date_str, completed=True)
        rehab_plan = RehabilitationPlan.objects(patientId=patient).first()
        if not rehab_plan:
            return JsonResponse({"error": "Rehabilitation plan not found for this patient"}, status=404)

        # -----------------------------
        # 1) Resolve target DAY in LOCAL timezone (date-only)
        # -----------------------------
        if target_date_str:
            try:
                target_day = datetime.date.fromisoformat(str(target_date_str))
            except Exception:
                return JsonResponse({"error": "Invalid date. Expected YYYY-MM-DD."}, status=400)
        else:
            target_day = timezone.localdate()

        # Naive local day boundaries — no UTC conversion to avoid day-shift.
        day_start = datetime.datetime.combine(target_day, datetime.time.min)
        day_end = datetime.datetime.combine(target_day, datetime.time.max)

        # -----------------------------
        # 2) Determine the log date to store.
        #    Prefer the exact scheduled datetime from the rehabilitation plan
        #    so that back-dated completions preserve the original session time.
        #    Fall back to local midnight of target_day when no scheduled entry
        #    matches (e.g. ad-hoc completion not on the planned calendar).
        # -----------------------------
        log_date = day_start  # default: local midnight of target_day
        assignments, canonical_intervention, variant_ids = _resolve_plan_assignment(rehab_plan, intervention)

        # Across every assignment for this intervention, since a legacy plan holding it twice shows
        # the union of their sessions and the completed day may sit on either one.
        for sched_dt in (d for a in assignments for d in (a.dates or [])):
            if not isinstance(sched_dt, datetime.datetime):
                continue
            # Naive local, matching how this endpoint stores log dates. Resolved through UTC like
            # _local_day, so the day matched here is the day the plan views display it on.
            sched_local = timezone.localtime(_as_aware_utc(sched_dt)).replace(tzinfo=None)
            if sched_local.date() == target_day:
                log_date = sched_local
                break

        # Fetch the day's logs across every language variant of this intervention, so a legacy
        # duplicate assignment's log is merged into one rather than joined by a second one.
        logs_qs = PatientInterventionLogs.objects(
            userId=patient,
            rehabilitationPlanId=rehab_plan,
            interventionId__in=variant_ids,
            date__gte=day_start,
            date__lte=day_end,
        ).order_by("-date")

        logs = list(logs_qs)

        if logs:
            keep = logs[0]
            duplicates = logs[1:]
            _merge_duplicate_logs(keep, duplicates)

            # ensure completed
            if "completed" not in (keep.status or []):
                keep.status = (keep.status or []) + ["completed"]

            keep.updatedAt = timezone.now()

            # Normalise stored date and interventionId to the canonical values for this day
            keep.date = log_date
            keep.interventionId = canonical_intervention

            if assistance is not None:
                keep.assistance = assistance

            keep.save()
            _discard_merged_logs(duplicates)

            Logs(
                userId=patient.userId,
                action="INTERVENTION_COMPLETE",
                actor_role="Patient",
                patient=patient,
                details=f"intervention_id={canonical_intervention.external_id} intervention={canonical_intervention.title} date={target_day.isoformat()}",
            ).save()

            return JsonResponse({"message": "Marked as completed successfully"}, status=200)

        # No log yet → create ONE canonical log for that day
        log = PatientInterventionLogs(
            userId=patient,
            interventionId=canonical_intervention,
            rehabilitationPlanId=rehab_plan,
            date=log_date,  # naive local datetime (scheduled time or midnight)
            status=["completed"],
            feedback=[],
            comments="",
            assistance=assistance,
        )
        log.save()

        Logs(
            userId=patient.userId,
            action="INTERVENTION_COMPLETE",
            actor_role="Patient",
            patient=patient,
            details=f"intervention_id={canonical_intervention.external_id} intervention={canonical_intervention.title} date={target_day.isoformat()}",
        ).save()

        return JsonResponse({"message": "Marked as completed successfully"}, status=200)

    except Patient.DoesNotExist:
        return JsonResponse({"error": "Patient not found"}, status=404)
    except Intervention.DoesNotExist:
        return JsonResponse({"error": "Intervention not found"}, status=404)
    except Exception:
        logger.error("[mark_intervention_completed] Unexpected error", exc_info=True)
        return JsonResponse({"error": "Internal server error."}, status=500)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def unmark_intervention_completed(request):
    """
    POST /api/interventions/uncomplete/
    Body: { patient_id, intervention_id, date: 'YYYY-MM-DD', source?: 'library' }

    Removes 'completed' for that day and also cleans duplicates.

    Uses a naive local day window [00:00, 23:59:59] to find logs, consistent
    with how mark_intervention_completed stores them (no UTC conversion).
    """
    try:
        data = json.loads(request.body or "{}")
        patient_id = data.get("patient_id")
        intervention_id = data.get("intervention_id")
        target_date_str = data.get("date")

        if not patient_id or not intervention_id or not target_date_str:
            return JsonResponse(
                {"error": "Missing required fields (patient_id, intervention_id, date)"},
                status=400,
            )

        patient = Patient.objects.get(userId=ObjectId(patient_id))
        if not can_access_patient(request, patient, allow_self=True):
            return _forbidden_patient()
        intervention = Intervention.objects.get(pk=ObjectId(intervention_id))
        if data.get("source") == "library":
            return _set_library_completion(request, patient, intervention, target_date_str, completed=False)
        rehab_plan = RehabilitationPlan.objects(patientId=patient).first()
        if not rehab_plan:
            return JsonResponse({"error": "Rehabilitation plan not found for this patient"}, status=404)

        # -----------------------------
        # 1) Parse target DAY (date-only) in local timezone
        # -----------------------------
        try:
            target_day = datetime.date.fromisoformat(str(target_date_str))
        except Exception:
            return JsonResponse({"error": "Invalid date. Expected YYYY-MM-DD."}, status=400)

        # Naive local day boundaries — consistent with mark_intervention_completed storage
        day_start = datetime.datetime.combine(target_day, datetime.time.min)
        day_end = datetime.datetime.combine(target_day, datetime.time.max)

        # Across every language variant, so a log the plan views display is one we can also clear.
        _, canonical_intervention, variant_ids = _resolve_plan_assignment(rehab_plan, intervention)

        logs_qs = PatientInterventionLogs.objects(
            userId=patient,
            rehabilitationPlanId=rehab_plan,
            interventionId__in=variant_ids,
            date__gte=day_start,
            date__lte=day_end,
        ).order_by("-date")

        logs = list(logs_qs)
        if not logs:
            return JsonResponse({"message": "No completion log for this day"}, status=200)

        # ✅ keep newest, merge others, delete duplicates
        keep = logs[0]
        duplicates = logs[1:]
        _merge_duplicate_logs(keep, duplicates)

        keep.status = [s for s in (keep.status or []) if str(s).lower() != "completed"]
        # Assistance describes how much help the session needed, so it goes with the completion
        # being retracted. Leaving it would silently reattach to the next completion, which does
        # not send the field unless the patient picks one.
        keep.assistance = None
        keep.updatedAt = timezone.now()

        # Delete log if nothing remains after uncomplete, else normalise and save. A video or a
        # comment is content the patient produced, not a property of the completion: undoing a
        # completion tap must not take either with it.
        if (
            not keep.status
            and not keep.feedback
            and not getattr(keep, "video_url", None)
            and not (keep.comments or "").strip()
        ):
            keep.delete()
        else:
            # Collapse the day onto one variant, so duplicate logs stop accumulating per language.
            keep.interventionId = canonical_intervention
            keep.save()

        _discard_merged_logs(duplicates)

        Logs(
            userId=patient.userId,
            action="INTERVENTION_UNCOMPLETE",
            actor_role="Patient",
            patient=patient,
            details=f"intervention_id={canonical_intervention.external_id} intervention={canonical_intervention.title} date={target_day.isoformat()}",
        ).save()

        return JsonResponse({"message": "Unmarked successfully"}, status=200)

    except Patient.DoesNotExist:
        return JsonResponse({"error": "Patient not found"}, status=404)
    except Intervention.DoesNotExist:
        return JsonResponse({"error": "Intervention not found"}, status=404)
    except Exception:
        logger.error("[unmark_intervention_completed] Unexpected error", exc_info=True)
        return JsonResponse({"error": "Internal server error."}, status=500)


# -----------------------------
# Helpers
# -----------------------------


def _as_str(v, default=""):
    return v if isinstance(v, str) else default


def _as_list(v):
    return v if isinstance(v, list) else []


def _abs_media_url(path_or_url: str) -> str:
    """
    Convert relative media paths into absolute URLs.
    Safely handles:
      - None
      - already-absolute URLs
      - weird types (e.g., BaseList)
    """
    try:
        s = _as_str(path_or_url, "").strip()
        if not s:
            return ""
        if s.startswith("http://") or s.startswith("https://"):
            return s

        # MEDIA_URL might be "/media/" and MEDIA_HOST "https://dev..."
        from django.conf import settings

        base = getattr(settings, "MEDIA_HOST", "").rstrip("/") + "/"
        media_url = getattr(settings, "MEDIA_URL", "/media/").lstrip("/")
        # If the incoming string already contains media_url, don't double it
        if s.startswith(media_url):
            return urljoin(base, s)
        return urljoin(base, f"{media_url.rstrip('/')}/{s.lstrip('/')}")
    except Exception:
        return ""


def _serialize_media_list(intervention) -> list:
    """
    Supports new model: intervention.media is list of dicts/embedded docs
    Also supports legacy: intervention.media_file / intervention.link / intervention.media_url
    """
    try:
        media = getattr(intervention, "media", None)
        out = []

        # New list
        if isinstance(media, list):
            for m in media:
                if not m:
                    continue
                # dict or embedded doc
                kind = getattr(m, "kind", None) if not isinstance(m, dict) else m.get("kind")
                media_type = (
                    getattr(m, "media_type", None)
                    if not isinstance(m, dict)
                    else m.get("media_type") or m.get("mediaType")
                )
                provider = getattr(m, "provider", None) if not isinstance(m, dict) else m.get("provider")
                title = getattr(m, "title", None) if not isinstance(m, dict) else m.get("title")
                url = getattr(m, "url", None) if not isinstance(m, dict) else m.get("url")
                embed_url = (
                    getattr(m, "embed_url", None)
                    if not isinstance(m, dict)
                    else m.get("embed_url") or m.get("embedUrl")
                )
                file_path = (
                    getattr(m, "file_path", None)
                    if not isinstance(m, dict)
                    else m.get("file_path") or m.get("filePath")
                )
                mime = getattr(m, "mime", None) if not isinstance(m, dict) else m.get("mime")
                thumbnail = getattr(m, "thumbnail", None) if not isinstance(m, dict) else m.get("thumbnail")

                fp_str = file_path if isinstance(file_path, str) or file_path is None else str(file_path)
                row = {
                    "kind": _as_str(kind, ""),
                    "media_type": _as_str(media_type, ""),
                    "provider": (provider if isinstance(provider, str) or provider is None else str(provider)),
                    "title": (title if isinstance(title, str) or title is None else str(title)),
                    "url": (_abs_media_url(url) if isinstance(url, str) else (url or None)),
                    "embed_url": (embed_url if isinstance(embed_url, str) or embed_url is None else str(embed_url)),
                    "file_path": fp_str,
                    "file_url": (_abs_media_url(fp_str) if kind == "file" and fp_str else None),
                    "mime": (mime if isinstance(mime, str) or mime is None else str(mime)),
                    "thumbnail": (_abs_media_url(thumbnail) if isinstance(thumbnail, str) else (thumbnail or None)),
                }
                # keep only meaningful ones
                if row["kind"] or row["url"] or row["file_path"]:
                    out.append(row)

        if out:
            return out

        # Legacy fallbacks
        link = _as_str(getattr(intervention, "link", ""), "").strip()
        media_file = _as_str(getattr(intervention, "media_file", ""), "").strip()
        media_url = _as_str(getattr(intervention, "media_url", ""), "").strip()
        legacy = []

        if link:
            legacy.append(
                {
                    "kind": "external",
                    "media_type": "website",
                    "provider": "website",
                    "title": getattr(intervention, "title", ""),
                    "url": link,
                    "embed_url": None,
                    "file_path": None,
                    "file_url": None,
                    "mime": None,
                    "thumbnail": None,
                }
            )
        if media_url:
            legacy.append(
                {
                    "kind": "external",
                    "media_type": "website",
                    "provider": "website",
                    "title": getattr(intervention, "title", ""),
                    "url": _abs_media_url(media_url),
                    "embed_url": None,
                    "file_path": None,
                    "file_url": None,
                    "mime": None,
                    "thumbnail": None,
                }
            )
        if media_file:
            legacy.append(
                {
                    "kind": "file",
                    "media_type": "file",
                    "provider": None,
                    "title": getattr(intervention, "title", ""),
                    "url": _abs_media_url(media_file),
                    "embed_url": None,
                    "file_path": media_file,
                    "file_url": _abs_media_url(media_file),
                    "mime": None,
                    "thumbnail": None,
                }
            )

        return legacy
    except Exception:
        return []


def _serialize_feedback_entry(fb) -> dict | None:
    """
    Serializes FeedbackEntry into FE-friendly format.
    Handles answerKey stored as list[AnswerOption] or list[str] etc.
    """
    try:
        q = getattr(fb, "questionId", None)
        if not q:
            return None

        q_trans = [
            {"language": tr.language, "text": tr.text}
            for tr in (_as_list(getattr(q, "translations", None)))
            if getattr(tr, "language", None) and getattr(tr, "text", None) is not None
        ]

        answers = []
        ak = getattr(fb, "answerKey", None)

        # ak could be list[AnswerOption] or list[str] or single
        if isinstance(ak, list):
            for opt in ak:
                if hasattr(opt, "key"):
                    answers.append(
                        {
                            "key": opt.key,
                            "translations": [
                                {"language": tr.language, "text": tr.text}
                                for tr in (_as_list(getattr(opt, "translations", None)))
                                if getattr(tr, "language", None) and getattr(tr, "text", None) is not None
                            ],
                        }
                    )
                else:
                    answers.append(
                        {
                            "key": str(opt),
                            "translations": [{"language": "en", "text": str(opt)}],
                        }
                    )
        elif ak is not None:
            answers.append({"key": str(ak), "translations": [{"language": "en", "text": str(ak)}]})

        return {
            "question": {"id": str(getattr(q, "id", "")), "translations": q_trans},
            "answer": answers,
            "comment": _as_str(getattr(fb, "comment", ""), ""),
            "audio_url": getattr(fb, "audio_url", None),
            "date": (getattr(fb, "date", None).isoformat() if getattr(fb, "date", None) else None),
        }
    except Exception:
        return None


def _completion_day_keys_from_logs(logs) -> list[str]:
    """
    Return completion dates as local day keys YYYY-MM-DD (stable for UI).

    Handles BOTH aware and naive datetimes:
      - if naive: assume current timezone (Europe/Zurich on your server)
      - then convert to localtime safely
    """
    out = set()
    tz = timezone.get_current_timezone()

    for lg in logs:
        dt = getattr(lg, "date", None)
        st = getattr(lg, "status", None)

        if not isinstance(dt, datetime.datetime):
            continue

        is_completed = False
        if isinstance(st, list):
            is_completed = any(str(x).lower() == "completed" for x in (st or []))
        elif isinstance(st, str):
            is_completed = "completed" in st.lower()

        if not is_completed:
            continue

        # ✅ make safe for localtime()
        if timezone.is_naive(dt):
            dt = timezone.make_aware(dt, tz)

        out.add(timezone.localtime(dt).date().isoformat())

    return sorted(out)


_VIEW_DETAILS_RE = re.compile(r"intervention_id=(\S+) date=(\S*)")
_RESCHEDULE_DETAILS_RE = re.compile(r"from=(\S+) to=(\S+) intervention_id=(\S+)")


def _accessed_logs(patient, since=None):
    """
    From INTERVENTION_VIEW and INTERVENTION_RESCHEDULE logs:
    ({ref -> [(session day, logged_at)]}, {external_id -> [(moved_at, from_day, to_day, mover role)]},
    {every ref opened}).
    """
    window = {"timestamp__gte": since} if since else {}
    views: dict = {}
    opened: set = set()
    # By patient, not userId: a deleted user record would crash both plan views.
    for lg in Logs.objects(patient=patient, action="INTERVENTION_VIEW", **window).only("details", "timestamp"):
        m = _VIEW_DETAILS_RE.match(lg.details or "")
        if not m or not lg.timestamp:
            continue
        opened.add(m.group(1))
        # Only an open from the plan names its session's day; a library open (no date) marks no session.
        try:
            views.setdefault(m.group(1), []).append((datetime.date.fromisoformat(m.group(2)), lg.timestamp))
        except ValueError:
            continue

    moves: dict = {}
    reschedules = Logs.objects(patient=patient, action="INTERVENTION_RESCHEDULE", **window).only(
        "details", "timestamp", "actor_role"
    )
    for lg in reschedules:
        m = _RESCHEDULE_DETAILS_RE.match(lg.details or "")
        if not m or not lg.timestamp:
            continue
        try:
            from_day = _local_day(datetime.datetime.fromisoformat(m.group(1)))
            to_day = _local_day(datetime.datetime.fromisoformat(m.group(2)))
        except ValueError:
            continue
        moves.setdefault(m.group(3), []).append((lg.timestamp, from_day, to_day, lg.actor_role))
    return views, moves, opened


def _accessed_since(plan):
    """Earliest log that can concern this plan: its creation, or its start if earlier (the start can lie ahead)."""
    bounds = [_as_aware_utc(d) for d in (getattr(plan, "createdAt", None), plan.startDate) if d]
    return min(bounds) if bounds else None


def _accessed_days(accessed_logs, intervention, variant_ids) -> set:
    """Days any variant of this intervention was opened, carried along when an opened session was rescheduled."""
    views, moves, _ = accessed_logs
    ext_id = getattr(intervention, "external_id", None)
    refs = {str(v) for v in variant_ids} | ({ext_id} if ext_id else set())
    seen = [v for r in refs for v in views.get(r, [])]

    for moved_at, from_day, to_day, _ in sorted(moves.get(ext_id, []) if ext_id else []):
        carried = [(day, at) for day, at in seen if day == from_day and at <= moved_at]
        if carried:
            # Moved, not copied: a session later put on the vacated day hasn't been opened.
            seen = [v for v in seen if v not in carried] + [(to_day, moved_at)]
    return {day for day, _ in seen}


def _patient_moved_from(accessed_logs, intervention) -> dict:
    """{current day -> day it was planned on} for sessions the patient rescheduled, following chains of moves."""
    _, moves, _ = accessed_logs
    ext_id = getattr(intervention, "external_id", None)
    origin: dict = {}
    for _, from_day, to_day, role in sorted(moves.get(ext_id, []) if ext_id else []):
        start = origin.pop(from_day, from_day)
        # A therapist's move re-plans the session, so its new day counts as planned.
        if role == "Patient" and start != to_day:
            origin[to_day] = start
        else:
            origin.pop(to_day, None)
    return origin


def _viewed_intervention_refs(accessed_logs) -> list:
    """Every intervention the patient opened, from the plan or the library, as external_ids (raw id when it has none)."""
    _, _, opened = accessed_logs
    ids = [r for r in opened if ObjectId.is_valid(r)]
    ext_by_id = {
        str(iv.id): iv.external_id for iv in Intervention.objects(id__in=ids).only("external_id") if iv.external_id
    }
    return sorted({ext_by_id.get(r, r) for r in opened})


def _intervention_meta(intervention) -> dict:
    """
    Whitelisted full intervention fields (expand as needed).
    """
    return {
        "_id": str(getattr(intervention, "id", "")),
        "external_id": getattr(intervention, "external_id", None),
        "language": getattr(intervention, "language", None),
        "provider": getattr(intervention, "provider", None),
        "title": _as_str(getattr(intervention, "title", ""), ""),
        "description": _as_str(getattr(intervention, "description", ""), ""),
        "content_type": getattr(intervention, "content_type", None),
        "input_from": getattr(intervention, "input_from", None),
        "original_language": getattr(intervention, "original_language", None),
        "primary_diagnosis": getattr(intervention, "primary_diagnosis", None),
        "aim": getattr(intervention, "aim", None),
        "topic": _as_list(getattr(intervention, "topic", None)),
        "cognitive_level": getattr(intervention, "cognitive_level", None),
        "physical_level": getattr(intervention, "physical_level", None),
        "duration_bucket": getattr(intervention, "duration_bucket", None),
        "sex_specific": getattr(intervention, "sex_specific", None),
        "where": _as_list(getattr(intervention, "where", None)),
        "setting": _as_list(getattr(intervention, "setting", None)),
        "keywords": _as_list(getattr(intervention, "keywords", None)),
        "duration": getattr(intervention, "duration", None),
        "patient_types": [
            {
                "type": pt.type,
                "diagnosis": pt.diagnosis,
                "frequency": pt.frequency,
                "include_option": pt.include_option,
            }
            for pt in (_as_list(getattr(intervention, "patient_types", None)))
        ],
        "is_private": bool(getattr(intervention, "is_private", False)),
        "private_patient_id": (
            str(getattr(getattr(intervention, "private_patient_id", None), "id", ""))
            if getattr(intervention, "private_patient_id", None)
            else None
        ),
        "preview_img": _abs_media_url(_as_str(getattr(intervention, "preview_img", ""), "")),
        "media": _serialize_media_list(intervention),
    }


# -----------------------------
# Endpoint
# -----------------------------


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_patient_plan(request, patient_id):
    """
    GET /api/patients/rehabilitation-plan/patient/<patient_id>/
    Returns plan interventions including:
      - full intervention metadata
      - assignment fields (dates/notes/frequency/require_video_feedback)
      - completion_dates as YYYY-MM-DD
      - today's feedback entries (same as before)

    Optional query param: ?lang=de  — if supplied, the best available language
    variant of each intervention is returned instead of the stored assignment
    variant, so the frontend can skip LibreTranslate auto-translation.
    """
    ui_lang = (request.GET.get("lang") or "").strip().lower()[:5]

    def _lang_chain(lang: str):
        chain, seen = [], set()
        for l in [lang, "en", "de"]:
            if l and l not in seen:
                chain.append(l)
                seen.add(l)
        return chain or ["en", "de"]

    def _best_variant(base_intervention, lang: str):
        """Return the lang-preferred variant of an intervention, or the original."""
        if not lang:
            return base_intervention
        ext_id = getattr(base_intervention, "external_id", None)
        if not ext_id:
            return base_intervention
        for l in _lang_chain(lang):
            doc = Intervention.objects(external_id=ext_id, language=l).first()
            if doc:
                return doc
        return base_intervention

    try:
        patient = _resolve_patient_flexible(patient_id)
        if not patient:
            logger.warning("[get_patient_plan] Patient not found")
            return JsonResponse({"error": "Patient not found"}, status=404)

        if not can_access_patient(request, patient, allow_self=True):
            return _forbidden_patient()

        rehab_plan = RehabilitationPlan.objects(patientId=patient).first()

        if not rehab_plan:
            return JsonResponse(
                {"rehab_plan": [], "message": "No rehabilitation plan found"},
                status=200,
            )

        today = timezone.localdate()
        out = []

        seen_ext_ids: set = set()

        assignments = []
        for assignment in getattr(rehab_plan, "interventions", None) or []:
            # _safe_intervention, not getattr: a deleted Intervention raises on dereference, which
            # getattr's default does not catch, and one dangling ref took the whole plan down.
            assigned_intervention = _safe_intervention(assignment)
            if assigned_intervention is None:
                logger.warning("[get_patient_plan] Skipping dangling assignment on plan=%s", rehab_plan.id)
                continue

            # Deduplicate by external_id: the same intervention content (same external_id)
            # should not appear twice in the patient plan even if assigned twice.
            ext_id = getattr(assigned_intervention, "external_id", None)
            if ext_id:
                if ext_id in seen_ext_ids:
                    logger.warning("[get_patient_plan] Skipping duplicate assignment for external_id=%s", ext_id)
                    continue
                seen_ext_ids.add(ext_id)
            assignments.append((assignment, assigned_intervention))

        variant_ids = _variant_ids_by_intervention(iv for _, iv in assignments)
        accessed_logs = _accessed_logs(patient, since=_accessed_since(rehab_plan))

        for assignment, assigned_intervention in assignments:
            # Preferred variant for display, but logs across every variant of the external_id, so a
            # completion recorded under another language still counts.
            intervention = _best_variant(assigned_intervention, ui_lang) if ui_lang else assigned_intervention

            logs = PatientInterventionLogs.objects(
                userId=patient,
                rehabilitationPlanId=rehab_plan,
                interventionId__in=variant_ids[assigned_intervention.pk],
            )

            completion_dates = _completion_day_keys_from_logs(logs)

            feedback_data = []
            tz = timezone.get_current_timezone()

            for lg in logs:
                lg_dt = getattr(lg, "date", None)
                if not isinstance(lg_dt, datetime.datetime):
                    continue

                # ✅ localtime() requires aware datetime
                if timezone.is_naive(lg_dt):
                    lg_dt = timezone.make_aware(lg_dt, tz)

                if timezone.localtime(lg_dt).date() != today:
                    continue

                for fb in getattr(lg, "feedback", None) or []:
                    row = _serialize_feedback_entry(fb)
                    if row:
                        row["log_date"] = lg_dt.isoformat()
                        feedback_data.append(row)

            # assignment dates -> keep as iso
            dates_iso = []
            for d in getattr(assignment, "dates", None) or []:
                try:
                    dates_iso.append(_as_aware_utc(d).isoformat())
                except Exception:
                    dates_iso.append(str(d))

            out.append(
                {
                    # ✅ full intervention doc (language-preferred variant for display)
                    "intervention": _intervention_meta(intervention),
                    # intervention_id must stay as the originally assigned variant so
                    # that completion logs posted by the frontend resolve correctly.
                    "intervention_id": str(getattr(assigned_intervention, "id", "")),
                    "intervention_title": _as_str(getattr(intervention, "title", ""), ""),
                    "description": _as_str(getattr(intervention, "description", ""), ""),
                    "content_type": getattr(intervention, "content_type", "") or "",
                    # assignment fields
                    "frequency": _as_str(getattr(assignment, "frequency", ""), ""),
                    "notes": _as_str(getattr(assignment, "notes", ""), ""),
                    "require_video_feedback": bool(getattr(assignment, "require_video_feedback", False)),
                    "dates": dates_iso,
                    # status + feedback
                    "completion_dates": completion_dates,
                    "accessed_dates": sorted(
                        d.isoformat()
                        for d in _accessed_days(
                            accessed_logs, assigned_intervention, variant_ids[assigned_intervention.pk]
                        )
                    ),
                    "feedback": feedback_data,
                }
            )

        return JsonResponse(out, safe=False, status=200)

    except Exception:
        logger.error("[get_patient_plan] Error while resolving/serializing patient plan", exc_info=True)
        return JsonResponse({"error": "Internal server error."}, status=500)


TYPE_PREFIX_MAP = {
    "articles": "articles_",
    "educational material": "edu_",
    "exercises": "exercises_",
    "audio": "audio_",
    "video": "video_",
    "pdfs": "pdf_",
    "websites": "web_",
    "manuals": "manual_",
    "apps": "app_",
    "games": "game_",
}


def _serialize_questions(qs):
    return [
        {
            "questionKey": q.questionKey,
            "answerType": q.answer_type,
            "translations": [{"language": tr.language, "text": tr.text} for tr in q.translations],
            "possibleAnswers": [
                {
                    "key": opt.key,
                    "translations": [{"language": t2.language, "text": t2.text} for t2 in opt.translations],
                }
                for opt in (q.possibleAnswers or [])
            ],
        }
        for q in qs
    ]


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_feedback_questions(request, questionaire_type, patient_id, intervention_id=None):
    """
    GET /api/patients/get-questions/<questionaire_type>/<patient_id>/
        ?interventionId=<id>

    Returns feedback questions. For "Intervention", if the assignment has
    require_video_feedback=True, appends a video request question (never with ?source=library).
    """
    logger = logging.getLogger(__name__)

    # allow intervention id via query string too
    intervention_id = intervention_id or request.GET.get("interventionId")

    # Resolve patient by userId first, then by Patient._id
    try:
        oid = ObjectId(patient_id)
    except Exception:
        return JsonResponse({"error": "Invalid patient id"}, status=400)

    patient = None
    try:
        patient = Patient.objects.get(userId=oid)
    except Patient.DoesNotExist:
        try:
            patient = Patient.objects.get(pk=oid)
        except Patient.DoesNotExist:
            logger.warning("[get_feedback_questions] Patient not found for provided identifier.")
            return JsonResponse({"error": "Patient not found."}, status=404)

    if not can_access_patient(request, patient, allow_self=True):
        return _forbidden_patient()

    # -------------------- HEALTHSTATUS --------------------
    if questionaire_type == "Healthstatus":
        now = timezone.now()

        # 0) Prefer due assigned Healthstatus questionnaires from RehabPlan.
        # Return these first so patients receive therapist-assigned questionnaires
        # according to schedule, then fall back to legacy cadence logic below.
        plan = RehabilitationPlan.objects(patientId=patient).first()
        assigned_serialized = []
        assigned_description = ""

        if plan and getattr(plan, "questionnaires", None):
            seen_keys = set()

            for qa in plan.questionnaires or []:
                qdoc = getattr(qa, "questionnaireId", None)
                if not qdoc:
                    continue

                questions = [q for q in (getattr(qdoc, "questions", None) or []) if q]
                if not questions:
                    continue

                q_ids = [q.id for q in questions]

                qa_dates = [d for d in (getattr(qa, "dates", None) or []) if d]
                # Treat "today" as due even if scheduled time is later.
                due_date, _ = split_occurrences(qa_dates, now)
                if qa_dates and not due_date:
                    continue

                # If we have a due date, don't re-ask once answered on/after due date.
                if due_date:
                    due_date_start = due_day_start(due_date)
                    already_answered = (
                        PatientICFRating.objects(
                            patientId=patient,
                            date__gte=due_date_start,
                            feedback_entries__exists=True,
                            feedback_entries__ne=[],
                            **{"feedback_entries__questionId__in": q_ids},
                        )
                        .only("id")
                        .first()
                    )
                    if already_answered:
                        continue

                contributed = 0
                for q in questions:
                    if q.questionKey in seen_keys:
                        continue
                    assigned_serialized.append(
                        {
                            "questionKey": q.questionKey,
                            "answerType": q.answer_type,
                            "translations": [{"language": tr.language, "text": tr.text} for tr in q.translations],
                            "possibleAnswers": [
                                {
                                    "key": opt.key,
                                    "translations": [
                                        {"language": t2.language, "text": t2.text} for t2 in opt.translations
                                    ],
                                }
                                for opt in (q.possibleAnswers or [])
                            ],
                        }
                    )
                    seen_keys.add(q.questionKey)
                    contributed += 1

                if contributed > 0 and not assigned_description:
                    desc_snapshot = getattr(qa, "description_snapshot", None)
                    assigned_description = desc_snapshot if desc_snapshot is not None else (qdoc.description or "")

            if assigned_serialized:
                return JsonResponse({"questions": assigned_serialized, "description": assigned_description})

        # 1) Skip if there was any Healthstatus feedback in last 7 days
        seven_days_ago = now - timedelta(days=7)
        recent = (
            PatientICFRating.objects(
                patientId=patient,
                date__gte=seven_days_ago,
                feedback_entries__exists=True,
                feedback_entries__ne=[],
            )
            .only("id")
            .first()
        )
        if recent:
            return JsonResponse({"questions": []})

        # 2) Every ~14 days ask the full "16_profile_*" block
        fourteen_days_ago = now - timedelta(days=14)

        profile_q_ids = [q.id for q in FeedbackQuestion.objects(questionKey__startswith="16_profile_").only("id")]

        profile_recent = (
            PatientICFRating.objects(
                patientId=patient,
                date__gte=fourteen_days_ago,
                feedback_entries__exists=True,
                feedback_entries__ne=[],
                # any entry whose inner questionId is one of the profile block:
                **{"feedback_entries__questionId__in": profile_q_ids},
            )
            .only("id")
            .first()
        )

        if not profile_recent:
            questions_qs = FeedbackQuestion.objects(
                questionSubject="Healthstatus",
                questionKey__startswith="16_profile_",
            )
            serialized = [
                {
                    "questionKey": q.questionKey,
                    "answerType": q.answer_type,
                    "translations": [{"language": tr.language, "text": tr.text} for tr in q.translations],
                    "possibleAnswers": [
                        {
                            "key": opt.key,
                            "translations": [{"language": t2.language, "text": t2.text} for t2 in opt.translations],
                        }
                        for opt in (q.possibleAnswers or [])
                    ],
                }
                for q in questions_qs
            ]
            return JsonResponse({"questions": serialized})

        # 3) Otherwise weekly department-specific selection
        department = (patient.function or [""])[0].strip().lower()

        if department == "cardiology":
            questions_qs = FeedbackQuestion.objects(
                questionSubject="Healthstatus",
                questionKey__startswith="10_heart_failure",
            )
        elif department == "orthopaedics":
            pool = list(
                FeedbackQuestion.objects(
                    questionSubject="Healthstatus",
                    questionKey__startswith="mobility_bank_",
                )
            )
            questions_qs = random.sample(pool, min(6, len(pool)))
        else:
            pool = list(
                FeedbackQuestion.objects(
                    questionSubject="Healthstatus",
                    questionKey__regex=r"^(fatigue|physical_function)_",
                )
            )
            questions_qs = random.sample(pool, min(6, len(pool)))

        serialized = [
            {
                "questionKey": q.questionKey,
                "answerType": q.answer_type,
                "translations": [{"language": tr.language, "text": tr.text} for tr in q.translations],
                "possibleAnswers": [
                    {
                        "key": opt.key,
                        "translations": [{"language": t2.language, "text": t2.text} for t2 in opt.translations],
                    }
                    for opt in (q.possibleAnswers or [])
                ],
            }
            for q in questions_qs
        ]
        return JsonResponse({"questions": serialized})

    # -------------------- INTERVENTION --------------------
    elif questionaire_type == "Intervention":
        # Try to resolve the assignment + intervention type
        assignment = None
        intervention_type = None
        intervention_aim = ""

        iv_doc = None
        if intervention_id:
            try:
                iv_doc = Intervention.objects.get(pk=ObjectId(intervention_id))
            except Exception:
                iv_doc = None

        # A library completion has no plan session, so no therapist-requested video either.
        if iv_doc is not None and request.GET.get("source") != "library":
            plan = RehabilitationPlan.objects(patientId=patient).first()
            if plan:
                # Via the document, so a request naming a language variant the plan does not hold
                # still finds the assignment (see _plan_assignments_for_id).
                assignment = _canonical_assignment_for(plan, iv_doc)

        assigned_intervention = _safe_intervention(assignment) if assignment is not None else None
        if assigned_intervention is not None:
            # normalize to lower for matching
            raw_type = str(getattr(assigned_intervention, "content_type", "") or "")
            intervention_type = raw_type.strip().lower() or None

        # Fallback: if assignment wasn't found or content_type is empty, take it from the
        # Intervention document itself (handles the library-browse path, where the intervention
        # may not be in any rehabilitation plan yet).
        if iv_doc is not None:
            if not intervention_type:
                raw_type = str(getattr(iv_doc, "content_type", "") or "")
                intervention_type = raw_type.strip().lower() or None
            intervention_aim = str(getattr(iv_doc, "aim", "") or "").strip()

        # 1) Core questions (apply to all interventions).
        #    We accept two ways to mark "core":
        #       - No applicable_types field
        #       - OR applicable_types explicitly contains "All"
        core_q = FeedbackQuestion.objects(questionSubject="Intervention").filter(
            Q(applicable_types__exists=False) | Q(applicable_types__size=0) | Q(applicable_types__icontains="all")
        )

        # 1b) Behavior change interventions get their own question set (star + intent),
        # bypassing the content_type routing entirely. open_feedback is included via core_q.
        if intervention_aim.lower() == "behavior change":
            bc_q = list(
                FeedbackQuestion.objects(
                    questionSubject="Intervention",
                    applicable_types__icontains="Behavior change",
                )
            )
            result = _serialize_questions(bc_q) + _serialize_questions(core_q)
            if assignment and getattr(assignment, "require_video_feedback", False):
                result.append(
                    {
                        "questionKey": "video_example",
                        "answerType": "video",
                        "translations": [
                            {
                                "language": "en",
                                "text": "Your therapist requested a video. Recording will start after a 10 s delay—please position your camera.",
                            },
                            {
                                "language": "it",
                                "text": "Il tuo terapista ha richiesto un video. La registrazione inizierà dopo 10 s—posiziona la fotocamera.",
                            },
                            {
                                "language": "de",
                                "text": "Ihr Therapeut hat ein Video angefordert. Die Aufnahme startet nach 10 s—bitte richten Sie die Kamera aus.",
                            },
                            {
                                "language": "fr",
                                "text": "Votre thérapeute a demandé une vidéo. L'enregistrement commencera après 10 s—veuillez placer votre caméra.",
                            },
                        ],
                        "possibleAnswers": [],
                    }
                )
            return JsonResponse({"questions": result})

        # 2) Type-specific questions:
        type_q = []
        if intervention_type:
            # Prefer explicit tagging via applicable_types
            tagged = FeedbackQuestion.objects(
                questionSubject="Intervention",
                applicable_types__icontains=intervention_type,
            )

            # Fallback: prefix convention on questionKey if your DB doesn’t use applicable_types yet
            prefix = TYPE_PREFIX_MAP.get(intervention_type, "")
            prefixed = []
            if prefix:
                prefixed = FeedbackQuestion.objects(questionSubject="Intervention", questionKey__istartswith=prefix)

            # Merge (avoid duplicates by key)
            seen = set()
            merged = []
            for q in list(tagged) + list(prefixed):
                if q.questionKey not in seen:
                    merged.append(q)
                    seen.add(q.questionKey)
            type_q = merged

        # 3) Build final list — type-specific (stars = Frage 1) first, then core (Frage 2 + open)
        result = _serialize_questions(type_q) + _serialize_questions(core_q)

        # 3b) Guarantee a star-rating question for intervention-specific requests.
        # When content_type is missing or doesn't match any applicable_types list,
        # type_q is empty and no star question makes it into result. Fall back to
        # rating_stars_education (generic star question) only if an interventionId
        # was provided. Without interventionId, return only core questions.
        has_star = any(q.get("questionKey", "").startswith("rating_stars_") for q in result)
        if intervention_id and not has_star:
            fallback_star = FeedbackQuestion.objects(questionKey="rating_stars_education").first()
            if fallback_star:
                result = _serialize_questions([fallback_star]) + result

        # 4) Optional: require video feedback per assignment flag
        if assignment and getattr(assignment, "require_video_feedback", False):
            result.append(
                {
                    "questionKey": "video_example",
                    "answerType": "video",
                    "translations": [
                        {
                            "language": "en",
                            "text": "Your therapist requested a video. Recording will start after a 10 s delay—please position your camera.",
                        },
                        {
                            "language": "it",
                            "text": "Il tuo terapista ha richiesto un video. La registrazione inizierà dopo 10 s—posiziona la fotocamera.",
                        },
                        {
                            "language": "de",
                            "text": "Ihr Therapeut hat ein Video angefordert. Die Aufnahme startet nach 10 s—bitte richten Sie die Kamera aus.",
                        },
                        {
                            "language": "fr",
                            "text": "Votre thérapeute a demandé une vidéo. L’enregistrement commencera après 10 s—veuillez placer votre caméra.",
                        },
                    ],
                    "possibleAnswers": [],
                }
            )

        return JsonResponse({"questions": result})

    else:
        return JsonResponse({"error": "Invalid questionnaire type."}, status=400)


# ---------------------------------------------------------------------
# ID helpers
# ---------------------------------------------------------------------
def _as_oid(val):
    """Best-effort ObjectId coercion."""
    try:
        if isinstance(val, ObjectId):
            return val
        if isinstance(val, str) and ObjectId.is_valid(val):
            return ObjectId(val)
        return val
    except Exception:
        return val


def _normalize_intervention_id(raw):
    """
    Accept:
      - "682ad3..."
      - {"_id":"682ad3..."} / {"id":"..."} / {"pk":"..."}
    Return:
      - 24-hex string or None
    """
    if isinstance(raw, dict):
        raw = raw.get("_id") or raw.get("id") or raw.get("pk")
    if isinstance(raw, ObjectId):
        return str(raw)
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    return raw if ObjectId.is_valid(raw) else None


# ---------------------------------------------------------------------
# date normalization helpers
# ---------------------------------------------------------------------
def _to_iso(dt_or_str):
    """Return ISO string for datetime/str/None."""
    if isinstance(dt_or_str, dt.datetime):
        return dt_or_str.isoformat()
    if isinstance(dt_or_str, str):
        return dt_or_str
    return None


def _parse_iso_maybe(iso):
    """Parse ISO -> datetime (best-effort)."""
    if not iso or not isinstance(iso, str):
        return None
    try:
        s = iso.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        return dt.datetime.fromisoformat(s)
    except Exception:
        return None


def _status_for(dt_iso):
    """Guess status for a date (used only if none provided)."""
    d = _parse_iso_maybe(dt_iso)
    now = timezone.now()
    try:
        if d is None:
            return "upcoming"
        # align tz-awareness for comparison
        if timezone.is_aware(now) and d.tzinfo is None:
            d = timezone.make_aware(d, timezone=dt.timezone.utc)
        if timezone.is_naive(now) and d.tzinfo is not None:
            now = now.astimezone(dt.timezone.utc).replace(tzinfo=None)
        return "upcoming" if d > now else "missed"
    except Exception:
        return "upcoming"


def _normalize_dates_list(seq):
    """
    Normalize a sequence of dates into a list of dicts:
      { "datetime": ISO, "status": "...", "feedback": [...] }
    """
    out = []
    for x in seq or []:
        if isinstance(x, dict):
            iso = _to_iso(x.get("datetime"))
            if not iso:
                continue
            status = x.get("status") or _status_for(iso)
            fb = x.get("feedback", [])
            out.append({**x, "datetime": iso, "status": status, "feedback": fb})
        elif isinstance(x, (dt.datetime, str)):
            iso = _to_iso(x)
            if not iso:
                continue
            out.append({"datetime": iso, "status": _status_for(iso), "feedback": []})
        else:
            continue

    try:
        out.sort(key=lambda d: _to_iso(d.get("datetime")) or "")
    except Exception:
        pass
    return out


def _coerce_object_id(maybe):
    """Accept string or dict {'_id'|'id'|'pk': '...'} and return ObjectId or None."""
    try:
        if isinstance(maybe, dict):
            maybe = maybe.get("_id") or maybe.get("id") or maybe.get("pk")
        if isinstance(maybe, ObjectId):
            return maybe
        if isinstance(maybe, str) and ObjectId.is_valid(maybe):
            return ObjectId(maybe)
        return None
    except Exception:
        return None


def _as_datetime(value):
    """
    Accepts datetime/date/ISO string/dict {'datetime': ...}
    Returns tz-aware UTC datetime (seconds precision).
    """
    if isinstance(value, dict):
        value = value.get("datetime") or value.get("date") or value.get("dt") or value

    if isinstance(value, str):
        s = value.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dtobj = dt.datetime.fromisoformat(s)
        except ValueError:
            # date-only
            d = dt.datetime.strptime(s[:10], "%Y-%m-%d").date()
            dtobj = dt.datetime(d.year, d.month, d.day)

    elif isinstance(value, dt.datetime):
        dtobj = value

    elif isinstance(value, dt.date):
        dtobj = dt.datetime(value.year, value.month, value.day)

    else:
        raise TypeError(f"Unsupported datetime value: {type(value).__name__}")

    # force aware-UTC
    if dtobj.tzinfo is None:
        dtobj = timezone.make_aware(dtobj, dt.timezone.utc)
    else:
        dtobj = dtobj.astimezone(dt.timezone.utc)

    return dtobj.replace(microsecond=0, tzinfo=dt.timezone.utc)


def _strip_to_datetimes(seq):
    """Map a list of mixed items to a list[datetime], dropping unparseable ones."""
    out = []
    for x in seq or []:
        try:
            out.append(_as_datetime(x))
        except Exception:
            continue
    return out


def _merge_dates(existing, incoming, *, return_naive_for_storage=True):
    """
    Merge two date lists. Deduplicate by exact UTC second.
    Sort chronologically.
    Returns (merged_list, added_count).
    """
    ex = [_as_datetime(d) for d in (existing or [])]
    inc = [_as_datetime(d) for d in (incoming or [])]

    seen = set(ex)
    merged = list(ex)
    added = 0
    for n in inc:
        if n not in seen:
            merged.append(n)
            seen.add(n)
            added += 1

    merged.sort()

    if return_naive_for_storage:
        merged = [d.replace(tzinfo=None) for d in merged]

    return merged, added


def _is_private_to(intervention, patient) -> bool:
    try:
        return getattr(intervention.private_patient_id, "id", None) == patient.id
    except DoesNotExist:
        return False


def _forbidden_patient(message="You are not authorised to access this patient's data."):
    return JsonResponse(
        {
            "success": False,
            "error": message,
            "message": message,
            "field_errors": {},
            "non_field_errors": [],
        },
        status=403,
    )


def _resolve_patient_flexible(identifier: str):
    """
    Resolve a patient from any commonly-used identifier:
    - Patient._id (ObjectId string)
    - User._id (ObjectId string)
    - User.username / User.email
    - Patient.patient_code (e.g. "1234", "P15")
    """
    raw = (identifier or "").strip()
    if not raw:
        return None

    oid = _coerce_object_id(raw)
    if oid:
        patient = Patient.objects(id=oid).first()
        if patient:
            return patient
        patient = Patient.objects(userId=oid).first()
        if patient:
            return patient
        user = User.objects(id=oid).first()
        if user:
            patient = Patient.objects(userId=user).first()
            if patient:
                return patient

    user = User.objects(username=raw).first() or User.objects(email=raw).first()
    if user:
        patient = Patient.objects(userId=user).first()
        if patient:
            return patient

    return Patient.objects(patient_code=raw).first()


# ---------------------------------------------------------------------
# endpoint
# ---------------------------------------------------------------------
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def add_intervention_to_patient(request):
    """
    POST /api/interventions/add-to-patient/
    """
    field_errors: dict = {}
    non_field_errors: list = []

    def add_ferr(field, msg):
        field_errors.setdefault(field, []).append(msg)

    def add_nerr(msg):
        non_field_errors.append(msg)

    def normalize_schedule(item: dict):
        """
        Converts React schedule into backend shape:
          selectedDays → selected_days
          startDate → start_date
          end → end_type/end_date/count_limit
        """
        out = dict(item or {})

        if "selectedDays" in out:
            out["selected_days"] = out.pop("selectedDays") or []
        if "startDate" in out:
            out["start_date"] = out.pop("startDate")

        end = out.pop("end", None)
        if isinstance(end, dict):
            out["end_type"] = end.get("type") or "never"
            out["end_date"] = end.get("date")
            out["count_limit"] = end.get("count")
        else:
            out["end_type"] = out.get("end_type") or "never"
            out["end_date"] = out.get("end_date")
            out["count_limit"] = out.get("count_limit")

        return out

    def to_dt(v):
        """ISO str/datetime -> aware datetime (best-effort)."""
        if not v:
            return None
        if isinstance(v, dt.datetime):
            dtx = v
        else:
            try:
                dtx = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            except Exception:
                return None
        if timezone.is_naive(dtx):
            dtx = timezone.make_aware(dtx, timezone.get_current_timezone())
        return dtx

    def lang_fallback_chain(user_lang: str):
        user_lang = (user_lang or "").strip().lower()
        chain = [user_lang, "en", "de"]
        out = []
        seen = set()
        for l in chain:
            if l and l not in seen:
                out.append(l)
                seen.add(l)
        return out or ["en", "de"]

    def pick_best_variant(external_id: str, chain, patient):
        # Public variants, or private ones belonging to this patient.
        allowed = Q(is_private=False) | Q(is_private__exists=False) | Q(private_patient_id=patient)
        for l in chain:
            doc = Intervention.objects(allowed, external_id=external_id, language=l).first()
            if doc:
                return doc
        return Intervention.objects(allowed, external_id=external_id).first()

    # ---- Parse JSON ----
    try:
        payload = json.loads(request.body or "{}")
    except Exception:
        return JsonResponse(
            {
                "success": False,
                "message": "Invalid JSON body.",
                "field_errors": {},
                "non_field_errors": ["The request body is not valid JSON."],
            },
            status=400,
        )

    therapistId = payload.get("therapistId")
    patientId = payload.get("patientId")
    items = payload.get("interventions") or []
    request_lang = (payload.get("language") or payload.get("lang") or "").strip().lower()

    if not therapistId:
        add_ferr("therapistId", "Therapist ID is required.")
    if not patientId:
        add_ferr("patientId", "Patient ID is required.")
    if not items:
        add_ferr("interventions", "At least one intervention entry must be provided.")

    if field_errors:
        return JsonResponse(
            {
                "success": False,
                "message": "Validation error.",
                "field_errors": field_errors,
                "non_field_errors": non_field_errors,
            },
            status=400,
        )

    # therapistId is only trusted when it names the caller.
    if not is_self_or_admin(request, therapistId):
        return _forbidden_patient("You are not authorised to act for this therapist.")

    # ---- Resolve therapist ----
    try:
        therapist = Therapist.objects.get(userId=_coerce_object_id(therapistId) or therapistId)
    except Therapist.DoesNotExist:
        return JsonResponse(
            {
                "success": False,
                "message": "Therapist not found",
                "field_errors": {"therapistId": ["Therapist does not exist."]},
                "non_field_errors": [],
            },
            status=404,
        )

    # ---- Resolve patient (supports ObjectId, username/email, patient_code) ----
    patient = _resolve_patient_flexible(str(patientId))
    if not patient:
        return JsonResponse(
            {
                "success": False,
                "message": "Patient not found",
                "field_errors": {"patientId": ["Patient does not exist."]},
                "non_field_errors": [],
            },
            status=404,
        )

    if not can_access_patient(request, patient):
        return _forbidden_patient()

    # ---- Load/create plan ----
    plan = RehabilitationPlan.objects(patientId=patient).first()
    if not plan:
        plan = RehabilitationPlan(
            patientId=patient,
            therapistId=therapist,
            startDate=getattr(patient.userId, "createdAt", timezone.now()),
            # ✅ critical: never leave endDate None
            endDate=patient.study_end_date or patient.reha_end_date or (timezone.now() + EXPIRED_PLAN_BOOKING_WINDOW),
            status=payload.get("status", "active"),
            interventions=[],
            createdAt=timezone.now(),
            updatedAt=timezone.now(),
        )

    plan_end, plan_end_extended = _booking_limit(plan)

    plan_end_blocks = False
    already_scheduled = False

    total_added = 0
    created_assignments = 0
    variant_switches = 0

    for raw in items:
        item = normalize_schedule(raw)

        # ---- resolve intervention ----
        intervention = None
        external_id = (item.get("externalId") or item.get("external_id") or "").strip()
        chosen_lang = (item.get("language") or item.get("lang") or request_lang or "").strip().lower()

        if external_id:
            intervention = pick_best_variant(external_id, lang_fallback_chain(chosen_lang or "en"), patient)
            if not intervention:
                add_ferr(
                    "externalId",
                    f"No intervention found for external_id={external_id}.",
                )
                continue
        else:
            int_oid = _coerce_object_id(item.get("interventionId"))
            if not int_oid:
                add_ferr("interventionId", "Invalid interventionId.")
                continue
            intervention = Intervention.objects(id=int_oid).first()
            # Another patient's private intervention reads as missing.
            if intervention and intervention.is_private and not _is_private_to(intervention, patient):
                intervention = None
            if not intervention:
                add_ferr("interventionId", f"Intervention {str(int_oid)} not found.")
                continue

        # ---- schedule input ----
        schedule_input = {
            "interval": item.get("interval", 1),
            "unit": item.get("unit"),
            "selected_days": item.get("selected_days") or [],
            "end_type": item.get("end_type") or "never",
            "count_limit": item.get("count_limit"),
            "start_date": to_dt(item.get("start_date")),
            "end_date": to_dt(item.get("end_date")),
        }

        # ✅ safe date generation:
        # - never pass None end date
        # - keep `generated` scoped inside try
        try:
            generated = generate_repeat_dates(plan_end, schedule_input)
            dates = _strip_to_datetimes(generated)
        except Exception as e:
            logger.error(
                "[add_intervention_to_patient] Date generation failed for %s: %s",
                str(getattr(intervention, "id", "")),
                str(e),
                exc_info=True,
            )
            add_ferr(
                "interventionId",
                f"Could not generate dates for {str(intervention.id)}.",
            )
            continue

        if not dates:
            logger.info(
                "[add_intervention_to_patient] No valid dates generated for %s",
                str(intervention.id),
            )
            # Same schedule without the plan cap: if it yields a session, the plan end is what blocked it.
            probe = schedule_input
            if schedule_input["end_type"] != "date":
                probe = {**schedule_input, "end_type": "count", "count_limit": 1}
            far_end = (schedule_input["start_date"] or timezone.now()) + timedelta(days=3650)
            if generate_repeat_dates(far_end, probe):
                plan_end_blocks = True
            continue

        require_video = bool(item.get("require_video_feedback"))
        note_txt = (item.get("notes") or "").strip()[:1000]

        new_ext = getattr(intervention, "external_id", None)

        # Matched across language variants, so re-adding in another language merges into the
        # assignment the plan already holds instead of appending a duplicate beside it.
        existing = _canonical_assignment_for(plan, intervention)

        if existing:
            if new_ext and getattr(existing.interventionId, "id", None) != getattr(intervention, "id", None):
                existing.interventionId = intervention
                variant_switches += 1

            merged, added_cnt = _merge_dates(existing.dates, dates)
            already_scheduled = already_scheduled or added_cnt == 0
            if added_cnt > 0:
                existing.dates = merged
                existing.require_video_feedback = require_video
                if "notes" in item:
                    existing.notes = note_txt
                total_added += added_cnt
        else:
            assignment = InterventionAssignment(
                interventionId=intervention,
                frequency=item.get("frequency", ""),
                dates=dates,
                notes=note_txt,
                require_video_feedback=require_video,
            )
            plan.interventions.append(assignment)
            created_assignments += 1
            total_added += len(dates)

    if created_assignments or total_added or variant_switches:
        plan.updatedAt = timezone.now()
        plan.save()

    msg = []
    if created_assignments:
        msg.append(f"created {created_assignments} assignment(s)")
    if total_added:
        msg.append(f"added {total_added} session(s)")
    if variant_switches:
        msg.append(f"switched {variant_switches} intervention(s) to the requested language")

    if not msg:
        return JsonResponse(
            {
                "success": False,
                "message": (
                    "These sessions are already scheduled."
                    if already_scheduled and not plan_end_blocks
                    else _empty_schedule_message(
                        plan_end_blocks=plan_end_blocks,
                        limit=plan_end,
                        limit_extended=plan_end_extended,
                        date_label="start date",
                        end_fields=_plan_end_fields(patient),
                    )
                ),
                "field_errors": field_errors,
                "non_field_errors": non_field_errors,
            },
            status=400,
        )

    return JsonResponse(
        {
            "success": True,
            "message": "Successfully " + " and ".join(msg) + ".",
            "field_errors": field_errors,
            "non_field_errors": non_field_errors,
        },
        status=201,
    )


# Map your weekday short labels to Python weekday numbers (Mon=0..Sun=6)
WEEKDAY_MAP = {"Mon": 0, "Dien": 1, "Mitt": 2, "Don": 3, "Fre": 4, "Sam": 5, "Son": 6}


def _tz_local():
    return timezone.get_current_timezone()


def _as_aware_local(d: datetime.datetime) -> datetime.datetime:
    """Return tz-aware datetime in local tz."""
    if timezone.is_naive(d):
        return timezone.make_aware(d, _tz_local())
    return d.astimezone(_tz_local())


def _booking_limit(plan) -> tuple[datetime.datetime, bool]:
    """Last bookable moment and whether it is the stand-in window rather than the plan end."""
    now = _as_aware_local(timezone.now())
    if plan.endDate:
        # Stored naive means UTC, as for assignment dates; the whole end day stays bookable.
        plan_end = _end_of_day(timezone.localtime(_as_aware_utc(plan.endDate)))
        if plan_end >= now:
            return plan_end, False
    return _end_of_day(now + EXPIRED_PLAN_BOOKING_WINDOW), True


def _end_of_day(d: datetime.datetime) -> datetime.datetime:
    return d.replace(hour=23, minute=59, second=59, microsecond=999999)


def _local_day(d: datetime.datetime):
    """The local calendar day of a stored assignment date, or None when it cannot be read.

    Resolved through UTC because Mongo hands these back naive, where naive means UTC: d.date() would
    report the UTC day, and every consumer - both plan views, the reschedule collision check - reads
    them in local time. Within the local offset of midnight the two disagree.
    """
    try:
        return timezone.localtime(_as_aware_utc(d)).date()
    except Exception:
        return None


def _as_aware_utc(d: datetime.datetime) -> datetime.datetime:
    """Return tz-aware datetime in UTC (uses datetime.timezone.utc)."""
    if timezone.is_naive(d):
        return timezone.make_aware(d, datetime.timezone.utc)
    return d.astimezone(datetime.timezone.utc)


def _parse_iso(s: str) -> datetime.datetime:
    """
    Accepts 'YYYY-MM-DD' or full ISO, with/without 'Z' or offset.
    Returns local tz-aware datetime.
    """
    s = (s or "").strip()
    if not s:
        return _as_aware_local(timezone.now())

    if len(s) == 10:
        d = datetime.date.fromisoformat(s)
        naive = datetime.datetime.combine(d, datetime.time.min)
        return _as_aware_local(naive)

    s = s.replace("Z", "+00:00")
    dt = datetime.datetime.fromisoformat(s)
    if timezone.is_naive(dt):
        return _as_aware_local(dt)
    return dt.astimezone(_tz_local())


def _ceil_to_day(dt: datetime.datetime) -> datetime.datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def _plan_assignments_for_id(plan, intervention_id):
    """Every assignment on the plan holding the intervention with this id, in plan order.

    This is issue #537: the plan stores whichever language variant was assigned, while the plan
    views hand the client a different variant's id, so matching the id against the assignments
    directly found nothing and the endpoint answered "not assigned to the patient". Resolving the
    id to its document first lets _plan_assignments_for group by external_id instead.
    """
    oid = _coerce_object_id(intervention_id)
    intervention = Intervention.objects(id=oid).only("id", "external_id").first() if oid else None
    if intervention is None:
        return []
    return _plan_assignments_for(plan, intervention)


def _resolve_plan_assignment(plan, intervention):
    """Resolve intervention against plan's assignment, allowing ad-hoc completion when unassigned.

    Returns (assignments, canonical_intervention, variant_ids).
    """
    assignments = _plan_assignments_for(plan, intervention)
    canonical = _safe_intervention(assignments[0]) if assignments else None
    canonical = canonical or intervention
    # Every variant of the external_id: readers and writers must resolve the same set, or a
    # completion recorded under one language is one the plan views display but complete and
    # uncomplete cannot find. Falling back to the document's own id keeps the query from running
    # on an empty id list, which would match nothing at all.
    variant_ids = _variant_ids_for_external_id(getattr(canonical, "external_id", None)) or [canonical.pk]
    return assignments, canonical, variant_ids


def _variant_ids_by_intervention(interventions):
    """{intervention pk -> ids of every Intervention sharing its external_id}, in one query.

    The per-intervention lookup costs a round trip, which the plan-view loops would otherwise pay
    once per assignment.
    """
    interventions = list(interventions)
    by_ext = _variant_ids_by_external_id(getattr(iv, "external_id", None) for iv in interventions)
    return {iv.pk: by_ext.get(getattr(iv, "external_id", None)) or [iv.pk] for iv in interventions}


# English + German short labels
WEEKDAY_MAP = {
    "Mon": 0,
    "Tue": 1,
    "Wed": 2,
    "Thu": 3,
    "Fri": 4,
    "Sat": 5,
    "Sun": 6,
    "M": 0,
    "T": 1,
    "W": 2,
    "Th": 3,
    "F": 4,
    "Sa": 5,
    "Su": 6,
    "Di": 1,
    "Mi": 2,
    "Do": 3,
    "Fr": 4,
    "Sa": 5,
    "So": 6,
}


def _advance_month(dt: datetime.datetime, n: int = 1) -> datetime.datetime:
    y, m = dt.year, dt.month + n
    while m > 12:
        y += 1
        m -= 12
    days_in_month = [
        31,
        29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ][m - 1]
    day = min(dt.day, days_in_month)
    return dt.replace(year=y, month=m, day=day)


# -----------------------------
# Generator
# -----------------------------


def _generate_dates_from(
    schedule: dict,
    effective_from: datetime.datetime,
    plan_end: datetime.datetime,
    max_count: int = 1000,
):
    """
    schedule = {
      'interval': int,
      'unit': 'day'|'week'|'month',
      'startDate': ISO string,
      'startTime': 'HH:mm',
      'selectedDays': ['Mon','Fre',...],   # for week
      'end': {'type':'never'|'date'|'count','date': ISO|null, 'count': int|null}
    }
    Returns list[datetime.datetime] (aware, LOCAL TZ).
    """
    interval = int(schedule.get("interval", 1))
    unit = schedule.get("unit", "week")
    selected_days = schedule.get("selectedDays") or []
    start_iso = schedule.get("startDate")
    start_time = (schedule.get("startTime") or "08:00").strip()
    end_cfg = schedule.get("end") or {"type": "never", "date": None, "count": None}

    base_start = _parse_iso(start_iso) if start_iso else _as_aware_local(timezone.now())
    hh, mm = (int(x) for x in (start_time or "08:00").split(":"))
    base_start = base_start.replace(hour=hh, minute=mm, second=0, microsecond=0)

    effective_from = _as_aware_local(effective_from)
    plan_end = _as_aware_local(plan_end)

    cursor = max(base_start, effective_from)

    hard_stop = plan_end
    if (end_cfg.get("type") == "date") and end_cfg.get("date"):
        # Extend to end of day so sessions on the chosen end date are included
        end_dt = _end_of_day(_parse_iso(str(end_cfg["date"])))
        hard_stop = min(hard_stop, end_dt)

    out = []

    if unit == "day":
        while cursor <= hard_stop:
            out.append(cursor)
            if end_cfg.get("type") == "count" and len(out) >= int(end_cfg.get("count") or 0):
                break
            cursor = cursor + datetime.timedelta(days=interval)

    elif unit == "week":
        cursor_day = _ceil_to_day(cursor)
        count = 0
        while cursor_day <= hard_stop and count < max_count:
            for label in selected_days:
                wd = WEEKDAY_MAP.get(label, None)
                if wd is None:
                    continue
                candidate = cursor_day + datetime.timedelta(days=(wd - cursor_day.weekday()) % 7)
                candidate = candidate.replace(hour=hh, minute=mm, second=0, microsecond=0)
                if candidate >= cursor and candidate <= hard_stop:
                    out.append(candidate)
                    if end_cfg.get("type") == "count" and len(out) >= int(end_cfg.get("count") or 0):
                        return out
            cursor_day = cursor_day + datetime.timedelta(weeks=interval)
            count += 1

    elif unit == "month":
        cur = cursor
        while cur <= hard_stop:
            out.append(cur)
            if end_cfg.get("type") == "count" and len(out) >= int(end_cfg.get("count") or 0):
                break
            cur = _advance_month(cur, interval).replace(hour=hh, minute=mm, second=0, microsecond=0)

    return out


def _plan_end_fields(patient) -> str:
    """Information-tab fields that can move the plan end: the study end date wins, as in the profile sync."""
    study_field = "Study / After-Rehab Plan End Date"
    return study_field if patient.study_end_date else f"{study_field} or Rehabilitation End Date"


def _empty_schedule_message(
    *, plan_end_blocks: bool, limit: datetime.datetime, limit_extended: bool, date_label: str, end_fields: str
):
    """User-facing reason a schedule produced no sessions; names the limit only when it is the cause."""
    if not plan_end_blocks:
        return (
            "No sessions could be scheduled with these repeat settings. "
            f"Check the {date_label}, the selected weekdays and the end settings."
        )
    limit_iso = _as_aware_local(limit).date().isoformat()
    if limit_extended:
        # The plan end has passed and a stand-in window applies; it is not the plan's real end date.
        return (
            f"No sessions could be scheduled: sessions can only be booked up to {limit_iso}. "
            f"Choose an earlier {date_label}, or set a later {end_fields} in the Information tab."
        )
    return (
        f"No sessions could be scheduled: the plan ends on {limit_iso}. "
        f"Choose an earlier {date_label}, or set a later {end_fields} in the Information tab."
    )


# -----------------------------
# Modify endpoint
# -----------------------------


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def modify_intervention_from_date(request):
    """
    POST /api/interventions/modify-patient/

    Safe, structured, detailed error handling.
    Always returns:
    {
        "success": false/true,
        "message": "...",
        "field_errors": {...},
        "non_field_errors": [...]
    }
    """
    field_errors = {}
    non_field_errors = []

    def ferr(field, msg):
        field_errors.setdefault(field, []).append(msg)

    def nerr(msg):
        non_field_errors.append(msg)

    # ----------------------
    # Parse JSON safely
    # ----------------------
    try:
        body = json.loads(request.body or "{}")
    except Exception:
        return JsonResponse(
            {
                "success": False,
                "message": "Invalid JSON body.",
                "field_errors": {},
                "non_field_errors": ["Request body is not valid JSON."],
            },
            status=400,
        )

    patient_id = body.get("patientId")
    intervention_id = body.get("interventionId")
    effective_from_raw = body.get("effectiveFrom")
    keep_current = bool(body.get("keep_current", False))
    require_video = bool(body.get("require_video_feedback", False))
    schedule = body.get("schedule")
    notes = body.get("notes")

    # ----------------------
    # Validate required fields
    # ----------------------
    if not patient_id:
        ferr("patientId", "Patient ID is required.")
    if not intervention_id:
        ferr("interventionId", "Intervention ID is required.")
    if not effective_from_raw:
        ferr("effectiveFrom", "Effective-from date is required.")

    if field_errors:
        return JsonResponse(
            {
                "success": False,
                "message": "Validation error.",
                "field_errors": field_errors,
                "non_field_errors": non_field_errors,
            },
            status=400,
        )

    # ----------------------
    # Resolve Patient
    # ----------------------
    try:
        if isinstance(patient_id, str) and len(patient_id) == 24:
            patient = Patient.objects.get(pk=ObjectId(patient_id))
        else:
            patient = Patient.objects.get(userId=ObjectId(patient_id))
    except Patient.DoesNotExist:
        return JsonResponse(
            {
                "success": False,
                "message": "Patient not found.",
                "field_errors": {"patientId": ["No patient exists with this ID."]},
                "non_field_errors": [],
            },
            status=404,
        )

    if not can_access_patient(request, patient):
        return _forbidden_patient()

    # ----------------------
    # Resolve plan
    # ----------------------
    plan = RehabilitationPlan.objects(patientId=patient).first()
    if not plan:
        return JsonResponse(
            {
                "success": False,
                "message": "Rehabilitation plan not found.",
                "field_errors": {},
                "non_field_errors": ["No rehabilitation plan exists for this patient."],
            },
            status=404,
        )

    # ----------------------
    # Find intervention assignment
    # ----------------------
    # Every assignment for this intervention: a legacy duplicate must not keep serving the schedule
    # that is being replaced from effective_from onwards.
    targets = _plan_assignments_for_id(plan, intervention_id)

    if not targets:
        return JsonResponse(
            {
                "success": False,
                "message": "Intervention assignment not found.",
                "field_errors": {"interventionId": ["This intervention is not assigned to the patient."]},
                "non_field_errors": [],
            },
            status=404,
        )

    # ----------------------
    # Parse effectiveFrom
    # ----------------------
    try:
        eff_dt_local = _parse_iso(str(effective_from_raw))
        eff_dt_utc = eff_dt_local.astimezone(datetime.timezone.utc)
    except Exception:
        return JsonResponse(
            {
                "success": False,
                "message": "Invalid effectiveFrom date.",
                "field_errors": {"effectiveFrom": ["Must be ISO format: YYYY-MM-DD or ISO string."]},
                "non_field_errors": [],
            },
            status=400,
        )

    # ----------------------
    # Update flags always
    # ----------------------
    for target in targets:
        target.require_video_feedback = require_video
        if notes is not None:
            target.notes = (notes or "").strip()[:1000]

    # ----------------------
    # Split past/future dates
    # ----------------------
    try:
        # Per assignment, since a legacy plan can hold this intervention more than once and the
        # replaced schedule has to come off all of them.
        dates_utc = [[_as_aware_utc(d) for d in (t.dates or [])] for t in targets]
    except Exception:
        logger.exception("[modify_intervention_from_date] Failed to convert existing UTC dates")
        return JsonResponse(
            {
                "success": False,
                "message": "Internal date conversion error.",
                "field_errors": {},
                "non_field_errors": [],
            },
            status=500,
        )

    past_utc = [[d for d in dates if d < eff_dt_utc] for dates in dates_utc]

    # ----------------------
    # If keep_current → only update flags
    # ----------------------
    if keep_current:
        # Same dates, only rewritten as aware UTC. Sorted because the previous past-then-future
        # reassembly was, and get_patient_plan renders them in stored order.
        for target, dates in zip(targets, dates_utc):
            target.dates = sorted(dates)
        plan.updatedAt = timezone.now()
        plan.save()

        return JsonResponse(
            {
                "success": True,
                "message": "Updated schedule flags.",
                "updatedCount": sum(len(t.dates or []) for t in targets),
                "field_errors": {},
                "non_field_errors": [],
            },
            status=200,
        )

    # ----------------------
    # Else: schedule is required
    # ----------------------
    if not schedule:
        return JsonResponse(
            {
                "success": False,
                "message": "schedule is required when keep_current is false",
                "field_errors": {"schedule": ["Must provide a schedule block."]},
                "non_field_errors": [],
            },
            status=400,
        )

    # ----------------------
    # Generate NEW sessions
    # ----------------------
    try:
        plan_end_local, plan_end_extended = _booking_limit(plan)

        new_local = _generate_dates_from(schedule, eff_dt_local, plan_end_local)
        new_utc = [dt.astimezone(datetime.timezone.utc) for dt in new_local]
    except Exception:
        logger.exception("[modify_intervention_from_date] Schedule generation failed")
        return JsonResponse(
            {
                "success": False,
                "message": "Failed to generate new schedule.",
                "field_errors": {"schedule": ["Schedule generation failed."]},
                "non_field_errors": [],
            },
            status=400,
        )

    if not new_utc:
        # Same schedule without the plan cap: if it yields a session, the plan end is what blocked it.
        end_type = (schedule.get("end") or {}).get("type")
        probe = schedule if end_type == "date" else {**schedule, "end": {"type": "count", "count": 1}}
        far_end = eff_dt_local + datetime.timedelta(days=3650)
        plan_end_blocks = bool(_generate_dates_from(probe, eff_dt_local, far_end))
        return JsonResponse(
            {
                "success": False,
                "message": _empty_schedule_message(
                    plan_end_blocks=plan_end_blocks,
                    limit=plan_end_local,
                    limit_extended=plan_end_extended,
                    date_label="effective date",
                    end_fields=_plan_end_fields(patient),
                ),
                "field_errors": {},
                "non_field_errors": [],
            },
            status=400,
        )

    # Each assignment keeps its own past sessions; the regenerated schedule lands on the canonical
    # one, so the group ends up with exactly one series from effective_from onwards.
    for i, target in enumerate(targets):
        target.dates = past_utc[i] + (new_utc if i == 0 else [])

    plan.updatedAt = timezone.now()
    plan.save()

    return JsonResponse(
        {
            "success": True,
            "message": "Updated schedule.",
            "updatedCount": sum(len(t.dates or []) for t in targets),
            "field_errors": {},
            "non_field_errors": [],
        },
        status=200,
    )


# -----------------------------
# Reschedule single occurrence endpoint
# -----------------------------


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def reschedule_intervention_date(request):
    """
    POST /api/interventions/reschedule-date/

    Moves a single occurrence within an InterventionAssignment.dates list to
    a new datetime (drag-and-drop reschedule). Does not regenerate the
    recurrence and does not touch PatientInterventionLogs. Each successful
    move writes an INTERVENTION_RESCHEDULE activity log.

    Always returns:
    {
        "success": false/true,
        "message": "...",
        "field_errors": {...},
        "non_field_errors": [...]
    }
    """
    field_errors = {}
    non_field_errors = []

    def ferr(field, msg):
        field_errors.setdefault(field, []).append(msg)

    def nerr(msg):
        non_field_errors.append(msg)

    # ----------------------
    # Parse JSON safely
    # ----------------------
    try:
        body = json.loads(request.body or "{}")
    except Exception:
        return JsonResponse(
            {
                "success": False,
                "message": "Invalid JSON body.",
                "field_errors": {},
                "non_field_errors": ["Request body is not valid JSON."],
            },
            status=400,
        )

    patient_id = body.get("patientId")
    intervention_id = body.get("interventionId")
    old_dt_raw = body.get("oldDatetime")
    new_dt_raw = body.get("newDatetime")

    # ----------------------
    # Validate required fields
    # ----------------------
    if not patient_id:
        ferr("patientId", "Patient ID is required.")
    if not intervention_id:
        ferr("interventionId", "Intervention ID is required.")
    if not old_dt_raw:
        ferr("oldDatetime", "Old datetime is required.")
    if not new_dt_raw:
        ferr("newDatetime", "New datetime is required.")

    if field_errors:
        return JsonResponse(
            {
                "success": False,
                "message": "Validation error.",
                "field_errors": field_errors,
                "non_field_errors": non_field_errors,
            },
            status=400,
        )

    # ----------------------
    # Resolve Patient
    # ----------------------
    patient = _resolve_patient_flexible(str(patient_id))
    if not patient:
        return JsonResponse(
            {
                "success": False,
                "message": "Patient not found.",
                "field_errors": {"patientId": ["No patient exists with this ID."]},
                "non_field_errors": [],
            },
            status=404,
        )

    # Patients may reschedule their own sessions.
    if not can_access_patient(request, patient, allow_self=True):
        return _forbidden_patient()

    # ----------------------
    # Resolve plan
    # ----------------------
    plan = RehabilitationPlan.objects(patientId=patient).first()
    if not plan:
        return JsonResponse(
            {
                "success": False,
                "message": "Rehabilitation plan not found.",
                "field_errors": {},
                "non_field_errors": ["No rehabilitation plan exists for this patient."],
            },
            status=404,
        )

    # ----------------------
    # Find intervention assignment
    # ----------------------
    # Every assignment for this intervention: the occurrence being dragged, and anything it could
    # collide with, may sit on a legacy duplicate rather than the first assignment.
    targets = _plan_assignments_for_id(plan, intervention_id)

    if not targets:
        return JsonResponse(
            {
                "success": False,
                "message": "Intervention assignment not found.",
                "field_errors": {"interventionId": ["This intervention is not assigned to the patient."]},
                "non_field_errors": [],
            },
            status=404,
        )

    # ----------------------
    # Parse old/new datetimes
    # ----------------------
    try:
        # oldDatetime may be naive (no offset) — treat as UTC like target.dates,
        # not local time like _parse_iso would.
        old_dt_utc = _as_aware_utc(datetime.datetime.fromisoformat(str(old_dt_raw).replace("Z", "+00:00")))
        new_dt_utc = _parse_iso(str(new_dt_raw)).astimezone(datetime.timezone.utc)
    except Exception:
        return JsonResponse(
            {
                "success": False,
                "message": "Invalid date format.",
                "field_errors": {
                    "oldDatetime": ["Must be ISO format."],
                    "newDatetime": ["Must be ISO format."],
                },
                "non_field_errors": [],
            },
            status=400,
        )

    now_utc = timezone.now().astimezone(datetime.timezone.utc)

    # By local day, not instant: a session moved to today keeps its slot time, which may have passed.
    if _as_aware_local(new_dt_utc).date() < _as_aware_local(now_utc).date():
        return JsonResponse(
            {
                "success": False,
                "message": "Cannot reschedule to a past date.",
                "field_errors": {},
                "non_field_errors": [],
            },
            status=400,
        )

    # ----------------------
    # Locate the occurrence to move
    # ----------------------
    try:
        # One flat list over the whole group: a legacy plan holding this intervention twice shows
        # the union of their sessions, so the occurrence being dragged - and anything it could
        # collide with - may sit on either assignment.
        occurrences = [(t, i, _as_aware_utc(d)) for t in targets for i, d in enumerate(t.dates or [])]
    except Exception:
        logger.exception("[reschedule_intervention_date] Failed to convert existing UTC dates")
        return JsonResponse(
            {
                "success": False,
                "message": "Internal date conversion error.",
                "field_errors": {},
                "non_field_errors": [],
            },
            status=500,
        )

    match = next((o for o in occurrences if abs((o[2] - old_dt_utc).total_seconds()) < 1), None)

    if match is None:
        return JsonResponse(
            {
                "success": False,
                "message": "The requested occurrence was not found.",
                "field_errors": {},
                "non_field_errors": [],
            },
            status=404,
        )

    target, match_index, match_utc = match

    if match_utc < now_utc:
        return JsonResponse(
            {
                "success": False,
                "message": "Cannot reschedule a past occurrence.",
                "field_errors": {},
                "non_field_errors": [],
            },
            status=400,
        )

    # Dropped back on its own slot: nothing moves, so nothing to save or log.
    if abs((new_dt_utc - match_utc).total_seconds()) < 1:
        return JsonResponse(
            {
                "success": True,
                "message": "Session unchanged.",
                "oldDatetime": old_dt_utc.isoformat(),
                "newDatetime": new_dt_utc.isoformat(),
                "field_errors": {},
                "non_field_errors": [],
            },
            status=200,
        )

    # ----------------------
    # Collision check (exclude the slot being moved)
    #
    # Compared by calendar day, not exact instant: the patient/therapist UI
    # groups and displays occurrences per day, so two occurrences of the same
    # intervention landing on the same day would silently collapse into a
    # single visible card even though the plan holds two dates. This also
    # applies to completed occurrences: PatientInterventionLogs records
    # completion per calendar day (not per exact occurrence), so allowing a
    # second same-day occurrence would make the therapist view misattribute
    # the existing completed log to the new, unstarted occurrence.
    # ----------------------
    new_day = _as_aware_local(new_dt_utc).date()
    # `is` on the assignment, not `==`: two duplicate assignments can compare equal by value.
    collides = any(
        _as_aware_local(d).date() == new_day for t, i, d in occurrences if not (t is target and i == match_index)
    )
    if collides:
        return JsonResponse(
            {
                "success": False,
                "message": "A session already exists on that day.",
                "field_errors": {},
                "non_field_errors": [],
            },
            status=400,
        )

    # ----------------------
    # Apply and save
    # ----------------------
    moved = [d for t, i, d in occurrences if t is target and i != match_index]
    moved.append(new_dt_utc)
    target.dates = sorted(moved)

    plan.updatedAt = timezone.now()
    plan.save()

    try:
        # Patients, therapists and admins all move sessions; an unidentified caller is skipped, not guessed.
        caller = _caller_user(request)
        if caller:
            intervention = _safe_intervention(target)
            Logs(
                userId=caller,
                action="INTERVENTION_RESCHEDULE",
                actor_role=caller.role,
                user_agent=(request.headers.get("User-Agent", "") or "")[:300],
                patient=patient,
                details=(
                    f"from={match_utc.isoformat()} to={new_dt_utc.isoformat()} "
                    f"intervention_id={getattr(intervention, 'external_id', '')} "
                    f"intervention={getattr(intervention, 'title', '')}"
                )[:1000],
            ).save()
    except Exception:
        logger.exception("[reschedule_intervention_date] Failed to write activity log")

    return JsonResponse(
        {
            "success": True,
            "message": "Session rescheduled.",
            "oldDatetime": old_dt_utc.isoformat(),
            "newDatetime": new_dt_utc.isoformat(),
            "field_errors": {},
            "non_field_errors": [],
        },
        status=200,
    )


def _therapist_feedback(log, questions_by_id, star_q_ids):
    """A log's feedback as the therapist plan view serializes it, plus its star ratings."""
    entries, ratings = [], []
    for fb in (getattr(log, "feedback", None) or []) if log else []:
        question_id = getattr(getattr(fb, "questionId", None), "id", None)
        question = questions_by_id.get(question_id)
        if question is None:
            continue

        question_data = {
            "id": str(question.id),
            "translations": [{"language": tr.language, "text": tr.text} for tr in question.translations],
        }

        answer_data = [
            {
                "key": opt.key,
                "translations": [{"language": tr.language, "text": tr.text} for tr in opt.translations],
            }
            for opt in (fb.answerKey or [])
        ]

        entries.append(
            {
                "question": question_data,
                "comment": fb.comment,
                "audio_url": getattr(fb, "audio_url", None),
                "answer": answer_data,
            }
        )

        # Only star-rating questions feed the average, not e.g. a difficulty scale.
        rating = _star_rating_value(question.id, fb.answerKey, star_q_ids)
        if rating is not None:
            ratings.append(rating)
    return entries, ratings


def _feedback_questions_by_id(logs) -> dict:
    """The FeedbackQuestions these logs' feedback answers, fetched in one query."""
    ids = {
        getattr(fb.questionId, "id", None)
        for lg in logs
        for fb in (getattr(lg, "feedback", None) or [])
        if getattr(fb, "questionId", None) is not None
    }
    ids.discard(None)
    return {q.id: q for q in FeedbackQuestion.objects(id__in=ids)}


def _patient_ratings_for_therapist(patient, library_logs, star_q_ids):
    """Every star rating the patient gave per intervention, from any plan or the library, grouped by external_id."""
    # Only the two fields read here: a long history means many session logs.
    session_logs = PatientInterventionLogs.objects(userId=patient).only("interventionId", "feedback").no_dereference()
    values_by_variant: dict = {}
    for log in list(session_logs) + list(library_logs):
        for fb in log.feedback or []:
            value = _star_rating_value(getattr(fb.questionId, "id", None), fb.answerKey, star_q_ids)
            if value is not None:
                values_by_variant.setdefault(log.interventionId.id, []).append(value)
    if not values_by_variant:
        return []

    refs = _intervention_refs(values_by_variant)
    groups: dict = {}
    for variant_id, values in values_by_variant.items():
        ref = refs[str(variant_id)]
        group = groups.setdefault(ref, {"_id": str(variant_id), "external_id": ref, "values": []})
        group["values"].extend(values)
    return [
        {
            "_id": g["_id"],
            "external_id": g["external_id"],
            "ratingCount": len(g["values"]),
            "averageRating": round(sum(g["values"]) / len(g["values"]), 1),
        }
        for g in groups.values()
    ]


def _library_completions_for_therapist(library_logs, questions_by_id, star_q_ids) -> list:
    """Library logs grouped per intervention (by external_id), each entry shaped like a plan date."""
    refs = _intervention_refs({lg.interventionId.id for lg in library_logs})
    groups: dict = {}
    for lg in library_logs:
        raw_id = str(lg.interventionId.id)
        group = groups.setdefault(
            refs[raw_id],
            {"_id": raw_id, "external_id": refs[raw_id], "dates": [], "completed_days": set(), "ratings": []},
        )
        feedback, ratings = _therapist_feedback(lg, questions_by_id, star_q_ids)
        completed = "completed" in (lg.status or [])
        if completed:
            # Days, not logs: two writes racing on one day can leave a duplicate log.
            group["completed_days"].add(lg.date.date())
        group["ratings"].extend(ratings)
        group["dates"].append(
            {
                "datetime": _as_aware_utc(lg.createdAt or lg.date).isoformat(),
                "status": "completed" if completed else "",
                "source": "library",
                "feedback": feedback,
            }
        )

    out = []
    for group in groups.values():
        ratings = group.pop("ratings")
        group["completedCount"] = len(group.pop("completed_days"))
        group["dates"].sort(key=lambda d: d["datetime"])
        group["ratingCount"] = len(ratings)
        group["averageRating"] = round(sum(ratings) / len(ratings), 1) if ratings else 0
        out.append(group)
    return out


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_patient_plan_for_therapist(request, patient_id):
    """
    GET /api/patients/rehabilitation-plan/therapist/<patient_id>/
    Retrieves a structured rehabilitation plan for therapist overview.

    Success (200):
    {
        "success": true,
        "startDate": "...",
        "endDate": "...",
        ...
        "interventions": [...]
    }

    No plan (200):
    {
        "success": false,
        "message": "No rehabilitation plan found",
        "rehab_plan": []
    }

    Errors:
    {
        "success": false,
        "error": "...",
        "details": "..."   # only for 5xx / debugging
    }
    """
    try:
        patient = _resolve_patient_flexible(patient_id)
        if not patient:
            logger.warning("[get_patient_plan_for_therapist] Could not resolve patient (identifier redacted)")
            return JsonResponse(
                {
                    "success": False,
                    "error": "Patient not found",
                    "message": "No patient could be found for the given identifier.",
                },
                status=404,
            )

        if not can_access_patient(request, patient):
            return JsonResponse(
                {"success": False, "error": "You are not authorised to access this patient's data."},
                status=403,
            )

        # .first(), like every other plan reader: .get() raised an uncaught MultipleObjectsReturned
        # for a patient who ended up with two plan docs, and there is no unique index preventing that.
        plan = RehabilitationPlan.objects(patientId=patient).first()
        if plan is None:
            logger.info(
                "[get_patient_plan_for_therapist] No rehab plan found for resolved patient (identifier redacted)"
            )
            # The library needs no plan, so what the patient did there is still shown.
            library_logs = list(LibraryInterventionLogs.objects(userId=patient).no_dereference())
            star_q_ids = set(_get_star_q_ids())
            return JsonResponse(
                {
                    "success": False,
                    "message": "No rehabilitation plan found",
                    "rehab_plan": [],
                    "viewed_interventions": _viewed_intervention_refs(_accessed_logs(patient)),
                    "library_completions": _library_completions_for_therapist(
                        library_logs, _feedback_questions_by_id(library_logs), star_q_ids
                    ),
                    "patient_ratings": _patient_ratings_for_therapist(patient, library_logs, star_q_ids),
                },
                status=200,
            )

        # ── Adherence (7d & overall) ─────────────────────────────
        adh_7, adh_total = _adherence(patient)

        today = timezone.localdate()
        plan_data = {
            "success": True,
            "startDate": plan.startDate.isoformat() if plan.startDate else None,
            "endDate": plan.endDate.isoformat() if plan.endDate else None,
            "status": plan.status,
            "createdAt": plan.createdAt.isoformat() if plan.createdAt else None,
            "updatedAt": plan.updatedAt.isoformat() if plan.updatedAt else None,
            "adherence_rate": adh_7,
            "adherence_total": adh_total,
            "interventions": [],
        }

        # Group assignments by external_id to avoid showing duplicates when the
        # same intervention was added in multiple language variants.
        _seen_ext: dict = {}
        for _a in plan.interventions:
            # _safe_intervention, not attribute access: a deleted Intervention raises on
            # dereference, and one dangling ref took the whole dashboard down.
            _iv = _safe_intervention(_a)
            if _iv is None:
                logger.warning("[get_patient_plan_for_therapist] Skipping dangling assignment on plan=%s", plan.id)
                continue
            _ext = getattr(_iv, "external_id", None) or str(_iv.id)
            if _ext not in _seen_ext:
                _seen_ext[_ext] = {
                    "canonical": _a,
                    "intervention": _iv,
                    "all_dates": list(_a.dates),
                }
            else:
                # Compared on the local day, like every consumer of these dates: naive values come
                # back from Mongo as UTC, so _d.date() dropped a session sitting either side of
                # local midnight into the wrong day and deduped it against the wrong neighbour.
                _existing_days = {_local_day(_d) for _d in _seen_ext[_ext]["all_dates"]}
                for _d in _a.dates:
                    _day = _local_day(_d)
                    if _day not in _existing_days:
                        _seen_ext[_ext]["all_dates"].append(_d)
                        _existing_days.add(_day)

        _groups = list(_seen_ext.values())
        variant_ids = _variant_ids_by_intervention(g["intervention"] for g in _groups)
        star_q_ids = set(_get_star_q_ids())

        # One log fetch and one FeedbackQuestion fetch for the whole plan, instead of a pair per intervention group.
        _plan_variant_ids = [vid for g in _groups for vid in variant_ids[g["intervention"].pk]]
        _plan_logs = list(
            PatientInterventionLogs.objects(
                userId=patient,
                rehabilitationPlanId=plan,
                interventionId__in=_plan_variant_ids,
            ).no_dereference()
        )
        _logs_by_variant_id: dict = {}
        for _log in _plan_logs:
            _logs_by_variant_id.setdefault(_log.interventionId.id, []).append(_log)

        # Never merged into the plan's dates: library completions are listed apart (library_completions).
        _library_logs = list(LibraryInterventionLogs.objects(userId=patient).no_dereference())
        _questions_by_id = _feedback_questions_by_id(_plan_logs + _library_logs)
        accessed_logs = _accessed_logs(patient, since=_accessed_since(plan))
        plan_data["viewed_interventions"] = _viewed_intervention_refs(accessed_logs)
        plan_data["library_completions"] = _library_completions_for_therapist(
            _library_logs, _questions_by_id, star_q_ids
        )

        plan_data["patient_ratings"] = _patient_ratings_for_therapist(patient, _library_logs, star_q_ids)

        for _group in _groups:
            assignment = _group["canonical"]
            intervention = _group["intervention"]
            all_dates = sorted(_group["all_dates"])
            # Every variant of the external_id, not just the assigned ones, so a log recorded
            # under a different variant is still counted. Scoped to this plan like get_patient_plan,
            # or a patient with a second plan doc gets different counts in the two views.
            logs = [log for vid in variant_ids[intervention.pk] for log in _logs_by_variant_id.get(vid, [])]
            questions_by_id = _questions_by_id
            accessed_days = _accessed_days(accessed_logs, intervention, variant_ids[intervention.pk])
            moved_from = _patient_moved_from(accessed_logs, intervention)

            intervention_dates = []
            completed_count = 0
            current_total_count = 0

            for date in all_dates:
                date_local = _local_day(date)
                log = next((l for l in logs if _as_aware_local(l.date).date() == date_local), None)

                if log and "completed" in (log.status or []):
                    status = "completed"
                    completed_count += 1
                    current_total_count += 1
                elif date_local in accessed_days:
                    status = "accessed"
                    if date_local < today:
                        current_total_count += 1
                elif date_local < today:
                    status = "missed"
                    current_total_count += 1
                elif date_local == today:
                    status = "today"
                else:
                    status = "upcoming"

                feedback_entries, _ = _therapist_feedback(log, questions_by_id, star_q_ids)

                # Video feedback if present
                video_feedback = None
                if log and getattr(log, "video_url", None):
                    normalized_url = urljoin(settings.MEDIA_HOST, log.video_url)
                    video_feedback = {
                        "video_url": normalized_url,
                        "video_expired": getattr(log, "video_expired", False),
                        "comment": getattr(log, "comments", "") or "",
                    }

                # A completed session shows when the patient submitted it; any other keeps its planned slot,
                # which dragging, rescheduling and removing it rely on.
                shown_at_submission = status == "completed" and getattr(log, "createdAt", None) is not None
                display_dt = log.createdAt if shown_at_submission else date
                intervention_dates.append(
                    {
                        # Attach the UTC offset explicitly — a naive isoformat string
                        # gets misparsed as local time by the frontend's `new Date()`.
                        "datetime": _as_aware_utc(display_dt).isoformat(),
                        **({"planned_datetime": _as_aware_utc(date).isoformat()} if shown_at_submission else {}),
                        **({"moved_from": moved_from[date_local].isoformat()} if date_local in moved_from else {}),
                        "status": status,
                        "feedback": feedback_entries,
                        **({"video": video_feedback} if video_feedback else {}),
                    }
                )

            plan_data["interventions"].append(
                {
                    "_id": str(intervention.id),
                    "external_id": getattr(intervention, "external_id", None),
                    "title": intervention.title,
                    "aim": intervention.aim,
                    "frequency": assignment.frequency,
                    "notes": assignment.notes,
                    "dates": intervention_dates,
                    "totalCount": len(all_dates),
                    "currentTotalCount": current_total_count,
                    "completedCount": completed_count,
                    "duration": getattr(intervention, "duration", 0),
                }
            )

        return JsonResponse(plan_data, safe=False, status=200)

    except Patient.DoesNotExist:
        logger.warning("[get_patient_plan_for_therapist] Patient.DoesNotExist (identifier redacted)")
        return JsonResponse(
            {
                "success": False,
                "error": "Patient not found",
                "message": "No patient could be found for the given identifier.",
            },
            status=404,
        )
    except Exception as e:
        logger.error(
            "[get_patient_plan_for_therapist] Unexpected error: %s",
            str(e),
            exc_info=True,
        )
        return JsonResponse(
            {
                "success": False,
                "error": "Internal Server Error",
                "message": "An unexpected error occurred while loading the rehabilitation plan.",
            },
            status=500,
        )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def remove_intervention_from_patient(request):
    """
    POST /api/interventions/remove-from-patient/

    Removes scheduled dates for a specific intervention from a patient's plan.

    By default, removes all *future* scheduled dates (past/today dates are kept).
    If an optional "datetime" field is supplied, only that single future
    occurrence is removed instead — other future dates for the intervention
    are left untouched.

    Success:
    {
        "success": true,
        "message": "Intervention dates removed successfully."
    }

    Validation / input error:
    {
        "success": false,
        "message": "Missing required parameters",
        "field_errors": { "intervention": "...", "patientId": "..." }
    }

    Server error:
    {
        "success": false,
        "error": "Internal Server Error",
        "message": "An unexpected error occurred."
    }
    """
    try:
        data = json.loads(request.body or "{}")
    except Exception:
        return JsonResponse(
            {
                "success": False,
                "message": "Invalid JSON payload.",
                "non_field_errors": ["Could not parse request body."],
            },
            status=400,
        )

    # Extract fields
    intervention_id = data.get("intervention")
    patient_id = data.get("patientId")
    occurrence_datetime_raw = data.get("datetime")

    # Validate required parameters
    field_errors = {}

    if not patient_id:
        field_errors["patientId"] = ["This field is required."]

    if not intervention_id:
        field_errors["intervention"] = ["This field is required."]

    if field_errors:
        return JsonResponse(
            {
                "success": False,
                "message": "Missing required parameters.",
                "field_errors": field_errors,
            },
            status=400,
        )

    occurrence_dt_utc = None
    if occurrence_datetime_raw:
        try:
            occurrence_dt_utc = _as_aware_utc(
                datetime.datetime.fromisoformat(str(occurrence_datetime_raw).replace("Z", "+00:00"))
            )
        except Exception:
            return JsonResponse(
                {
                    "success": False,
                    "message": "Invalid date format.",
                    "field_errors": {"datetime": ["Must be ISO format."]},
                },
                status=400,
            )

    # Try processing
    try:
        patient = Patient.objects.get(id=ObjectId(patient_id))
    except Patient.DoesNotExist:
        logger.warning("[remove_intervention_from_patient] Patient not found for supplied identifier.")
        return JsonResponse(
            {
                "success": False,
                "message": "Patient not found.",
                "error": "PatientNotFound",
            },
            status=404,
        )

    if not can_access_patient(request, patient):
        return _forbidden_patient()

    # .first(), like every other plan reader: .get() raised an uncaught MultipleObjectsReturned
    # for a patient who ended up with two plan docs, and there is no unique index preventing that.
    plan = RehabilitationPlan.objects(patientId=patient).first()
    if plan is None:
        logger.warning("[remove_intervention_from_patient] Plan not found for supplied patient identifier.")
        return JsonResponse(
            {
                "success": False,
                "message": "Rehabilitation plan not found.",
                "error": "PlanNotFound",
            },
            status=404,
        )

    try:
        now = timezone.now()
        occurrence_found = False

        # Every assignment for this intervention, so a legacy duplicate does not keep the sessions
        # the therapist just removed - both plan views would still show them.
        assignments = _plan_assignments_for_id(plan, intervention_id)

        if not assignments:
            return JsonResponse(
                {
                    "success": False,
                    "message": "Intervention not assigned to this patient.",
                    "error": "InterventionNotFound",
                },
                status=404,
            )

        now_utc = _as_aware_utc(now)
        if occurrence_dt_utc is not None:
            # Remove only the single matching future occurrence, leaving
            # every other scheduled date (past or future) untouched.
            # Matched in UTC (like reschedule_intervention_date) since
            # naive Mongo dates are stored as UTC instants, not local time.
            for assignment in assignments:
                remaining = []
                for d in assignment.dates:
                    d_utc = _as_aware_utc(d)
                    if d_utc > now_utc and abs((d_utc - occurrence_dt_utc).total_seconds()) < 1:
                        occurrence_found = True
                        continue
                    remaining.append(d)
                assignment.dates = remaining
        else:
            # Keep only past dates. Compared in UTC like the branch above, since naive Mongo
            # dates are stored as UTC instants; reading them as local dated them back by the
            # local offset, so a session due within it looked past and survived the removal.
            for assignment in assignments:
                assignment.dates = [d for d in assignment.dates if _as_aware_utc(d) <= now_utc]

        if occurrence_dt_utc is not None and not occurrence_found:
            return JsonResponse(
                {
                    "success": False,
                    "message": "The requested occurrence was not found.",
                    "error": "OccurrenceNotFound",
                },
                status=404,
            )

        # Remove empty assignments
        plan.interventions = [a for a in plan.interventions if a.dates]
        plan.updatedAt = timezone.now()
        plan.save()

        return JsonResponse(
            {
                "success": True,
                "message": "Intervention dates removed successfully.",
            },
            status=200,
        )

    except Exception as e:
        logger.error(
            "[remove_intervention_from_patient] Unexpected error while removing intervention from patient: %s",
            str(e),
            exc_info=True,
        )
        return JsonResponse(
            {
                "success": False,
                "error": "Internal Server Error",
                "message": "An unexpected error occurred.",
            },
            status=500,
        )


@api_view(["GET", "POST"])
@permission_classes([IsAuthenticated])
def initial_patient_questionaire(request, patient_id):
    """
    GET /users/<patient_id>/initial-questionaire/
        → {"success": true, "requires_questionnaire": true|false}

    POST /users/<patient_id>/initial-questionaire/
        → Saves questionnaire
        → Returns success or field_errors
    """

    def error_response(message, status=400, field_errors=None, non_field=None):
        resp = {
            "success": False,
            "message": message,
        }
        if field_errors:
            resp["field_errors"] = field_errors
        if non_field:
            resp["non_field_errors"] = non_field
        return JsonResponse(resp, status=status)

    # ----------------------------
    # Load patient
    # ----------------------------
    try:
        patient = Patient.objects.get(userId=ObjectId(patient_id))
    except Patient.DoesNotExist:
        logger.warning("[initial_patient_questionaire] Patient not found for provided patient identifier.")
        return error_response("Patient not found.", status=404)

    if not can_access_patient(request, patient, allow_self=True):
        return _forbidden_patient()

    # ----------------------------
    # GET → check if questionnaire is needed
    # ----------------------------
    if request.method == "GET":
        # If the questionnaire is disabled for this patient, never prompt it
        if not patient.initial_questionnaire_enabled:
            return JsonResponse({"success": True, "requires_questionnaire": False}, status=200)

        missing = not all(
            [
                patient.level_of_education,
                patient.professional_status,
                patient.marital_status,
                patient.lifestyle,
                patient.personal_goals,
            ]
        )

        return JsonResponse({"success": True, "requires_questionnaire": missing}, status=200)

    # ----------------------------
    # POST → submit questionnaire
    # ----------------------------
    if request.method == "POST":
        try:
            data = json.loads(request.body or "{}")
        except Exception as e:
            return error_response(
                "Invalid JSON payload.",
                field_errors=None,
                non_field=["Could not parse JSON."],
                details=str(e),
                status=400,
            )

        required_fields = [
            "level_of_education",
            "professional_status",
            "marital_status",
            "lifestyle",
            "personal_goals",
        ]

        field_errors = {}
        for f in required_fields:
            if not data.get(f):
                field_errors[f] = ["This field is required."]

        if field_errors:
            return error_response(
                "Some required fields are missing.",
                field_errors=field_errors,
                status=400,
            )

        # Save values
        for key in required_fields:
            setattr(patient, key, data.get(key))

        patient.save()

        return JsonResponse(
            {
                "success": True,
                "message": "Initial questionnaire submitted successfully.",
            },
            status=201,
        )

    # ----------------------------
    # Invalid Method
    # ----------------------------
    return JsonResponse(
        {
            "success": False,
            "error": "Method not allowed",
            "message": "This endpoint only supports GET and POST.",
        },
        status=405,
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_patient_healthstatus_history(request, patient_id):
    """
    GET /api/patients/healthstatus-history/<patient_id>/
    Returns all non-intervention (Healthstatus) feedbacks over time.
    """

    try:
        patient = Patient.objects.get(userId=ObjectId(patient_id))
        if not can_access_patient(request, patient, allow_self=True):
            return _forbidden_patient()

        # Fetch all FeedbackQuestions of type "Healthstatus"
        questions = FeedbackQuestion.objects(questionSubject="Healthstatus")

        # Map questionId to metadata
        question_map = {
            str(q.id): {
                "questionKey": q.questionKey,
                "icfCode": q.icfCode,
                "answerType": q.answer_type,
                "translations": [{"language": tr.language, "text": tr.text} for tr in q.translations],
                "answerMap": {
                    opt.key: [{"language": tr.language, "text": tr.text} for tr in opt.translations]
                    for opt in (q.possibleAnswers or [])
                },
            }
            for q in questions
        }

        # Fetch all PatientICFRating entries
        ratings = PatientICFRating.objects(patientId=patient).order_by("date")

        result = []

        for rating in ratings:
            for entry in rating.feedback_entries:
                qid = str(entry.questionId.id) if entry.questionId and hasattr(entry.questionId, "id") else None
                if not qid or qid not in question_map:
                    continue

                qmeta = question_map[qid]
                result.append(
                    {
                        "questionKey": qmeta["questionKey"],
                        "icfCode": qmeta["icfCode"],
                        "date": rating.date.isoformat(),
                        "answers": [
                            {
                                "key": ans.key,
                                "translations": [{"language": t.language, "text": t.text} for t in ans.translations],
                            }
                            for ans in entry.answerKey
                        ],
                        "comment": entry.comment,
                        "questionTranslations": qmeta["translations"],
                        "answerType": qmeta["answerType"],
                    }
                )

        return JsonResponse({"history": result}, safe=False)

    except Patient.DoesNotExist:
        return JsonResponse({"error": "Patient not found"}, status=404)

    except Exception as e:
        logger.error(f"[get_patient_healthstatus_history] {str(e)}", exc_info=True)
        return JsonResponse({"error": "Internal Server Error"}, status=500)


def _iso(dt):
    """Return ISO 8601 string for dt or None."""
    if dt is None:
        return None
    # support both date and datetime
    if isinstance(dt, datetime.date) and not isinstance(dt, datetime.datetime):
        return datetime.datetime(dt.year, dt.month, dt.day, tzinfo=datetime.timezone.utc).isoformat()
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, datetime.timezone.utc)
    return dt.isoformat()


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_combined_health_data(request, patient_id):
    try:
        if not patient_id or patient_id == "null":
            return JsonResponse({"error": "Invalid patient ID"}, status=400)

        # resolve patient by pk or userId
        try:
            patient = Patient.objects.get(pk=patient_id)
        except Exception:
            patient = Patient.objects.get(userId=ObjectId(patient_id))
        if not can_access_patient(request, patient, allow_self=True):
            return _forbidden_patient()

        # ---------- date window ----------
        from_str = request.GET.get("from")
        to_str = request.GET.get("to")

        if from_str and to_str:
            from_date = datetime.datetime.strptime(from_str, "%Y-%m-%d")
            to_date = datetime.datetime.strptime(to_str, "%Y-%m-%d")
        else:
            to_date = timezone.now()
            from_date = to_date - datetime.timedelta(days=30)

        # normalize to full days (aware)
        from_datetime = (
            timezone.make_aware(
                datetime.datetime.combine(from_date.date(), datetime.time.min),
                datetime.timezone.utc,
            )
            if timezone.is_naive(from_date)
            else datetime.datetime.combine(from_date.date(), datetime.time.min).replace(tzinfo=from_date.tzinfo)
        )

        to_datetime = (
            timezone.make_aware(
                datetime.datetime.combine(to_date.date(), datetime.time.max),
                datetime.timezone.utc,
            )
            if timezone.is_naive(to_date)
            else datetime.datetime.combine(to_date.date(), datetime.time.max).replace(tzinfo=to_date.tzinfo)
        )

        # ---------- 1) Wearable + Manual vitals merge ----------
        # Merge GH + Fitbit records so therapist view matches patient view.
        # Using from_datetime/to_datetime (timezone-aware, full-day bounds) avoids
        # excluding records stored after midnight on the last day of the range.
        fitbit_entries = sorted(
            fetch_merged_wearable_records(patient.userId, from_datetime, to_datetime),
            key=lambda e: e.date,
        )

        # manual vitals in the same window (latest weight and latest BP per day, which can be in separate records)
        vitals_start, vitals_end = local_day_bounds(from_datetime.date(), to_datetime.date())
        vitals = PatientVitals.objects(patientId=patient, date__gte=vitals_start, date__lte=vitals_end).order_by("date")

        manual_by_day: dict[datetime.date, SimpleNamespace] = {}
        for v in vitals:
            man = manual_by_day.setdefault(
                _local_day(v.date), SimpleNamespace(weight_kg=None, bp_sys=None, bp_dia=None)
            )
            if v.weight_kg is not None:
                man.weight_kg = v.weight_kg
            if v.bp_sys is not None or v.bp_dia is not None:
                man.bp_sys, man.bp_dia = v.bp_sys, v.bp_dia

        fitbit_data = []
        # existing Fitbit days
        for entry in fitbit_entries:
            day = entry.date.date()
            man = manual_by_day.get(day)

            weight_val = man.weight_kg if (man and man.weight_kg is not None) else getattr(entry, "weight", None)

            bp_obj = None
            if man and (man.bp_sys is not None or man.bp_dia is not None):
                bp_obj = {
                    "systolic": man.bp_sys,
                    "diastolic": man.bp_dia,
                    "source": "manual",
                }
            else:
                fb_bp = getattr(entry, "blood_pressure", None)
                if fb_bp:
                    bp_obj = {
                        "systolic": getattr(fb_bp, "systolic", None),
                        "diastolic": getattr(fb_bp, "diastolic", None),
                        "source": "fitbit",
                    }

            # map HR zones and sleep to plain dicts
            zones = [
                {
                    "name": z.name,
                    "minutes": z.minutes,
                    "caloriesOut": z.caloriesOut,
                    "min": z.min,
                    "max": z.max,
                }
                for z in (entry.heart_rate_zones or [])
            ]

            if entry.sleep:
                # if sleep start/end are datetimes, convert to strings
                sleep_start = getattr(entry.sleep, "sleep_start", None)
                sleep_end = getattr(entry.sleep, "sleep_end", None)
                sleep_obj = {
                    "sleep_duration": getattr(entry.sleep, "sleep_duration", None),
                    "minutes_asleep": getattr(entry.sleep, "minutes_asleep", None),
                    "sleep_start": (
                        _iso(sleep_start)
                        if isinstance(sleep_start, (datetime.datetime, datetime.date))
                        else sleep_start
                    ),
                    "sleep_end": (
                        _iso(sleep_end) if isinstance(sleep_end, (datetime.datetime, datetime.date)) else sleep_end
                    ),
                    "awakenings": getattr(entry.sleep, "awakenings", None),
                }
            else:
                sleep_obj = None

            fitbit_data.append(
                {
                    "date": entry.date.strftime("%Y-%m-%d"),
                    "steps": entry.steps,
                    "resting_heart_rate": entry.resting_heart_rate,
                    "floors": entry.floors,
                    "distance": entry.distance,
                    "calories": entry.calories,
                    "active_minutes": entry.active_minutes,
                    "lightly_active_minutes": getattr(entry, "lightly_active_minutes", None),
                    "inactivity_minutes": getattr(entry, "inactivity_minutes", None),
                    "heart_rate_zones": zones,
                    "sleep": sleep_obj,
                    "breathing_rate": entry.breathing_rate,
                    "hrv": entry.hrv,
                    "exercise": entry.exercise,
                    # unified vitals
                    "weight": weight_val,
                    "blood_pressure": bp_obj,
                    # unified vitals + wear time for frontend
                    "weight_kg": weight_val,
                    "bp_sys": bp_obj["systolic"] if bp_obj else None,
                    "bp_dia": bp_obj["diastolic"] if bp_obj else None,
                    "wear_time_minutes": getattr(entry, "wear_time_minutes", None),
                    "max_heart_rate": getattr(entry, "max_heart_rate", None),
                    "active_zone_minutes": getattr(entry, "active_zone_minutes", None),
                }
            )

        fitbit_days = {datetime.datetime.strptime(r["date"], "%Y-%m-%d").date() for r in fitbit_data}

        # add manual-only days (no Fitbit row that day)
        for day, man in manual_by_day.items():
            if day in fitbit_days:
                continue
            fitbit_data.append(
                {
                    "date": day.strftime("%Y-%m-%d"),
                    "steps": None,
                    "resting_heart_rate": None,
                    "floors": None,
                    "distance": None,
                    "calories": None,
                    "active_minutes": None,
                    "lightly_active_minutes": None,
                    "inactivity_minutes": None,
                    "heart_rate_zones": [],
                    "sleep": None,
                    "breathing_rate": None,
                    "hrv": None,
                    "exercise": None,
                    "weight": man.weight_kg,
                    "blood_pressure": (
                        {
                            "systolic": man.bp_sys,
                            "diastolic": man.bp_dia,
                            "source": "manual",
                        }
                        if (man.bp_sys is not None or man.bp_dia is not None)
                        else None
                    ),
                    "weight_kg": man.weight_kg,
                    "bp_sys": man.bp_sys,
                    "bp_dia": man.bp_dia,
                    "wear_time_minutes": None,
                    "max_heart_rate": None,
                    "active_zone_minutes": None,
                }
            )

        fitbit_data.sort(key=lambda r: r["date"])

        # ---------- 2) Questionnaire ----------
        questions = FeedbackQuestion.objects(questionSubject="Healthstatus")
        question_map = {
            str(q.id): {
                "questionKey": q.questionKey,
                "icfCode": q.icfCode,
                "answerType": q.answer_type,
                "translations": [{"language": tr.language, "text": tr.text} for tr in q.translations],
                "answerMap": {
                    opt.key: [{"language": tr.language, "text": tr.text} for tr in opt.translations]
                    for opt in (q.possibleAnswers or [])
                },
            }
            for q in questions
        }

        feedback_result = []
        ratings = PatientICFRating.objects(patientId=patient, date__gte=from_date, date__lte=to_date).order_by("date")

        for rating in ratings:
            for ent in rating.feedback_entries:
                if not getattr(ent, "questionId", None):
                    continue
                try:
                    qid = str(ent.questionId.id)
                except Exception:
                    continue
                if qid not in question_map:
                    continue

                parsed_answers = []
                for ans in ent.answerKey or []:
                    if hasattr(ans, "key"):
                        parsed_answers.append(
                            {
                                "key": ans.key,
                                "translations": [
                                    {"language": t.language, "text": t.text}
                                    for t in (getattr(ans, "translations", None) or [])
                                ],
                            }
                        )
                    else:
                        parsed_answers.append(
                            {
                                "key": str(ans),
                                "translations": [{"language": "en", "text": str(ans)}],
                            }
                        )

                audio_url = getattr(ent, "audio_url", None)
                if audio_url and not str(audio_url).lower().startswith(("http://", "https://")):
                    audio_url = urljoin(settings.MEDIA_HOST, str(audio_url))

                media_urls = [audio_url] if audio_url else []

                qmeta = question_map[qid]
                feedback_result.append(
                    {
                        "questionKey": qmeta["questionKey"],
                        "icfCode": qmeta["icfCode"],
                        "date": _iso(rating.date),
                        "answers": parsed_answers,
                        "comment": ent.comment,
                        "audio_url": audio_url,
                        "media_urls": media_urls,
                        "questionTranslations": qmeta["translations"],
                        "answerType": qmeta["answerType"],
                    }
                )

        # ---------- 3) Adherence (daily) ----------
        adherence = []
        try:
            plan = RehabilitationPlan.objects(patientId=patient).first()
        except Exception:
            plan = None

        # buckets for scheduled/completed
        scheduled_by_day: dict[datetime.date, int] = {}
        if plan:
            for ia in getattr(plan, "interventions", []) or []:
                for d in getattr(ia, "dates", []) or []:
                    # convert each date to a timezone-aware datetime if possible
                    dt = None
                    if isinstance(d, datetime.datetime):
                        dt = d
                    else:
                        # robust parse for mongo Date/str
                        try:
                            dt = datetime.datetime.fromisoformat(str(d))
                        except Exception:
                            # last resort: treat as date
                            try:
                                dt = datetime.datetime.combine(d, datetime.time.min)
                            except Exception:
                                continue
                    if timezone.is_naive(dt):
                        dt = timezone.make_aware(dt, datetime.timezone.utc)
                    if from_datetime <= dt <= to_datetime:
                        # Local day, not dt.date(): the completed buckets below key off naive-local
                        # log dates, so a UTC day here put a session and its completion on
                        # different rows whenever the session sat within the offset of midnight.
                        day = timezone.localtime(dt).date()
                        scheduled_by_day[day] = scheduled_by_day.get(day, 0) + 1

        completed_by_day: dict[datetime.date, int] = {}
        logs = PatientInterventionLogs.objects(userId=patient, date__gte=from_datetime, date__lte=to_datetime)
        for lg in logs:
            dt = getattr(lg, "date", None)
            if not isinstance(dt, datetime.datetime):
                continue
            status = getattr(lg, "status", "")
            is_completed = False
            if isinstance(status, str):
                is_completed = "completed" in status.lower()
            elif isinstance(status, (list, tuple)):
                is_completed = any("completed" in str(s).lower() for s in status)
            if is_completed:
                day = dt.date()
                completed_by_day[day] = completed_by_day.get(day, 0) + 1

        day = from_datetime.date()
        end_day = to_datetime.date()
        while day <= end_day:
            s = scheduled_by_day.get(day, 0)
            c = completed_by_day.get(day, 0)
            pct = round(100 * c / s) if s > 0 else None
            adherence.append(
                {
                    "date": day.strftime("%Y-%m-%d"),
                    "scheduled": int(s),
                    "completed": int(c),
                    "pct": pct,
                }
            )
            day += datetime.timedelta(days=1)

        # ---------- response ----------
        return JsonResponse(
            {
                "fitbit": fitbit_data,
                "questionnaire": feedback_result,
                "adherence": adherence,
            },
            safe=False,
        )

    except Patient.DoesNotExist:
        return JsonResponse({"error": "Patient not found"}, status=404)
    except Exception as e:
        # ensure you have `logger` defined; otherwise replace with print
        logger.error(f"[get_combined_health_data] {str(e)}", exc_info=True)
        return JsonResponse({"error": "Internal Server Error"}, status=500)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def add_manual_vitals(request, patient_id: str):

    patient = _resolve_patient(patient_id)
    if not patient:
        return JsonResponse({"error": "Patient not found"}, status=404)

    if not can_access_patient(request, patient, allow_self=True):
        return _forbidden_patient()

    # Parse JSON
    try:
        body = json.loads(request.body or "{}")
    except Exception:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"error": "Invalid JSON body"}, status=400)

    # Parse date
    when_str = body.get("date")
    if when_str:
        try:
            dt = datetime.datetime.fromisoformat(when_str.replace("Z", "+00:00"))
        except Exception:
            return JsonResponse({"error": "Invalid 'date' (use ISO 8601)."}, status=400)
    else:
        dt = timezone.now()

    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, datetime.timezone.utc)

    # The message is built here, not from the exception, so no exception text reaches the client.
    vitals = {}
    for field, (low, high) in _VITAL_RANGES.items():
        try:
            vitals[field] = _parse_vital(body, field)
        except ValueError:
            return JsonResponse({"error": f"Invalid '{field}' (must be between {low} and {high})."}, status=400)
    weight_kg, bp_sys, bp_dia = vitals["weight_kg"], vitals["bp_sys"], vitals["bp_dia"]

    if weight_kg is None and bp_sys is None and bp_dia is None:
        return JsonResponse({"error": "No vitals provided"}, status=400)
    if (bp_sys is None) != (bp_dia is None):
        return JsonResponse({"error": "'bp_sys' and 'bp_dia' must be sent together."}, status=400)
    if bp_sys is not None and bp_dia >= bp_sys:
        return JsonResponse({"error": "'bp_dia' must be lower than 'bp_sys'."}, status=400)

    # Upsert for same local day; the latest record is the one the health views show
    local_day = _local_day(dt)
    day_start, day_end = local_day_bounds(local_day, local_day)

    rec = PatientVitals.objects(patientId=patient, date__gte=day_start, date__lte=day_end).order_by("-date").first()

    if not rec:
        rec = PatientVitals(user=patient.userId, patientId=patient, date=dt)

    # Save into actual fields
    if weight_kg is not None:
        rec.weight_kg = weight_kg

    if bp_sys is not None:
        rec.bp_sys = bp_sys

    if bp_dia is not None:
        rec.bp_dia = bp_dia

    rec.save()

    try:
        fields = []
        if weight_kg is not None:
            fields.append(f"weight_kg={weight_kg}")
        if bp_sys is not None:
            fields.append(f"bp_sys={bp_sys}")
        if bp_dia is not None:
            fields.append(f"bp_dia={bp_dia}")
        Logs.objects.create(
            userId=patient.userId,
            action="VITALS_SUBMIT",
            actor_role="Patient",
            user_agent=(request.headers.get("User-Agent", "") or "")[:300],
            patient=patient,
            details=", ".join(fields),
        )
    except Exception:
        pass

    return JsonResponse({"ok": True, "id": str(rec.id), "date": dt.isoformat()}, status=200)


# Must match VITAL_RANGES in frontend/src/utils/validation.ts (used by the manual entry sheets).
_VITAL_RANGES = {"weight_kg": (25, 400), "bp_sys": (60, 250), "bp_dia": (40, 150)}


def _parse_vital(body: dict, field: str) -> float | int | None:
    """body[field] within _VITAL_RANGES, BP rounded to int; None if absent, ValueError if invalid."""
    value = body.get(field)
    if value is None:
        return None
    try:
        # bool is an int subclass, so true would otherwise pass as 1.0
        number = math.nan if isinstance(value, bool) else float(value)
    except (TypeError, ValueError, OverflowError):
        number = math.nan
    low, high = _VITAL_RANGES[field]
    if not low <= number <= high:
        raise ValueError(f"{field} out of range")
    return number if field == "weight_kg" else round(number)


def _resolve_patient(patient_id: str):
    """Try Patient.pk first; then Patient.userId."""
    try:
        return Patient.objects.get(pk=patient_id)
    except Exception:
        try:
            return Patient.objects.get(userId=ObjectId(patient_id))
        except Exception:
            return None


_MAX_VIEW_SECONDS = 24 * 60 * 60


def _plan_has_session_on(patient, intervention, day) -> bool:
    """Whether the patient's plan holds a session of this intervention (any language variant) on this local day."""
    plan = RehabilitationPlan.objects(patientId=patient).no_dereference().first()
    if plan is None:
        return False
    variants = set(_variant_ids_by_intervention([intervention])[intervention.pk])
    return any(
        _local_day(d) == day
        for a in plan.interventions or []
        if getattr(a.interventionId, "id", a.interventionId) in variants
        for d in a.dates or []
    )


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def log_intervention_view(request, patient_id: str):
    """
    POST /api/patients/vitals/intervention-view/<patient_id>/
    Records a patient opening an intervention detail page, then how long they stayed.
    Body to create: { intervention_id, date } -> { ok, id }. The row's seconds stay empty until:
    Body to set the time on that row on leaving: { log_id, seconds_viewed }
    App versions from before this flow post once on leaving, with seconds_viewed on the create; it's kept.
    """

    try:
        body = json.loads(request.body or "{}")
    except Exception:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    log_id = str(body.get("log_id") or "").strip()
    intervention_id = str(body.get("intervention_id") or "").strip()
    date = str(body.get("date") or "").strip()
    try:
        # Capped at a day so one bogus value can't skew the telemetry.
        seconds_viewed = max(min(int(body.get("seconds_viewed") or 0), _MAX_VIEW_SECONDS), 0)
    except (TypeError, ValueError, OverflowError):  # OverflowError: JSON's 1e400 parses to infinity
        if log_id:
            return JsonResponse({"ok": False}, status=400)
        seconds_viewed = 0  # an open is still worth recording without it

    if log_id and seconds_viewed < 1:
        return JsonResponse({"ok": False}, status=400)
    # Every link to the detail page carries the intervention's id, never its external_id.
    if not log_id and not ObjectId.is_valid(intervention_id):
        return JsonResponse({"ok": False}, status=400)
    if date:
        try:
            date = datetime.date.fromisoformat(date).isoformat()
        except ValueError:
            return JsonResponse({"ok": False}, status=400)

    patient = _resolve_patient(patient_id)
    if not patient:
        return JsonResponse({"error": "Patient not found"}, status=404)

    # Only the patient: a therapist's or admin's call would mark the session as opened by the patient.
    try:
        owner_id = patient.userId.id
    except DoesNotExist:  # the patient's user record is gone; nobody can be them
        return _forbidden_patient()
    if not is_self(request, owner_id):
        return _forbidden_patient()

    if log_id:
        # Queried with a parsed ObjectId, never the raw request string.
        log = (
            Logs.objects(id=ObjectId(log_id), action="INTERVENTION_VIEW", patient=patient).first()
            if ObjectId.is_valid(log_id)
            else None
        )
        if log is None:
            return JsonResponse({"error": "View log not found"}, status=404)
        # Set once, atomically: only while the stored details still end without a duration, so neither a
        # replayed nor a concurrent second request can overwrite a recorded one.
        if (log.details or "").endswith(" seconds="):
            Logs.objects(id=log.id, details=log.details).update_one(set__details=log.details + str(seconds_viewed))
        return JsonResponse({"ok": True, "id": str(log.id)}, status=200)

    # Only a real intervention: unknown ids never reach viewed_interventions.
    intervention = Intervention.objects(id=ObjectId(intervention_id)).only("id", "external_id").first()
    if intervention is None:
        return JsonResponse({"error": "Intervention not found"}, status=404)
    # Checked here, not by the page: a stale link, an old app or a plan still loading on the page can't mark
    # a session that doesn't exist. Without one, it's an open like from the library.
    if date and not _plan_has_session_on(patient, intervention, datetime.date.fromisoformat(date)):
        date = ""

    try:
        log = Logs.objects.create(
            userId=patient.userId,
            action="INTERVENTION_VIEW",
            actor_role="Patient",
            user_agent=(request.headers.get("User-Agent", "") or "")[:300],
            patient=patient,
            details=f"intervention_id={intervention.id} external_id={intervention.external_id} date={date} seconds={seconds_viewed or ''}",
        )
    except Exception:
        logger.exception("[log_intervention_view] Failed to write view log")
        return JsonResponse({"ok": False}, status=500)

    return JsonResponse({"ok": True, "id": str(log.id)}, status=200)


def _intervention_refs(ids) -> dict:
    """{str(id): external_id, or the raw id when it has none} for these Intervention ids."""
    ids = [i for i in ids if i is not None]
    found = {str(iv.id): iv.external_id for iv in Intervention.objects(id__in=ids).only("external_id")}
    return {str(i): found.get(str(i)) or str(i) for i in ids}


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_library_status(request, patient_id: str):
    """
    GET /api/patients/library-status/<patient_id>/
    What the patient has done with library interventions, keyed by external_id (raw id when it has none):
      completed:              ever completed, from the library or the plan
      viewed:                 opened from anywhere, never completed
      last_completed:         {ref: 'YYYY-MM-DD'} of the latest completion, from the library or the plan
      last_library_completed: {ref: 'YYYY-MM-DD'} of the latest library completion
    """
    patient = _resolve_patient(patient_id)
    if not patient:
        return JsonResponse({"error": "Patient not found"}, status=404)
    if not can_access_patient(request, patient, allow_self=True):
        return _forbidden_patient()

    def _latest(logs, refs) -> dict:
        out: dict = {}
        for lg in logs:
            if not isinstance(lg.date, datetime.datetime):
                continue
            ref = refs[str(lg.interventionId.id)]
            day = lg.date.date().isoformat()  # naive local, as stored
            if day > out.get(ref, ""):
                out[ref] = day
        return out

    try:
        plan_logs = list(
            PatientInterventionLogs.objects(userId=patient, status="completed")
            .only("interventionId", "date")
            .no_dereference()
        )
        library_logs = list(
            LibraryInterventionLogs.objects(userId=patient, status="completed")
            .only("interventionId", "date")
            .no_dereference()
        )
        refs = _intervention_refs({lg.interventionId.id for lg in plan_logs + library_logs})

        completed = set(refs.values())
        viewed = [r for r in _viewed_intervention_refs(_accessed_logs(patient)) if r not in completed]
        return JsonResponse(
            {
                "completed": sorted(completed),
                "viewed": viewed,
                "last_completed": _latest(plan_logs + library_logs, refs),
                "last_library_completed": _latest(library_logs, refs),
            },
            status=200,
        )
    except Exception:
        logger.exception("[get_library_status] Unexpected error")
        return JsonResponse({"error": "Internal server error."}, status=500)

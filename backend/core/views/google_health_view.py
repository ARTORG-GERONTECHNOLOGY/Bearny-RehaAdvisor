# core/views/google_health_view.py
import json
import logging
import secrets
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from urllib.parse import urlparse

import redis
import requests
from bson import ObjectId
from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from mongoengine.queryset.visitor import Q
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated

from core.models import (
    FitbitData,
    GoogleHealthData,
    GoogleHealthUserToken,
    Patient,
    PatientInterventionLogs,
    PatientVitals,
    User,
)
from core.permissions import can_access_patient, can_access_user, is_self
from core.views.wearable_utils import (
    _default_thresholds,
    _merge_thresholds,
    _resolve_patient,
    _resolve_user_for_fitbit_status,
    avg_excluding_zero,
    local_day_bounds,
    local_day_key,
)


def _parse_sleep_end(sleep_end_raw, day_start_dt):
    """Convert sleep_end string to tz-aware datetime and minutes-since-midnight."""
    if not sleep_end_raw:
        return None, 0
    if isinstance(sleep_end_raw, str):
        try:
            sleep_end_dt = datetime.fromisoformat(sleep_end_raw.replace("Z", "+00:00"))
        except Exception:
            return None, 0
    else:
        sleep_end_dt = sleep_end_raw
    if timezone.is_naive(sleep_end_dt):
        sleep_end_dt = timezone.make_aware(sleep_end_dt, timezone.get_current_timezone())
    if timezone.is_naive(day_start_dt):
        day_start_dt = timezone.make_aware(day_start_dt, timezone.get_current_timezone())
    wake_minute = int((sleep_end_dt - day_start_dt).total_seconds() // 60)
    return sleep_end_dt, max(0, min(1440, wake_minute))


from core.views.google_health_sync import (
    _BASE,
    SYNC_ERROR_NOT_LINKED,
    GoogleHealthAccountNotLinked,
    _civil_date,
    get_valid_google_access_token,
    is_not_linked_response,
    mark_account_not_linked,
    queue_google_health_today_sync,
)

logger = logging.getLogger(__name__)

_OAUTH_NONCE_TTL = 1800  # long enough for a slow sign-in in the clinic
_NO_DATA_GRACE = timedelta(hours=24)
_DEVICE_STALE_DAYS = 4


def _get_redis_client():
    """Return a Redis client built from the Celery broker URL."""
    url = getattr(settings, "CELERY_BROKER_URL", "redis://redis:6379/0")
    parsed = urlparse(url)
    use_ssl = parsed.scheme == "rediss"
    ssl_ca_certs = getattr(settings, "BROKER_USE_SSL", {})
    if isinstance(ssl_ca_certs, dict):
        ssl_ca_certs = ssl_ca_certs.get("ssl_ca_certs")
    return redis.Redis(
        host=parsed.hostname,
        port=parsed.port or 6379,
        db=int((parsed.path or "/0").lstrip("/") or 0),
        password=parsed.password,
        ssl=use_ssl,
        ssl_ca_certs=ssl_ca_certs if use_ssl else None,
        socket_connect_timeout=3,
    )


_GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
_GOOGLE_SCOPES = " ".join(
    [
        "https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly",
        "https://www.googleapis.com/auth/googlehealth.sleep.readonly",
        "https://www.googleapis.com/auth/googlehealth.health_metrics_and_measurements.readonly",
    ]
)


def _sleep_minutes(entry: GoogleHealthData) -> int:
    """Return sleep in minutes, matching what Google Health displays.

    Prefers minutes_asleep (actual sleep, wake phases excluded) over
    sleep_duration (raw time-in-bed).  Legacy records without minutes_asleep
    fall back to sleep_duration / 60 000.
    """
    try:
        if not entry.sleep:
            return 0
        if entry.sleep.minutes_asleep is not None:
            return max(0, int(entry.sleep.minutes_asleep))
        dur_ms = entry.sleep.sleep_duration or 0
        return int(round(dur_ms / 60000))
    except Exception:
        return 0


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def google_health_auth_init(request):
    """Generate a one-time nonce for the OAuth CSRF state parameter.

    The frontend calls this before redirecting to Google, stores the returned
    nonce as ``state=<nonce>:<patientId>`` in the auth URL, and the callback
    validates the nonce against Redis before accepting the authorization code.
    """
    patient_id = request.GET.get("patientId", "")
    if not patient_id:
        return JsonResponse({"error": "patientId required"}, status=400)
    # The callback links the OAuth account to this user, so it must be the caller.
    if not is_self(request, patient_id):
        return JsonResponse({"error": "You are not authorised to access this patient's data."}, status=403)

    nonce = secrets.token_urlsafe(32)
    try:
        rc = _get_redis_client()
        rc.set(f"oauth_nonce:{nonce}", patient_id, ex=_OAUTH_NONCE_TTL)
    except Exception:
        logger.exception("[google_health_auth_init] Redis unavailable; falling back to no-nonce")
        # If Redis is down, log and continue — a missing nonce is validated
        # in the callback, which will still reject unknown state values.
        pass

    return JsonResponse({"nonce": nonce})


@csrf_exempt
def google_health_callback(request):
    code = request.GET.get("code")
    state = request.GET.get("state", "")  # format: "<nonce>:<patientId>"

    if not code:
        return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=missing_code")

    if not state:
        return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=unauthorized")

    # Validate the CSRF nonce stored in Redis.
    # State format: "<nonce>:<patientId>" (patientId may contain colons if a
    # legacy plain ObjectId was passed — we split on the first colon only).
    if ":" in state:
        nonce, patient_id_from_state = state.split(":", 1)
        try:
            rc = _get_redis_client()
            stored = rc.get(f"oauth_nonce:{nonce}")
            if stored is None:
                # A reloaded callback URL reuses the nonce of a sign-in that already succeeded.
                done = rc.get(f"oauth_nonce_done:{nonce}")
                if done is not None and done.decode() == patient_id_from_state:
                    logger.info(
                        "[google_health_callback] repeated callback for completed nonce %s, user %s",
                        nonce,
                        patient_id_from_state,
                    )
                    return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=connected")
                logger.warning("[google_health_callback] nonce not found or expired: %s", nonce)
                return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=unauthorized")
            if stored.decode() != patient_id_from_state:
                logger.warning("[google_health_callback] nonce/patientId mismatch")
                return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=unauthorized")
            rc.delete(f"oauth_nonce:{nonce}")  # one-time use
            user_id_str = patient_id_from_state
        except Exception:
            logger.exception("[google_health_callback] Redis error during nonce validation")
            return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=error")
    else:
        # Legacy path: state is a plain patientId (no nonce) — reject for security.
        logger.warning("[google_health_callback] state missing nonce component, rejecting")
        return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=unauthorized")

    try:
        user_id = ObjectId(user_id_str)
        user = User.objects.get(id=user_id)
    except Exception as e:
        logger.exception("[google_health_callback] invalid user: %s", e)
        return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=invalid_user")

    data = {
        "client_id": settings.GOOGLE_HEALTH_CLIENT_ID,
        "client_secret": settings.GOOGLE_HEALTH_CLIENT_SECRET,
        "redirect_uri": settings.GOOGLE_HEALTH_REDIRECT_URI,
        "grant_type": "authorization_code",
        "code": code,
    }

    try:
        resp = requests.post(_GOOGLE_TOKEN_URL, data=data, timeout=15)
        if resp.status_code != 200:
            logger.error("[google_health_callback] token exchange failed: %s %s", resp.status_code, resp.text)
            return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=error")

        td = resp.json()
        GoogleHealthUserToken.objects(user=user).update_one(
            set__access_token=td["access_token"],
            set__refresh_token=td["refresh_token"],
            set__expires_at=timezone.now() + timedelta(seconds=td["expires_in"]),
            set__google_user_id=td.get("sub", ""),
            set__connected_at=timezone.now(),
            set__is_revoked=False,
            set__revoked_at=None,
            set__sync_error=None,
            upsert=True,
        )
        logger.info("[google_health_callback] token saved for user %s", user.id)
        try:
            rc.set(f"oauth_nonce_done:{nonce}", user_id_str, ex=_OAUTH_NONCE_TTL)
        except Exception:
            logger.warning("[google_health_callback] could not record completed nonce", exc_info=True)

        # Switch the patient's active data source to Google Health.
        try:
            patient = Patient.objects.get(userId=user)
            if getattr(patient, "wearable_device", None) != "google_health":
                patient.wearable_device = "google_health"
                patient.save()
                logger.info("[google_health_callback] wearable_device set to google_health for user %s", user.id)
        except Exception:
            logger.warning("[google_health_callback] could not update wearable_device for user %s", user.id)

        # Sync today immediately, then backfill up to 365 days in the background
        # to cover the full monitoring period from the start of usage.
        from core.tasks import backfill_google_health_on_connect

        queue_google_health_today_sync(user, bypass_cooldown=True)
        backfill_google_health_on_connect.delay(str(user.id))

        return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=connected")

    except Exception as e:
        logger.exception("[google_health_callback] exception: %s", e)
        return redirect(f"{settings.FRONTEND_URL}/patient?google_health_status=error")


def _probe_result(resp, scope: str) -> bool | None:
    if resp.status_code == 200:
        return True
    if resp.status_code in (401, 403):
        return False
    if is_not_linked_response(resp):
        raise GoogleHealthAccountNotLinked()
    logger.warning(
        "[gh_probe] unexpected status %s probing %s scope: %s",
        resp.status_code,
        scope,
        " ".join(resp.text.split())[:200],
    )
    return None


def _probe_hr_scope(access_token: str) -> bool | None:
    """
    Probe the health_metrics_and_measurements scope with a live dailyRollUp call.

    Returns True (200 — scope present), False (403/401 — scope missing),
    or None (network/unexpected error — caller should not update banner state).
    Raises GoogleHealthAccountNotLinked when the account isn't linked to Google Health.
    """
    import datetime as _dt

    today = _dt.date.today()
    yesterday = today - _dt.timedelta(days=1)
    url = f"{_BASE}/dataTypes/time-in-heart-rate-zone/dataPoints:dailyRollUp"
    try:
        resp = requests.post(
            url,
            json={"range": {"start": _civil_date(yesterday), "end": _civil_date(today)}, "windowSizeDays": 1},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
    except Exception:
        logger.warning("[gh_probe] network error probing hr scope", exc_info=True)
        return None
    return _probe_result(resp, "hr")


def _probe_sleep_scope(access_token: str) -> bool | None:
    """
    Probe the sleep.readonly scope with a minimal dataPoints:list request.

    Returns True (200 — scope present), False (403/401 — scope missing),
    or None (network/unexpected error — caller should not update banner state).
    Raises GoogleHealthAccountNotLinked when the account isn't linked to Google Health.
    """
    url = f"{_BASE}/dataTypes/sleep/dataPoints"
    try:
        resp = requests.get(
            url,
            params={"pageSize": 1},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
    except Exception:
        logger.warning("[gh_probe] network error probing sleep scope", exc_info=True)
        return None
    return _probe_result(resp, "sleep")


def _first_data_date(user) -> str | None:
    """Return the earliest date (YYYY-MM-DD) across both FitbitData and GoogleHealthData."""
    gh = GoogleHealthData.objects(user=user).order_by("date").first()
    fb = FitbitData.objects(user=user).order_by("date").first()
    dates = [r.date.date() if hasattr(r.date, "date") else r.date for r in [gh, fb] if r]
    return str(min(dates)) if dates else None


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def google_health_status(request, patient_id):
    user = _resolve_user_for_fitbit_status(patient_id)
    # Unknown and inaccessible ids get the same answer, so existence can't be probed.
    if not user or not can_access_user(request, user):
        return JsonResponse({"error": "You are not authorised to access this patient's data."}, status=403)

    token = GoogleHealthUserToken.objects(user=user).first()
    connected = bool(token) and not getattr(token, "is_revoked", False)
    latest = GoogleHealthData.objects(user=user).order_by("-date").first()

    # Production tokens do not expire after 7 days; reconnect is never required.
    needs_reconnect = False
    days_until_expiry = None

    patient = None
    try:
        from core.models import Patient as _Patient

        patient = _Patient.objects(userId=user).first()
    except Exception:
        pass

    # Detect missing OAuth scopes by combining stored-data heuristics with live API probes.
    #
    # Stored data alone cannot distinguish "scope missing" from "scope present but data
    # not yet synced" (e.g. token just reconnected, Celery hasn't run yet). When stored
    # data says a scope looks absent, we make one lightweight live probe to clarify:
    #   HTTP 200 → scope granted (banner should clear immediately after reconnect)
    #   HTTP 403 → scope truly missing (banner stays, reconnect needed)
    #   Network error → leave field as None (no banner change)
    hr_scope_ok = None
    hr_data_missing = None
    sleep_scope_ok = None
    connected_at = getattr(token, "connected_at", None) if token else None
    if connected_at and timezone.is_naive(connected_at):
        connected_at = timezone.make_aware(connected_at, dt_timezone.utc)
    # Grace period lets the on-connect backfill run before we blame the device.
    past_grace = connected_at is None or timezone.now() - connected_at >= _NO_DATA_GRACE
    no_data_ever = False
    days_since_device_data = None
    device_stale = False
    account_not_linked = connected and token.sync_error == SYNC_ERROR_NOT_LINKED
    on_google_health = getattr(patient, "wearable_device", None) == "google_health"

    if connected:
        today = timezone.localdate()
        # Manual steps can be entered for future dates; those mustn't count as device data.
        up_to_today = Q(date__lt=datetime.combine(today + timedelta(days=1), datetime.min.time()))
        active_days = list(
            GoogleHealthData.objects(user=user, steps__gt=0).filter(up_to_today).order_by("-date").limit(7)
        )
        # Any device signal counts (so patients who don't walk aren't flagged); calories-only rows don't.
        device_rows = GoogleHealthData.objects(user=user).filter(
            Q(steps__gt=0)
            | Q(wear_time_minutes__gt=0)
            | Q(sleep__ne=None)
            | Q(resting_heart_rate__gt=0)
            | Q(distance__gt=0)
            | Q(active_minutes__gt=0)
            | Q(lightly_active_minutes__gt=0)
        )
        last_device_row = device_rows.filter(up_to_today).order_by("-date").only("date").first()
        no_data_ever = past_grace and not last_device_row
        last_fetched = getattr(token, "last_fetched_at", None)
        if last_fetched and timezone.is_naive(last_fetched):
            last_fetched = timezone.make_aware(last_fetched, dt_timezone.utc)
        # Without a recent sync run, a gap could be our outage rather than the watch.
        synced_recently = last_fetched is not None and timezone.now() - last_fetched < timedelta(days=1)
        if last_device_row:
            days_since_device_data = (today - last_device_row.date.date()).days
            device_stale = past_grace and synced_recently and days_since_device_data >= _DEVICE_STALE_DAYS

        # Gather which probes are needed, then run them once with a single token fetch.
        should_probe_hr = False
        should_probe_sleep = False

        if active_days:
            stored_hr_ok = any((d.wear_time_minutes or 0) > 0 for d in active_days)
            if stored_hr_ok:
                hr_scope_ok = True
            else:
                should_probe_hr = True

            stored_sleep_ok = any(d.sleep is not None for d in active_days)
            if stored_sleep_ok:
                sleep_scope_ok = True
            else:
                should_probe_sleep = True
        elif no_data_ever:
            # Tells a missing scope (reconnect) apart from a device that never writes data.
            should_probe_hr = True
            should_probe_sleep = True

        # Other devices ignore the results and not-linked accounts fail every probe, so skip the Google calls.
        if not on_google_health or account_not_linked:
            should_probe_hr = should_probe_sleep = False

        if should_probe_hr or should_probe_sleep:
            try:
                token_val = get_valid_google_access_token(user)
                if should_probe_hr:
                    probe = _probe_hr_scope(token_val)
                    if probe is True:
                        hr_scope_ok = True
                        if active_days:
                            # Scope OK but historical HR absent → Fitbit not writing HR zones
                            hr_data_missing = True
                    elif probe is False:
                        hr_scope_ok = False
                if should_probe_sleep:
                    probe = _probe_sleep_scope(token_val)
                    if probe is True:
                        sleep_scope_ok = True
                    elif probe is False:
                        sleep_scope_ok = False
            except GoogleHealthAccountNotLinked:
                mark_account_not_linked(user)
                account_not_linked = True
                hr_scope_ok = sleep_scope_ok = hr_data_missing = None
            except Exception:
                logger.warning("[gh_status] could not probe scopes for user %s", user.id)

    # After the probes, which can still discover a not-linked account.
    device_stopped_syncing = device_stale and on_google_health and not account_not_linked

    return JsonResponse(
        {
            "connected": connected,
            "has_data": latest is not None,
            "last_data": latest.date.isoformat() if latest else None,
            "needs_reconnect": needs_reconnect,
            "days_until_expiry": days_until_expiry,
            "wearable_device": getattr(patient, "wearable_device", "fitbit") or "fitbit",
            "hr_scope_ok": hr_scope_ok,
            "hr_data_missing": hr_data_missing,
            "sleep_scope_ok": sleep_scope_ok,
            "no_data_ever": no_data_ever,
            "days_since_device_data": days_since_device_data,
            "device_stopped_syncing": device_stopped_syncing,
            "account_not_linked": account_not_linked,
            "first_data_date": _first_data_date(user),
        }
    )


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def google_health_summary(request, patient_id=None):
    try:
        patient = _resolve_patient(request, patient_id)
        if not patient:
            return JsonResponse({"error": "Cannot resolve patient"}, status=400)
        if not can_access_patient(request, patient, allow_self=True):
            return JsonResponse({"error": "You are not authorised to access this patient's data."}, status=403)

        user = User.objects(id=patient.userId.id).first()
        if not user:
            return JsonResponse({"error": "User not found"}, status=404)

        thresholds = _merge_thresholds(patient)
        queue_google_health_today_sync(user)

        token = GoogleHealthUserToken.objects(user=patient.userId).first()
        connected = bool(token)

        days = max(1, min(int(request.GET.get("days", 7)), 31))
        end = timezone.now()
        today_local = timezone.localtime(end).date()
        # Up to the end of today: today's rows are stored at 00:00 UTC, which is still ahead just after local midnight.
        start, range_end = local_day_bounds(today_local - timedelta(days=days - 1), today_local)

        qs = GoogleHealthData.objects(user=patient.userId, date__gte=start, date__lte=range_end).order_by("date")

        vitals_qs = PatientVitals.objects(patientId=patient, date__gte=start, date__lte=range_end).order_by("-date")
        vitals_by_day = {}
        for v in vitals_qs:
            day_key = local_day_key(v.date)
            if day_key not in vitals_by_day:
                vitals_by_day[day_key] = {"bp_sys": v.bp_sys, "bp_dia": v.bp_dia, "weight_kg": v.weight_kg}

        daily = []
        steps_tot, act_tot, sleep_tot = [], [], []
        bp_sys_vals, bp_dia_vals, weight_vals = [], [], []
        valid_days = 0
        last_sync = None

        # Local midnight — must match vday_today's local-day key below.
        today_start = timezone.localtime(end).replace(hour=0, minute=0, second=0, microsecond=0)
        minutes_since_midnight = int((end - today_start).total_seconds() // 60)

        covered_days = set()
        for d in qs:
            sm = _sleep_minutes(d)
            am = int(d.active_minutes or 0)
            st = int(d.steps or 0)

            sleep_end_raw = getattr(d.sleep, "sleep_end", None) if d.sleep else None
            day_start = d.date.replace(hour=0, minute=0, second=0, microsecond=0)
            if timezone.is_naive(day_start):
                day_start = timezone.make_aware(day_start, timezone.get_current_timezone())
            _, wake_minute = _parse_sleep_end(sleep_end_raw, day_start)

            day_key = local_day_key(d.date)
            covered_days.add(day_key)
            vday = vitals_by_day.get(day_key) or {}

            bp_sys = getattr(d, "bp_sys", None) or vday.get("bp_sys")
            bp_dia = getattr(d, "bp_dia", None) or vday.get("bp_dia")
            weight_kg = getattr(d, "weight_kg", None) or vday.get("weight_kg")

            daily.append(
                {
                    "date": d.date.isoformat(),
                    "steps": st,
                    "active_minutes": am,
                    "sleep_minutes": sm,
                    "bp_sys": bp_sys,
                    "bp_dia": bp_dia,
                    "weight_kg": weight_kg,
                }
            )

            has_real = (
                (st not in (None, 0)) or (am not in (None, 0)) or (sm not in (None, 0)) or bp_sys or bp_dia or weight_kg
            )
            if has_real:
                valid_days += 1
                steps_tot.append(st)
                act_tot.append(am)
                sleep_tot.append(sm)
                if bp_sys is not None:
                    bp_sys_vals.append(int(bp_sys))
                if bp_dia is not None:
                    bp_dia_vals.append(int(bp_dia))
                if weight_kg is not None:
                    weight_vals.append(float(weight_kg))

            last_sync = d.date

        # Merge in vitals-only days (no GoogleHealthData row) so they aren't invisible to period.daily/averages.
        for day_key, vday in vitals_by_day.items():
            if day_key in covered_days:
                continue
            bp_sys = vday.get("bp_sys")
            bp_dia = vday.get("bp_dia")
            weight_kg = vday.get("weight_kg")
            if bp_sys is None and bp_dia is None and weight_kg is None:
                continue

            daily.append(
                {
                    "date": f"{day_key}T00:00:00",
                    "steps": 0,
                    "active_minutes": 0,
                    "sleep_minutes": 0,
                    "bp_sys": bp_sys,
                    "bp_dia": bp_dia,
                    "weight_kg": weight_kg,
                }
            )

            valid_days += 1
            steps_tot.append(0)
            act_tot.append(0)
            sleep_tot.append(0)
            if bp_sys is not None:
                bp_sys_vals.append(int(bp_sys))
            if bp_dia is not None:
                bp_dia_vals.append(int(bp_dia))
            if weight_kg is not None:
                weight_vals.append(float(weight_kg))

            # Naive datetime to match last_sync (mongoengine-stored, naive).
            day_dt = datetime.fromisoformat(day_key)
            if last_sync is None or day_dt > last_sync:
                last_sync = day_dt

        daily.sort(key=lambda row: row["date"])

        valid_days = max(1, valid_days)

        today_end = today_start + timedelta(days=1)
        today_qs = GoogleHealthData.objects(user=patient.userId, date__gte=today_start, date__lt=today_end).order_by(
            "-date"
        )
        today_row = today_qs.first()

        # Keyed by the real current day (not today's record) so manual vitals surface even without a device sync.
        vday_today = vitals_by_day.get(today_local.isoformat()) or {}

        today_payload = None
        if today_row or vday_today:
            steps_today = int(today_row.steps or 0) if today_row else 0
            active_minutes_today = int(today_row.active_minutes or 0) if today_row else 0
            sleep_minutes_today = _sleep_minutes(today_row) if today_row else 0
            rhr_today = int(today_row.resting_heart_rate) if today_row and today_row.resting_heart_rate else None
            bp_sys_today = (getattr(today_row, "bp_sys", None) if today_row else None) or vday_today.get("bp_sys")
            bp_dia_today = (getattr(today_row, "bp_dia", None) if today_row else None) or vday_today.get("bp_dia")
            weight_today = (getattr(today_row, "weight_kg", None) if today_row else None) or vday_today.get("weight_kg")
            today_payload = {
                "steps": steps_today,
                "active_minutes": active_minutes_today,
                "sleep_minutes": sleep_minutes_today,
                "resting_heart_rate": rhr_today,
                "bp_sys": bp_sys_today,
                "bp_dia": bp_dia_today,
                "weight_kg": weight_today,
            }

        def avg_nums(vals):
            nums = [int(x) for x in vals if x is not None]
            return (sum(nums) / len(nums)) if nums else None

        return JsonResponse(
            {
                "connected": connected,
                "thresholds": thresholds,
                "last_sync": last_sync.isoformat() if last_sync else None,
                "today": today_payload,
                "period": {
                    "days": days,
                    "totals": {
                        "steps": sum(steps_tot),
                        "active_minutes": sum(act_tot),
                        "sleep_minutes": sum(sleep_tot),
                        "bp_sys": sum(int(x) for x in bp_sys_vals) if bp_sys_vals else None,
                        "bp_dia": sum(int(x) for x in bp_dia_vals) if bp_dia_vals else None,
                        "weight_kg": sum(weight_vals) if weight_vals else None,
                    },
                    "averages": {
                        "steps": avg_excluding_zero(steps_tot),
                        "active_minutes": avg_excluding_zero(act_tot),
                        "sleep_minutes": avg_excluding_zero(sleep_tot),
                        "bp_sys": avg_nums(bp_sys_vals),
                        "bp_dia": avg_nums(bp_dia_vals),
                        "weight_kg": avg_nums(weight_vals),
                    },
                    "daily": daily,
                },
            },
            status=200,
        )

    except Exception as e:
        logger.error("[google_health_summary] %s", e, exc_info=True)
        return JsonResponse({"error": "Internal Server Error"}, status=500)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def get_google_health_data(request, patient_id):
    try:
        patient = Patient.objects.get(id=ObjectId(patient_id))
        if not can_access_patient(request, patient):
            return JsonResponse({"error": "You are not authorised to access this patient's data."}, status=403)

        def eu_date(d):
            return d.strftime("%d.%m.%Y")

        from_str = request.GET.get("from")
        to_str = request.GET.get("to")
        if from_str and to_str:
            from_date = datetime.strptime(from_str, "%Y-%m-%d").date()
            to_date = datetime.strptime(to_str, "%Y-%m-%d").date()
        else:
            to_date = timezone.now().date()
            from_date = to_date - timedelta(days=30)

        entries = GoogleHealthData.objects(user=patient.userId, date__gte=from_date, date__lte=to_date).order_by("date")
        vitals_qs = PatientVitals.objects(patientId=patient, date__gte=from_date, date__lte=to_date).order_by("date")
        vitals_by_date = {
            eu_date(v.date): {"weight_kg": v.weight_kg, "bp_sys": v.bp_sys, "bp_dia": v.bp_dia} for v in vitals_qs
        }

        out = []
        for entry in entries:
            key = eu_date(entry.date)
            vitals = vitals_by_date.get(key, {})

            ex_raw = entry.exercise or []
            sessions = ex_raw if isinstance(ex_raw, list) else ex_raw.get("sessions", [])
            exercise_out = {
                "sessions": [
                    {
                        "name": s.get("name"),
                        "duration_min": (s.get("duration") or 0) / 60000,
                        "duration_hr": round(((s.get("duration") or 0) / 60000) / 60, 2),
                        "averageHeartRate": s.get("averageHeartRate"),
                        "maxHeartRate": s.get("maxHeartRate"),
                        "calories": s.get("calories"),
                    }
                    for s in sessions
                ]
            }

            sleep = None
            if entry.sleep:
                ma = entry.sleep.minutes_asleep
                dur_min = ma if ma is not None else (entry.sleep.sleep_duration or 0) / 60000
                sleep = {
                    "sleep_minutes": dur_min,
                    "sleep_hours": round(dur_min / 60, 2),
                    "minutes_asleep": entry.sleep.minutes_asleep,
                    "sleep_start": entry.sleep.sleep_start,
                    "sleep_end": entry.sleep.sleep_end,
                    "awakenings": entry.sleep.awakenings,
                }

            zones = [
                {
                    "name": z.name,
                    "minutes": z.minutes,
                    "min": z.min,
                    "max": z.max,
                    "range_str": f"{z.min}-{z.max} bpm" if z.min and z.max else None,
                    "caloriesOut": getattr(z, "caloriesOut", None),
                }
                for z in (entry.heart_rate_zones or [])
            ]

            out.append(
                {
                    "date": key,
                    "steps": entry.steps,
                    "resting_heart_rate": entry.resting_heart_rate,
                    "floors": entry.floors,
                    "distance": entry.distance,
                    "calories": entry.calories,
                    "active_minutes": entry.active_minutes,
                    "breathing_rate": entry.breathing_rate,
                    "hrv": entry.hrv,
                    "sleep": sleep,
                    "heart_rate_zones": zones,
                    "exercise": exercise_out,
                    "weight_kg": vitals.get("weight_kg"),
                    "bp_sys": vitals.get("bp_sys"),
                    "bp_dia": vitals.get("bp_dia"),
                }
            )

        return JsonResponse({"data": out}, status=200)

    except Patient.DoesNotExist:
        return JsonResponse({"error": "Patient not found"}, status=404)
    except Exception:
        logger.exception("[get_google_health_data] error")
        return JsonResponse({"error": "Internal server error"}, status=500)


@api_view(["POST"])
@permission_classes([IsAuthenticated])
def google_manual_steps(request, patient_id):
    """Write steps directly to GoogleHealthData (no API write — Google Fit REST is read-only)."""
    if request.method != "POST":
        return JsonResponse({"error": "Method not allowed"}, status=405)

    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    date = data.get("date")
    steps = data.get("steps")
    if not date or steps is None:
        return JsonResponse({"error": "Missing date or steps"}, status=400)

    try:
        steps = int(steps)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid steps value"}, status=400)

    # Parse into a date object and reconstruct the string — this breaks CodeQL's
    # taint chain from json.loads so the query never receives raw user input.
    try:
        from datetime import date as _date_cls

        safe_date = _date_cls.fromisoformat(str(date)).isoformat()
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid date format"}, status=400)

    patient = _resolve_patient(request, patient_id)
    if not patient:
        return JsonResponse({"error": "Patient not found"}, status=404)
    if not can_access_patient(request, patient, allow_self=True):
        return JsonResponse({"error": "You are not authorised to access this patient's data."}, status=403)

    GoogleHealthData.objects(user=patient.userId, date=safe_date).update_one(set__steps=steps, upsert=True)
    return JsonResponse({"success": True, "steps": steps, "date": safe_date}, status=200)


@api_view(["GET"])
@permission_classes([IsAuthenticated])
def google_health_combined_history(request, patient_id):
    """
    Combined wearables + questionnaire + adherence history.
    Uses GoogleHealthData; response shape is identical to patient_views.get_combined_health_data
    so the frontend requires no changes.
    """
    import datetime as dt_mod

    try:
        try:
            patient = Patient.objects.get(id=ObjectId(patient_id))
        except Patient.DoesNotExist:
            return JsonResponse({"error": "Patient not found"}, status=404)
        if not can_access_patient(request, patient, allow_self=True):
            return JsonResponse({"error": "You are not authorised to access this patient's data."}, status=403)

        from_str = request.GET.get("from")
        to_str = request.GET.get("to")
        if from_str and to_str:
            from_date = dt_mod.datetime.strptime(from_str, "%Y-%m-%d").date()
            to_date = dt_mod.datetime.strptime(to_str, "%Y-%m-%d").date()
        else:
            to_date = timezone.now().date()
            from_date = to_date - timedelta(days=30)

        gh_qs = GoogleHealthData.objects(user=patient.userId, date__gte=from_date, date__lte=to_date).order_by("date")
        wearable_map = {f.date.strftime("%Y-%m-%d"): f for f in gh_qs}

        # Inject PatientVitals into wearable rows (or create minimal rows)
        vitals_qs = PatientVitals.objects(patientId=patient, date__gte=from_date, date__lte=to_date).order_by("date")
        for v in vitals_qs:
            dkey = v.date.strftime("%Y-%m-%d")
            f = wearable_map.get(dkey)
            if f:
                f.weight_kg = v.weight_kg
                f.bp_sys = v.bp_sys
                f.bp_dia = v.bp_dia
                f.save()
            else:
                fd = GoogleHealthData(
                    user=patient.userId,
                    date=dt_mod.datetime.combine(v.date, dt_mod.datetime.min.time()),
                    weight_kg=v.weight_kg,
                    bp_sys=v.bp_sys,
                    bp_dia=v.bp_dia,
                )
                fd.save()
                wearable_map[dkey] = fd

        wearable_list = []
        for key in sorted(wearable_map.keys()):
            f = wearable_map[key]
            wearable_list.append(
                {
                    "date": key,
                    "steps": f.steps,
                    "resting_heart_rate": f.resting_heart_rate,
                    "max_heart_rate": f.max_heart_rate,
                    "floors": f.floors,
                    "distance": f.distance,
                    "calories": f.calories,
                    "active_minutes": f.active_minutes,
                    "sleep": {
                        "sleep_duration": f.sleep.sleep_duration if f.sleep else None,
                        "minutes_asleep": f.sleep.minutes_asleep if f.sleep else None,
                        "sleep_start": f.sleep.sleep_start if f.sleep else None,
                        "sleep_end": f.sleep.sleep_end if f.sleep else None,
                        "awakenings": f.sleep.awakenings if f.sleep else None,
                    },
                    "wear_time_minutes": f.wear_time_minutes,
                    "heart_rate_zones": [
                        {"name": z.name, "min": z.min, "max": z.max, "minutes": z.minutes}
                        for z in (f.heart_rate_zones or [])
                    ],
                    "breathing_rate": f.breathing_rate,
                    "hrv": f.hrv,
                    "exercise": f.exercise or {},
                    "weight_kg": f.weight_kg,
                    "bp_sys": f.bp_sys,
                    "bp_dia": f.bp_dia,
                }
            )

        # Questionnaire history
        from core.models import PatientICFRating

        q_qs = PatientICFRating.objects(patientId=patient, date__gte=from_date, date__lte=to_date).order_by("date")
        questionnaire_list = []
        for q in q_qs:
            entries = list(getattr(q, "feedback_entries", None) or [])
            if not entries:
                questionnaire_list.append(
                    {
                        "date": q.date.date().isoformat(),
                        "questionKey": q.icfCode,
                        "answers": [],
                        "questionTranslations": [],
                        "comment": "",
                        "audio_url": None,
                        "media_urls": [],
                    }
                )
                continue
            for entry in entries:
                parsed_answers = []
                for ans in getattr(entry, "answerKey", None) or []:
                    if hasattr(ans, "key"):
                        parsed_answers.append(
                            {
                                "key": ans.key,
                                "translations": [
                                    {"language": tr.language, "text": tr.text}
                                    for tr in (getattr(ans, "translations", None) or [])
                                ],
                            }
                        )
                    else:
                        parsed_answers.append({"key": str(ans), "translations": [{"language": "en", "text": str(ans)}]})
                question_obj = getattr(entry, "questionId", None)
                question_key = getattr(question_obj, "questionKey", None) or getattr(q, "icfCode", None) or ""
                question_translations = [
                    {"language": tr.language, "text": tr.text}
                    for tr in (getattr(question_obj, "translations", None) or [])
                ]
                audio_url = getattr(entry, "audio_url", None)
                questionnaire_list.append(
                    {
                        "date": q.date.date().isoformat(),
                        "questionKey": question_key,
                        "answers": parsed_answers,
                        "questionTranslations": question_translations,
                        "comment": getattr(entry, "comment", "") or "",
                        "audio_url": audio_url,
                        "media_urls": [audio_url] if audio_url else [],
                    }
                )

        # Adherence
        logs = PatientInterventionLogs.objects(patientId=patient, date__gte=from_date, date__lte=to_date).order_by(
            "date"
        )
        adherence_list = [
            {
                "date": l.date.date().isoformat(),
                "scheduled": l.scheduled_count,
                "completed": l.completed_count,
                "pct": l.adherence_percentage,
            }
            for l in logs
        ]

        return JsonResponse(
            {"fitbit": wearable_list, "questionnaire": questionnaire_list, "adherence": adherence_list}, status=200
        )

    except Exception:
        logger.exception("[google_health_combined_history] error")
        return JsonResponse({"error": "Internal Server Error"}, status=500)


@api_view(["DELETE"])
@permission_classes([IsAuthenticated])
def google_health_disconnect(request):
    try:
        user = User.objects(id=request.user.id).first()
    except Exception:
        user = None
    if not user:
        return JsonResponse({"ok": False, "error": "User not found"}, status=404)

    deleted_tokens = GoogleHealthUserToken.objects(user=user).delete()
    logger.info("[google_health_disconnect] deleted %s token(s) for user %s", deleted_tokens, user.id)

    # Delete all stored health data for this user on disconnect (GDPR / data minimisation).
    # Data is re-fetched from Google Health whenever the user reconnects.
    deleted_data = GoogleHealthData.objects(user=user).delete()
    logger.info("[google_health_disconnect] deleted %s health records for user %s", deleted_data, user.id)

    return JsonResponse({"ok": True})

# core/views/google_health_sync.py
import datetime
import logging
import zoneinfo
from datetime import timedelta

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.timezone import is_naive, make_aware
from mongoengine.queryset.visitor import Q

from core.models import GoogleHealthData, GoogleHealthUserToken, HeartRateZone, SleepData

# Local timezone for civil-date attribution of sleep sessions.
# settings.TIME_ZONE is "Europe/Zurich", so all patients' civil midnight is in that zone.
_SLEEP_TZ = zoneinfo.ZoneInfo(settings.TIME_ZONE)

logger = logging.getLogger(__name__)

_BASE = "https://health.googleapis.com/v4/users/me"
_TOKEN_URL = "https://oauth2.googleapis.com/token"

FETCH_COOLDOWN_MINUTES = 15
SYNC_ERROR_NOT_LINKED = "not_linked"

# Canonical zone names matching the frontend chart (HRZonesStacked.tsx).
# Covers both Fitbit-style names (FAT_BURN etc.) and Google Health v4 names (MODERATE etc.).
# Activity levels to count toward active_minutes — matches Fitbit AZM (fat-burn, cardio, peak).
# LIGHT is excluded because it covers slow walking / household activity and inflates totals to
# 300-500 min/day for ambulatory patients.
_MODERATE_PLUS_LEVELS = frozenset({"MODERATE", "VIGOROUS", "VIGOROUS_PLUS"})

_ZONE_NAME_MAP = {
    # Google Health v4 names
    "LIGHT": "Out of Range",
    "MODERATE": "Fat Burn",
    "VIGOROUS": "Cardio",
    "VIGOROUS_PLUS": "Peak",
    # Fitbit-style names (fallback)
    "OUT_OF_RANGE": "Out of Range",
    "FAT_BURN": "Fat Burn",
    "CARDIO": "Cardio",
    "PEAK": "Peak",
    "out_of_range": "Out of Range",
    "fat_burn": "Fat Burn",
    "cardio": "Cardio",
    "peak": "Peak",
}


class GoogleHealthAccountNotLinked(Exception):
    """The Google account has no Google Health profile, so every data call fails with ACCOUNT_NOT_LINKED."""

    def __init__(self, message="account is not linked to Google Health"):
        super().__init__(message)


def is_not_linked_response(resp) -> bool:
    """True for Google's 400 ACCOUNT_NOT_LINKED answer (https://developers.google.com/health/troubleshooting)."""
    if resp.status_code != 400:
        return False
    try:
        err = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        return False
    if not isinstance(err, dict):
        return False
    details = err.get("details") if isinstance(err.get("details"), list) else []
    if any(isinstance(d, dict) and d.get("reason") == "ACCOUNT_NOT_LINKED" for d in details):
        return True
    # Fallback in case the reason is missing or renamed.
    return err.get("status") == "FAILED_PRECONDITION" and "not linked" in str(err.get("message", "")).lower()


def mark_account_not_linked(user) -> None:
    if GoogleHealthUserToken.objects(user=user, sync_error__ne=SYNC_ERROR_NOT_LINKED).update_one(
        set__sync_error=SYNC_ERROR_NOT_LINKED
    ):
        logger.warning("[google_health] account for user %s is not linked to Google Health", user.id)


def clear_account_not_linked(user, backfill=True) -> bool:
    """Clear the flag and, unless the caller is a backfill itself, fetch the history Google kept meanwhile."""
    if not GoogleHealthUserToken.objects(user=user, sync_error=SYNC_ERROR_NOT_LINKED).update_one(set__sync_error=None):
        return False
    logger.info("[google_health] account for user %s is now linked to Google Health", user.id)
    if backfill:
        from core.tasks import backfill_google_health_on_connect  # lazy: core.tasks imports this module

        try:
            backfill_google_health_on_connect.delay(str(user.id))
        except Exception:
            logger.exception("[google_health] could not queue backfill for user=%s", user.id)
    return True


def get_valid_google_access_token(user) -> str:
    token = GoogleHealthUserToken.objects.get(user=user)

    if token.is_revoked:
        raise Exception(f"Google Health token for user {user.id} is revoked — reconnect required")

    if is_naive(token.expires_at):
        token.expires_at = make_aware(token.expires_at)

    if token.expires_at <= timezone.now():
        data = {
            "client_id": settings.GOOGLE_HEALTH_CLIENT_ID,
            "client_secret": settings.GOOGLE_HEALTH_CLIENT_SECRET,
            "refresh_token": token.refresh_token,
            "grant_type": "refresh_token",
        }
        try:
            resp = requests.post(_TOKEN_URL, data=data, timeout=15)
            if resp.status_code == 200:
                td = resp.json()
                token.access_token = td["access_token"]
                token.expires_at = timezone.now() + timedelta(seconds=td["expires_in"])
                token.save()
                logger.info("[google_health] Token refreshed for user %s", user.id)
            else:
                logger.error(
                    "[google_health] Token refresh failed %s: %s",
                    resp.status_code,
                    resp.text,
                )
                if "invalid_grant" in resp.text:
                    token.is_revoked = True
                    token.revoked_at = timezone.now()
                    token.save()
                    logger.warning("[google_health] Token revoked (invalid_grant) for user %s", user.id)
                raise Exception("Failed to refresh Google access token")
        except Exception:
            logger.exception("[google_health] Exception refreshing token for user %s", user.id)
            raise

    return token.access_token


def _civil_date(d: datetime.date) -> dict:
    """Convert a date to the CivilDateTime format expected by dailyRollUp."""
    return {"date": {"year": d.year, "month": d.month, "day": d.day}}


def _daily_rollup(access_token: str, data_type: str, d: datetime.date) -> dict:
    """
    POST dailyRollUp for one data type and one calendar day.
    Returns the first rollupDataPoint's value dict, or {} on error/no data.

    NOTE: Exact nested field names in `value` depend on the data type and must be
    verified against a live API response during initial testing.
    """
    url = f"{_BASE}/dataTypes/{data_type}/dataPoints:dailyRollUp"
    next_day = d + timedelta(days=1)
    body = {
        "range": {
            "start": _civil_date(d),
            "end": _civil_date(next_day),
        },
        "windowSizeDays": 1,
    }
    try:
        resp = requests.post(
            url,
            json=body,
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=20,
        )
    except requests.RequestException:
        logger.exception("[google_health] Request error for %s on %s", data_type, d)
        return {}

    if is_not_linked_response(resp):
        raise GoogleHealthAccountNotLinked()
    if resp.status_code != 200:
        logger.warning(
            "[google_health] dailyRollUp %s failed %s: %s",
            data_type,
            resp.status_code,
            resp.text[:200],
        )
        return {}

    pts = resp.json().get("rollupDataPoints", [])
    # The rollup data point has no "value" wrapper — the type-specific data is at the
    # top level alongside "civilStartTime"/"civilEndTime". Return the whole dict.
    return pts[0] if pts else {}


def _list_points(access_token: str, data_type: str, filter_expr: str = "") -> list[dict]:
    """
    GET dataPoints for a data type, optionally with an AIP-160 filter expression.
    Handles pagination. Returns list of raw dataPoint dicts.
    Note: not all data types support filter expressions (e.g. sleep, daily-resting-heart-rate).
    """
    url = f"{_BASE}/dataTypes/{data_type}/dataPoints"
    points = []
    page_token = None

    while True:
        params: dict = {"pageSize": 1000}
        if filter_expr:
            params["filter"] = filter_expr
        if page_token:
            params["pageToken"] = page_token
        try:
            resp = requests.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=20,
            )
        except requests.RequestException:
            logger.exception("[google_health] Request error listing %s", data_type)
            break

        if is_not_linked_response(resp):
            raise GoogleHealthAccountNotLinked()
        if resp.status_code != 200:
            logger.warning(
                "[google_health] list %s failed %s: %s",
                data_type,
                resp.status_code,
                resp.text[:200],
            )
            break

        body = resp.json()
        points.extend(body.get("dataPoints", []))
        page_token = body.get("nextPageToken")
        if not page_token:
            break

    return points


def _sleep_civil_date(start_str: str, end_str: str) -> datetime.date | None:
    """
    Return the calendar date a sleep session should be attributed to (local timezone).

    Matches Google Health's own attribution:
    - Session crosses local midnight (overnight sleep) → wakeup date (local end date)
    - Session stays within one local calendar day (nap) → local start date

    This replaces the old UTC-hour >= 18 heuristic that incorrectly pushed evening naps
    (e.g. 22:23 local CEST = 20:23 UTC) to the next calendar day.
    """
    try:
        start_dt = datetime.datetime.fromisoformat(start_str.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    start_local = start_dt.astimezone(_SLEEP_TZ)
    if end_str:
        try:
            end_dt = datetime.datetime.fromisoformat(end_str.replace("Z", "+00:00"))
            end_local = end_dt.astimezone(_SLEEP_TZ)
            if end_local.date() > start_local.date():
                return end_local.date()  # overnight → wakeup date
        except (ValueError, AttributeError):
            pass
    return start_local.date()  # intraday nap or missing end → start date


def _prefetch_unfiltered(access_token: str) -> dict:
    """
    Pre-fetch all data for types that don't support AIP-160 filters
    (sleep, daily-resting-heart-rate, daily-heart-rate-variability,
    daily-respiratory-rate, daily-oxygen-saturation, daily-vo2-max).

    Returns a dict with pre-built lookups:
      {
        "sleep":            {date: [points]},       # keyed by civil date
        "resting_hr":       {date: int},            # keyed by civil date
        "hrv":              {date: dict},           # keyed by civil date
        "breathing_rate":   {date: float},          # keyed by civil date
        "spo2":             {date: float},          # average SpO2 %
        "vo2_max":          {date: float},          # mL/kg/min
      }
    Call once per user before iterating over dates; pass the result to _sync_day()
    as the `prefetch` argument to avoid re-fetching on every day.
    """
    # --- sleep: group by civil date using local timezone ---
    sleep_by_date: dict[datetime.date, list] = {}
    for pt in _list_points(access_token, "sleep"):
        iv = pt.get("sleep", {}).get("interval", {})
        start_str = iv.get("startTime", "")
        end_str = iv.get("endTime", "")
        if not start_str:
            continue
        civil_date = _sleep_civil_date(start_str, end_str)
        if civil_date is None:
            continue
        sleep_by_date.setdefault(civil_date, []).append(pt)

    # --- resting HR: keyed by the date struct ---
    resting_hr_by_date: dict[datetime.date, int] = {}
    for pt in _list_points(access_token, "daily-resting-heart-rate"):
        rhr = pt.get("dailyRestingHeartRate", {})
        pd = rhr.get("date", {})
        try:
            key = datetime.date(pd["year"], pd["month"], pd["day"])
        except (KeyError, ValueError, TypeError):
            continue
        bpm = rhr.get("beatsPerMinute")
        if bpm is not None:
            resting_hr_by_date[key] = int(bpm)

    # --- HRV: keyed by the date struct ---
    hrv_by_date: dict[datetime.date, dict] = {}
    for pt in _list_points(access_token, "daily-heart-rate-variability"):
        hrv_data = pt.get("dailyHeartRateVariability", {})
        pd = hrv_data.get("date", {})
        try:
            key = datetime.date(pd["year"], pd["month"], pd["day"])
        except (KeyError, ValueError, TypeError):
            continue
        rmssd = hrv_data.get("averageHeartRateVariabilityMilliseconds")
        if rmssd is not None:
            hrv_by_date[key] = {"dailyRmssd": rmssd}

    # --- breathing rate: keyed by the date struct ---
    breathing_by_date: dict[datetime.date, float] = {}
    for pt in _list_points(access_token, "daily-respiratory-rate"):
        rr = pt.get("dailyRespiratoryRate", {})
        pd = rr.get("date", {})
        try:
            key = datetime.date(pd["year"], pd["month"], pd["day"])
        except (KeyError, ValueError, TypeError):
            continue
        bpm = rr.get("breathsPerMinute")
        if bpm is not None:
            breathing_by_date[key] = float(bpm)

    # --- SpO2: daily-oxygen-saturation ---
    spo2_by_date: dict[datetime.date, float] = {}
    for pt in _list_points(access_token, "daily-oxygen-saturation"):
        spo2_data = pt.get("dailyOxygenSaturation", {})
        pd = spo2_data.get("date", {})
        try:
            key = datetime.date(pd["year"], pd["month"], pd["day"])
        except (KeyError, ValueError, TypeError):
            continue
        val = spo2_data.get("averageSaturationPercent")
        if val is not None:
            spo2_by_date[key] = float(val)

    # --- VO2 max: daily-vo2-max ---
    vo2_by_date: dict[datetime.date, float] = {}
    for pt in _list_points(access_token, "daily-vo2-max"):
        vo2_data = pt.get("dailyVo2Max", {})
        pd = vo2_data.get("date", {})
        try:
            key = datetime.date(pd["year"], pd["month"], pd["day"])
        except (KeyError, ValueError, TypeError):
            continue
        val = vo2_data.get("vo2MaxMillilitersPerKilogramPerMinute")
        if val is not None:
            vo2_by_date[key] = float(val)

    return {
        "sleep": sleep_by_date,
        "resting_hr": resting_hr_by_date,
        "hrv": hrv_by_date,
        "breathing_rate": breathing_by_date,
        "spo2": spo2_by_date,
        "vo2_max": vo2_by_date,
    }


def _parse_sleep_interval(pt: dict) -> tuple[datetime.datetime, datetime.datetime] | None:
    iv = pt.get("sleep", {}).get("interval", {})
    try:
        start_dt = datetime.datetime.fromisoformat(iv["startTime"].replace("Z", "+00:00"))
        end_dt = datetime.datetime.fromisoformat(iv["endTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return None
    return start_dt, end_dt


def _dedupe_overlapping_sleep(points: list) -> list:
    """Keep one sleep data point per group of points whose intervals overlap.

    Google Health can return the same night from two sources, e.g. the Fitbit watch and a
    copy from Apple Health. Summing both doubles the night. Within a group the watch's own
    point (platform FITBIT) wins, then the longest one. Points that don't overlap, such as
    a nap, are all kept.
    """
    parsed = sorted(
        ((iv, pt) for pt in points if (iv := _parse_sleep_interval(pt)) is not None),
        key=lambda x: x[0][0],
    )
    groups: list[list] = []
    group_end: datetime.datetime | None = None
    for (start_dt, end_dt), pt in parsed:
        if groups and group_end is not None and start_dt < group_end:
            groups[-1].append(((start_dt, end_dt), pt))
            group_end = max(group_end, end_dt)
        else:
            groups.append([((start_dt, end_dt), pt)])
            group_end = end_dt

    def _rank(item) -> tuple:
        (start_dt, end_dt), pt = item
        is_watch = pt.get("dataSource", {}).get("platform") == "FITBIT"
        return (is_watch, end_dt - start_dt)

    kept = [max(g, key=_rank)[1] for g in groups]
    if len(kept) < len(parsed):
        logger.info("_aggregate_sleep: dropped %d overlapping duplicate sleep point(s)", len(parsed) - len(kept))
    return kept


def _aggregate_sleep(points: list) -> dict | None:
    """Aggregate a list of sleep data points for one night into a single sleep record."""
    total_duration_ms = 0
    total_minutes_asleep = 0
    total_awakenings = 0
    earliest_start: datetime.datetime | None = None
    latest_end: datetime.datetime | None = None

    for pt in _dedupe_overlapping_sleep(points):
        s = pt.get("sleep", {})
        iv = s.get("interval", {})
        summary = s.get("summary", {})
        start_dt, end_dt = _parse_sleep_interval(pt)
        dur_ms = int((end_dt - start_dt).total_seconds() * 1000)
        total_duration_ms += dur_ms
        # All numeric fields in the sleep summary are returned as strings by the API.
        ma = summary.get("minutesAsleep")
        if ma is not None:
            total_minutes_asleep += int(ma)
        else:
            # The GH API often omits minutesAsleep and provides stagesSummary instead.
            # Actual sleep = total bed time minus AWAKE-stage minutes.
            stages = summary.get("stagesSummary", [])
            if stages:
                # Live API uses "minutes"; older/mocked responses may use "minutesInStage".
                awake_min = sum(
                    int(sg.get("minutes") or sg.get("minutesInStage") or 0)
                    for sg in stages
                    if sg.get("type") == "AWAKE"
                )
                total_minutes_asleep += max(0, dur_ms // 60000 - awake_min)
            else:
                logger.warning(
                    "_aggregate_sleep: no minutesAsleep or stagesSummary for %s–%s; " "falling back to time-in-bed",
                    iv.get("startTime"),
                    iv.get("endTime"),
                )
                total_minutes_asleep += dur_ms // 60000
        # Awakenings: prefer summary.awakenings (live API simple field), then
        # stagesSummary AWAKE count (some API versions return it there).
        aw_direct = summary.get("awakenings")
        if aw_direct is not None:
            aw = int(aw_direct)
        else:
            aw = next(
                (int(sg.get("count") or 0) for sg in summary.get("stagesSummary", []) if sg.get("type") == "AWAKE"),
                0,
            )
        total_awakenings += aw
        if earliest_start is None or start_dt < earliest_start:
            earliest_start = start_dt
        if latest_end is None or end_dt > latest_end:
            latest_end = end_dt

    if not total_duration_ms or earliest_start is None:
        return None

    return {
        "sleep_duration": total_duration_ms,
        "minutes_asleep": total_minutes_asleep,
        "sleep_start": earliest_start.isoformat(),
        "sleep_end": latest_end.isoformat(),
        "awakenings": total_awakenings,
    }


def _fetch_sleep(access_token: str, d: datetime.date) -> dict | None:
    """
    Fetch and aggregate all sleep data points for date d (single-day use).

    For backfills over multiple days, call _prefetch_unfiltered() once and pass
    the result to _sync_day() — this avoids fetching all sleep data on every iteration.

    The sleep data type does not support AIP-160 filter expressions, so all points
    are fetched and attributed client-side using _sleep_civil_date() (local timezone).
    """
    all_points = _list_points(access_token, "sleep")
    points = []
    for pt in all_points:
        iv = pt.get("sleep", {}).get("interval", {})
        start_str = iv.get("startTime", "")
        end_str = iv.get("endTime", "")
        if not start_str:
            continue
        if _sleep_civil_date(start_str, end_str) == d:
            points.append(pt)

    return _aggregate_sleep(points)


_MAX_EXERCISE_DURATION_MS = 4 * 60 * 60 * 1000  # 4 hours — filters out multi-day background tracking entries


def _fetch_exercise(access_token: str, d: datetime.date) -> list[dict]:
    """Fetch exercise sessions for date d (civil day boundary)."""
    filter_expr = (
        f'exercise.interval.civil_start_time >= "{d.isoformat()}T00:00:00"'
        f' AND exercise.interval.civil_start_time < "{(d + timedelta(days=1)).isoformat()}T00:00:00"'
    )
    points = _list_points(access_token, "exercise", filter_expr)
    sessions = []
    for pt in points:
        ex = pt.get("exercise", {})
        iv = ex.get("interval", {})
        metrics = ex.get("metricsSummary", {})
        try:
            start_dt = datetime.datetime.fromisoformat(iv["startTime"].replace("Z", "+00:00"))
            end_dt = datetime.datetime.fromisoformat(iv["endTime"].replace("Z", "+00:00"))
            duration_ms = int((end_dt - start_dt).total_seconds() * 1000)
        except (KeyError, ValueError):
            continue

        if duration_ms > _MAX_EXERCISE_DURATION_MS:
            logger.debug(
                "[google_health] Skipping exercise session for user on %s: duration %d ms exceeds 4 h limit",
                d,
                duration_ms,
            )
            continue

        sessions.append(
            {
                "logId": None,
                "name": ex.get("name") or ex.get("activityType") or "Exercise",
                "startTime": iv.get("startTime", ""),
                "duration": duration_ms,
                "calories": metrics.get("calories"),
                "averageHeartRate": metrics.get("averageHeartRate"),
                "maxHeartRate": metrics.get("maxHeartRate"),
                "steps": metrics.get("steps"),
                "distance": (
                    round(metrics["distance"]["meters"] / 1000, 3)
                    if metrics.get("distance", {}).get("meters")
                    else None
                ),
                "elevationGain": None,
                "speed": None,
                "activeZoneMinutes": None,
                "heartRateZones": [],
                "activityLevel": None,
            }
        )
    return sessions


def _parse_hr_zones(rollup_pt: dict) -> list[HeartRateZone]:
    """
    Parse a time-in-heart-rate-zone rollup data point into HeartRateZone embedded docs.

    Google Health v4 schema (confirmed from live API):
      rollup_pt["timeInHeartRateZone"]["timeInHeartRateZones"] = [
        {"heartRateZone": "LIGHT", "duration": "81480s"},
        ...
      ]
    Duration is a string like "81480s" (seconds); must be converted to minutes.
    """
    zones_raw = rollup_pt.get("timeInHeartRateZone", {}).get("timeInHeartRateZones", [])
    zones = []
    for z in zones_raw:
        raw_name = z.get("heartRateZone", "")
        name = _ZONE_NAME_MAP.get(raw_name, raw_name)
        dur_str = z.get("duration", "0s")
        try:
            seconds = int(str(dur_str).rstrip("s") or 0)
        except ValueError:
            seconds = 0
        minutes = seconds // 60
        if minutes <= 0:
            continue
        zones.append(
            HeartRateZone(
                name=name,
                minutes=minutes,
                min=None,
                max=None,
                caloriesOut=None,
            )
        )
    return zones


def _sync_day(user, access_token: str, d: datetime.date, prefetch: dict | None = None) -> bool:
    """
    Fetch and upsert one day of Google Health data for *user* using the v4 API.
    Returns True if a row was written, which proves the account is linked; callers then clear the
    not-linked flag. Raises GoogleHealthAccountNotLinked on the first call Google rejects that way.

    For multi-day backfills, pass the result of _prefetch_unfiltered(access_token)
    as `prefetch` so that sleep, resting HR, HRV, SpO2, and VO2 max are not re-fetched
    on every call.
    """

    def rollup(data_type: str) -> dict:
        return _daily_rollup(access_token, data_type, d)

    # Google Health v4 rollup: data is at the top level of the rollup data point,
    # NOT inside a "value" wrapper. Field names also differ from what the initial
    # implementation assumed — all confirmed from live API responses.

    # ---- Steps ----  steps.countSum (string)
    v = rollup("steps")
    steps_raw = v.get("steps", {}).get("countSum")
    steps = int(steps_raw) if steps_raw is not None else None

    # ---- Calories ---- prefer total-calories (BMR + active, equivalent to Fitbit's calories field).
    # Falls back to active-energy-burned (active cals only) when total-calories is unavailable.
    # Field names are best-guesses from API naming conventions; logged at DEBUG when absent.
    v = rollup("total-calories")
    cal_raw = v.get("totalCalories", {}).get("kilocaloriesSum")
    if cal_raw is None:
        v = rollup("active-energy-burned")
        cal_raw = v.get("activeEnergyBurned", {}).get("kilocaloriesSum")
        if cal_raw is None:
            logger.debug("[google_health] no calories data for user %s on %s", user.id, d)
    calories = float(cal_raw) if cal_raw is not None else None

    # ---- Distance (mm → km) ---- distance.millimetersSum (string)
    v = rollup("distance")
    mm_raw = v.get("distance", {}).get("millimetersSum")
    distance = round(int(mm_raw) / 1_000_000, 3) if mm_raw is not None else None

    # ---- Floors ---- floors.countSum (string)
    v = rollup("floors")
    floors_raw = v.get("floors", {}).get("countSum")
    floors = int(floors_raw) if floors_raw is not None else None

    # ---- Active minutes ---- sum of MODERATE+ levels only (matches Fitbit AZM definition)
    v = rollup("active-minutes")
    levels = v.get("activeMinutes", {}).get("activeMinutesRollupByActivityLevel", [])
    moderate_plus = [l for l in levels if l.get("activityLevel") in _MODERATE_PLUS_LEVELS]
    if levels and not moderate_plus:
        # Only fall back when the activityLevel key is genuinely absent from all entries
        # (indicates an API schema change).  If entries exist but all are LIGHT, that is a
        # valid rest/light day — active_minutes should be 0, not a fallback sum.
        has_level_key = any("activityLevel" in l for l in levels)
        if not has_level_key:
            logger.warning(
                "[google_health] activeMinutesRollupByActivityLevel entries have no activityLevel key "
                "for user %s on %s — using all levels. First entry: %s",
                user.id,
                d,
                levels[0],
            )
            moderate_plus = levels
    am_total = sum(int(l.get("activeMinutesSum") or 0) for l in moderate_plus if l.get("activeMinutesSum") is not None)
    active_minutes = am_total if am_total > 0 else None

    # ---- Lightly active minutes ---- LIGHT level from Google Health
    light_levels = [l for l in levels if l.get("activityLevel") == "LIGHT"]
    light_total = sum(
        int(l.get("activeMinutesSum") or 0) for l in light_levels if l.get("activeMinutesSum") is not None
    )
    lightly_active_minutes = light_total if light_total > 0 else None

    # ---- Resting heart rate ----
    # daily-resting-heart-rate does not support dailyRollUp or AIP-160 filters.
    # Use pre-fetched lookup when available; fall back to a full fetch for single-day use.
    if prefetch is not None:
        resting_hr = prefetch["resting_hr"].get(d)
    else:
        resting_hr = None
        for pt in _list_points(access_token, "daily-resting-heart-rate"):
            rhr = pt.get("dailyRestingHeartRate", {})
            pt_date = rhr.get("date", {})
            if pt_date.get("year") == d.year and pt_date.get("month") == d.month and pt_date.get("day") == d.day:
                bpm = rhr.get("beatsPerMinute")
                if bpm is not None:
                    resting_hr = int(bpm)
                break

    # ---- HRV ----
    # daily-heart-rate-variability does not support dailyRollUp or AIP-160 filters.
    # Use pre-fetched lookup when available; fall back to a full fetch for single-day use.
    if prefetch is not None:
        hrv = prefetch["hrv"].get(d)
    else:
        hrv = None
        for pt in _list_points(access_token, "daily-heart-rate-variability"):
            hrv_data = pt.get("dailyHeartRateVariability", {})
            pt_date = hrv_data.get("date", {})
            if pt_date.get("year") == d.year and pt_date.get("month") == d.month and pt_date.get("day") == d.day:
                rmssd = hrv_data.get("averageHeartRateVariabilityMilliseconds")
                if rmssd is not None:
                    hrv = {"dailyRmssd": rmssd}
                break

    # ---- Breathing rate ----
    # daily-respiratory-rate does not support dailyRollUp or AIP-160 filters.
    # Use pre-fetched lookup when available; fall back to a full fetch for single-day use.
    if prefetch is not None:
        breathing_rate = prefetch["breathing_rate"].get(d)
        if breathing_rate is not None:
            breathing_rate = {"breathingRate": breathing_rate}
    else:
        breathing_rate = None
        for pt in _list_points(access_token, "daily-respiratory-rate"):
            rr = pt.get("dailyRespiratoryRate", {})
            pt_date = rr.get("date", {})
            if pt_date.get("year") == d.year and pt_date.get("month") == d.month and pt_date.get("day") == d.day:
                bpm = rr.get("breathsPerMinute")
                if bpm is not None:
                    breathing_rate = {"breathingRate": float(bpm)}
                break

    # ---- SpO2 (blood oxygen saturation) ----
    # daily-oxygen-saturation does not support dailyRollUp or AIP-160 filters.
    if prefetch is not None:
        spo2 = prefetch["spo2"].get(d)
    else:
        spo2 = None
        for pt in _list_points(access_token, "daily-oxygen-saturation"):
            spo2_data = pt.get("dailyOxygenSaturation", {})
            pt_date = spo2_data.get("date", {})
            if pt_date.get("year") == d.year and pt_date.get("month") == d.month and pt_date.get("day") == d.day:
                val = spo2_data.get("averageSaturationPercent")
                if val is not None:
                    spo2 = float(val)
                break

    # ---- VO2 max ----
    # daily-vo2-max does not support dailyRollUp or AIP-160 filters.
    if prefetch is not None:
        vo2_max = prefetch["vo2_max"].get(d)
    else:
        vo2_max = None
        for pt in _list_points(access_token, "daily-vo2-max"):
            vo2_data = pt.get("dailyVo2Max", {})
            pt_date = vo2_data.get("date", {})
            if pt_date.get("year") == d.year and pt_date.get("month") == d.month and pt_date.get("day") == d.day:
                val = vo2_data.get("vo2MaxMillilitersPerKilogramPerMinute")
                if val is not None:
                    vo2_max = float(val)
                break

    # ---- HR zones + wear time + active_zone_minutes ----
    v = rollup("time-in-heart-rate-zone")
    hr_zones = _parse_hr_zones(v)
    # Wear time = total minutes across all zones
    wear_time = sum(z.minutes for z in hr_zones) or None
    # Derive active_zone_minutes breakdown from HR zone names (matches Fitbit AZM schema)
    _AZM_KEY_MAP = {"Fat Burn": "fat_burn", "Cardio": "cardio", "Peak": "peak"}
    azm_zones = {_AZM_KEY_MAP[z.name]: z.minutes for z in hr_zones if z.name in _AZM_KEY_MAP}
    if azm_zones:
        azm_zones["total"] = sum(azm_zones.values())
        active_zone_minutes = azm_zones
    else:
        active_zone_minutes = None
    if not hr_zones and (steps or active_minutes):
        logger.warning(
            "[google_health] time-in-heart-rate-zone returned no data for user %s on %s "
            "(steps=%s, active_minutes=%s) — wear_time_minutes=None",
            user.id,
            d,
            steps,
            active_minutes,
        )

    # ---- Weight ---- weight.weightGramsAvg (int, grams → kg)
    v = rollup("weight")
    weight_grams = v.get("weight", {}).get("weightGramsAvg")
    weight_kg = round(float(weight_grams) / 1000, 2) if weight_grams is not None else None

    # ---- Sleep ----
    if prefetch is not None:
        sleep_raw = _aggregate_sleep(prefetch["sleep"].get(d, []))
    else:
        sleep_raw = _fetch_sleep(access_token, d)
    sleep_obj = SleepData(**sleep_raw) if sleep_raw else None
    ma = sleep_raw.get("minutes_asleep") if sleep_raw else None
    sleep_minutes = (ma if ma is not None else sleep_raw["sleep_duration"] // 60000) if sleep_raw else 0

    # ---- Exercise sessions ----
    exercise_sessions = _fetch_exercise(access_token, d)
    exercise = {"sessions": exercise_sessions} if exercise_sessions else None

    # ---- Max HR ---- best available proxy: peak maxHeartRate across exercise sessions.
    max_hr_vals = [s["maxHeartRate"] for s in exercise_sessions if s.get("maxHeartRate") is not None]
    max_heart_rate = max(max_hr_vals) if max_hr_vals else None

    # ---- Inactivity (sedentary) ----
    inactivity = max(0, 1440 - ((active_minutes or 0) + (lightly_active_minutes or 0) + sleep_minutes))

    # Skip writing if there is no meaningful data for this day
    has_data = any(v is not None for v in [steps, calories, distance, resting_hr, sleep_obj, wear_time, weight_kg])
    if not has_data:
        logger.debug("[google_health] no data for user=%s on %s", user.id, d)
        return False

    GoogleHealthData.objects(user=user, date=d).update_one(
        set__steps=steps,
        set__calories=calories,
        set__distance=distance,
        set__floors=floors,
        set__resting_heart_rate=resting_hr,
        set__max_heart_rate=max_heart_rate,
        set__heart_rate_zones=hr_zones,
        set__active_minutes=active_minutes,
        set__active_zone_minutes=active_zone_minutes,
        set__lightly_active_minutes=lightly_active_minutes,
        set__inactivity_minutes=inactivity,
        set__sleep=sleep_obj,
        set__exercise=exercise,
        set__wear_time_minutes=wear_time,
        set__weight_kg=weight_kg,
        set__bp_sys=None,  # blood pressure not available in confirmed v4 data types
        set__bp_dia=None,
        set__breathing_rate=breathing_rate,
        set__hrv=hrv,
        set__spo2=spo2,
        set__vo2_max=vo2_max,
        upsert=True,
    )
    return True


def _google_answers(access_token: str) -> bool:
    """True when Google answers today's steps rollup with 200, which proves the account is linked."""
    today = datetime.date.today()
    try:
        resp = requests.post(
            f"{_BASE}/dataTypes/steps/dataPoints:dailyRollUp",
            json={
                "range": {"start": _civil_date(today), "end": _civil_date(today + timedelta(days=1))},
                "windowSizeDays": 1,
            },
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
    except requests.RequestException:
        return False
    return resp.status_code == 200


def queue_google_health_today_sync(user, bypass_cooldown: bool = False) -> None:
    """Sync today in Celery so the request answers from the DB instead of waiting ~45 s."""
    from core.tasks import fetch_google_health_data_async  # lazy: core.tasks imports this module

    if not bypass_cooldown:
        # Skip when the task could only skip: no token, revoked, or synced within the cooldown.
        token = GoogleHealthUserToken.objects(user=user).only("is_revoked", "last_fetched_at").first()
        if not token or token.is_revoked:
            return
        last = token.last_fetched_at
        if last and timezone.now() - last.replace(tzinfo=datetime.timezone.utc) < timedelta(
            minutes=FETCH_COOLDOWN_MINUTES
        ):
            return

    try:
        # retry=False: no publish retries if Redis is down (connecting can still take a few seconds).
        fetch_google_health_data_async.apply_async(
            args=(str(user.id),), kwargs={"bypass_cooldown": bypass_cooldown}, retry=False
        )
    except Exception:
        logger.exception("[google_health] could not queue today sync for user=%s", user.id)


def fetch_google_health_today_for_user(user, bypass_cooldown: bool = False) -> int:
    """Fetch today only for a single user. Returns 1 if a row was written, else 0."""
    token = GoogleHealthUserToken.objects(user=user).first()
    if not token:
        logger.info("[google_health] no token for user=%s, skip", user.id)
        return 0

    now = timezone.now()
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)  # Mongo keeps ms; lets the rollback match exactly
    tokens = GoogleHealthUserToken.objects(id=token.id)
    if not bypass_cooldown:
        # Check and stamp in one update so concurrent page loads can't all start a sync.
        cutoff = now - timedelta(minutes=FETCH_COOLDOWN_MINUTES)
        tokens = tokens.filter(Q(last_fetched_at=None) | Q(last_fetched_at__lt=cutoff))
    if not tokens.update_one(set__last_fetched_at=now):
        logger.info(
            "[google_health] skipping fetch for user=%s, synced in the last %d min", user.id, FETCH_COOLDOWN_MINUTES
        )
        return 0

    try:
        access_token = get_valid_google_access_token(user)
    except Exception:
        logger.exception("[google_health] could not get token for user=%s", user.id)
        # Release the claim so the next page load retries.
        GoogleHealthUserToken.objects(id=token.id, last_fetched_at=now).update_one(
            set__last_fetched_at=token.last_fetched_at
        )
        return 0

    today = datetime.date.today()
    try:
        written = _sync_day(user, access_token, today)
    except GoogleHealthAccountNotLinked:
        mark_account_not_linked(user)
        return 0
    # Clearing only touches a flagged token; without data, only a real 200 proves the link (no row can mean a 5xx).
    if written or (token.sync_error == SYNC_ERROR_NOT_LINKED and _google_answers(access_token)):
        clear_account_not_linked(user)
    if written:
        logger.info("[google_health] stored today for user=%s", user.id)
    else:
        logger.info("[google_health] no data returned for user=%s on %s", user.id, today)
    return 1 if written else 0

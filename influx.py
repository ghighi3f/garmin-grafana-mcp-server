"""
InfluxDB connection factory and all query functions.
All InfluxQL / Flux queries live here — never inline in tools.
"""

import os
import re
import logging
import threading
import atexit
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from utils import is_pace_sport, iso_week_label, parse_activity_id, pick, safe_float, safe_int, sport_matches

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Connection singletons (lazy, thread-safe)
# ---------------------------------------------------------------------------
_client_lock = threading.Lock()
_v1_singleton: Any = None
_v2_singleton: Any = None

# ---------------------------------------------------------------------------
# Config (read once from environment)
# ---------------------------------------------------------------------------
INFLUXDB_HOST = os.getenv("INFLUXDB_HOST", "localhost")
INFLUXDB_PORT = int(os.getenv("INFLUXDB_PORT", 8086))
INFLUXDB_DATABASE = os.getenv("INFLUXDB_DATABASE", "GarminStats")
INFLUXDB_USERNAME = os.getenv("INFLUXDB_USERNAME", "admin")
INFLUXDB_PASSWORD = os.getenv("INFLUXDB_PASSWORD", "adminpassword")
INFLUXDB_VERSION = int(os.getenv("INFLUXDB_VERSION", 1))
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG", "")           # v2 only
INFLUXDB_TOKEN = os.getenv("INFLUXDB_TOKEN", "")       # v2 only

# Timezone for daily-aggregate queries.  Must be an IANA identifier
# (e.g. "Europe/Athens", "America/New_York").  Default "UTC" preserves
# existing behaviour.  Set this to match USER_TIMEZONE in garmin-grafana.
_QUERY_TZ_NAME = os.getenv("QUERY_TIMEZONE", "UTC")
try:
    QUERY_TZ = ZoneInfo(_QUERY_TZ_NAME)
except Exception as exc:
    raise ValueError(
        f"QUERY_TIMEZONE={_QUERY_TZ_NAME!r} is not a valid IANA timezone. "
        f"Examples: Europe/Athens, America/New_York, UTC"
    ) from exc

# Measurement names — override if your garmin-grafana schema differs
MEASUREMENT_ACTIVITIES = os.getenv("MEASUREMENT_ACTIVITIES", "ActivitySummary")
MEASUREMENT_RESTING_HR = os.getenv("MEASUREMENT_RESTING_HR", "DailyStats")
MEASUREMENT_HRV = os.getenv("MEASUREMENT_HRV", "HRV_Intraday")

# Measurement names for recovery, detail, fitness, and zone tools
MEASUREMENT_DAILY_STATS = os.getenv("MEASUREMENT_DAILY_STATS", "DailyStats")
MEASUREMENT_SLEEP_SUMMARY = os.getenv("MEASUREMENT_SLEEP_SUMMARY", "SleepSummary")
MEASUREMENT_ACTIVITY_SESSION = os.getenv("MEASUREMENT_ACTIVITY_SESSION", "ActivitySession")
MEASUREMENT_ACTIVITY_LAP = os.getenv("MEASUREMENT_ACTIVITY_LAP", "ActivityLap")
MEASUREMENT_ACTIVITY_GPS = os.getenv("MEASUREMENT_ACTIVITY_GPS", "ActivityGPS")
MEASUREMENT_VO2_MAX = os.getenv("MEASUREMENT_VO2_MAX", "VO2_Max")
MEASUREMENT_RACE_PREDICTIONS = os.getenv("MEASUREMENT_RACE_PREDICTIONS", "RacePredictions")
MEASUREMENT_BODY_COMPOSITION = os.getenv("MEASUREMENT_BODY_COMPOSITION", "BodyComposition")
MEASUREMENT_CYCLING_DYNAMICS = os.getenv("MEASUREMENT_CYCLING_DYNAMICS", "CyclingDynamics")

# Measurements used by the intraday, strength, swim, device and gear tools
MEASUREMENT_HEART_RATE_INTRADAY = os.getenv("MEASUREMENT_HEART_RATE_INTRADAY", "HeartRateIntraday")
MEASUREMENT_STEPS_INTRADAY = os.getenv("MEASUREMENT_STEPS_INTRADAY", "StepsIntraday")
MEASUREMENT_BREATHING_INTRADAY = os.getenv("MEASUREMENT_BREATHING_INTRADAY", "BreathingRateIntraday")
MEASUREMENT_ACTIVITY_LENGTH = os.getenv("MEASUREMENT_ACTIVITY_LENGTH", "ActivityLength")
MEASUREMENT_STRENGTH_SETS = os.getenv("MEASUREMENT_STRENGTH_SETS", "StrengthExerciseSet")
MEASUREMENT_STRENGTH_HR_ZONES = os.getenv("MEASUREMENT_STRENGTH_HR_ZONES", "StrengthHRZones")
MEASUREMENT_DEVICE_SYNC = os.getenv("MEASUREMENT_DEVICE_SYNC", "DeviceSync")
MEASUREMENT_GEAR_STATS = os.getenv("MEASUREMENT_GEAR_STATS", "GearStats")

# Intraday measurements for live "today" data
MEASUREMENT_STRESS_INTRADAY = os.getenv("MEASUREMENT_STRESS_INTRADAY", "StressIntraday")
MEASUREMENT_BODY_BATTERY_INTRADAY = os.getenv("MEASUREMENT_BODY_BATTERY_INTRADAY", "BodyBatteryIntraday")
FIELD_STRESS_LEVEL = os.getenv("FIELD_STRESS_LEVEL", "stressLevel")
FIELD_BODY_BATTERY_LEVEL = os.getenv("FIELD_BODY_BATTERY_LEVEL", "BodyBatteryLevel")

# Field names within measurements — override if your schema uses different names
FIELD_RESTING_HR = os.getenv("FIELD_RESTING_HR", "restingHeartRate")
FIELD_HRV = os.getenv("FIELD_HRV", "hrvValue")
FIELD_VO2_MAX_RUNNING = os.getenv("FIELD_VO2_MAX_RUNNING", "VO2_max_value")
FIELD_VO2_MAX_CYCLING = os.getenv("FIELD_VO2_MAX_CYCLING", "VO2_max_value_cycling")
FIELD_RACE_5K = os.getenv("FIELD_RACE_5K", "time5K")
FIELD_RACE_10K = os.getenv("FIELD_RACE_10K", "time10K")
FIELD_RACE_HALF = os.getenv("FIELD_RACE_HALF", "timeHalfMarathon")
FIELD_RACE_MARATHON = os.getenv("FIELD_RACE_MARATHON", "timeMarathon")
FIELD_WEIGHT = os.getenv("FIELD_WEIGHT", "weight")
FIELD_HR_ZONE_1 = os.getenv("FIELD_HR_ZONE_1", "hrTimeInZone_1")
FIELD_HR_ZONE_2 = os.getenv("FIELD_HR_ZONE_2", "hrTimeInZone_2")
FIELD_HR_ZONE_3 = os.getenv("FIELD_HR_ZONE_3", "hrTimeInZone_3")
FIELD_HR_ZONE_4 = os.getenv("FIELD_HR_ZONE_4", "hrTimeInZone_4")
FIELD_HR_ZONE_5 = os.getenv("FIELD_HR_ZONE_5", "hrTimeInZone_5")

# Training Status measurement fields (garmin-grafana v0.4.0+)
MEASUREMENT_TRAINING_STATUS    = os.getenv("MEASUREMENT_TRAINING_STATUS",    "TrainingStatus")
MEASUREMENT_TRAINING_READINESS = os.getenv("MEASUREMENT_TRAINING_READINESS", "TrainingReadiness")
FIELD_TRAINING_STATUS_CODE     = os.getenv("FIELD_TRAINING_STATUS_CODE",     "trainingStatus")
FIELD_TRAINING_STATUS_LABEL    = os.getenv("FIELD_TRAINING_STATUS_LABEL",    "trainingStatusFeedbackPhrase")
FIELD_ACUTE_LOAD               = os.getenv("FIELD_ACUTE_LOAD",               "dailyTrainingLoadAcute")
FIELD_CHRONIC_LOAD             = os.getenv("FIELD_CHRONIC_LOAD",             "dailyTrainingLoadChronic")
FIELD_LOAD_BALANCE_RATIO       = os.getenv("FIELD_LOAD_BALANCE_RATIO",       "dailyAcuteChronicWorkloadRatio")
FIELD_ACWR_PERCENT             = os.getenv("FIELD_ACWR_PERCENT",             "acwrPercent")
FIELD_FITNESS_TREND            = os.getenv("FIELD_FITNESS_TREND",            "fitnessTrend")
FIELD_READINESS_SCORE          = os.getenv("FIELD_READINESS_SCORE",          "trainingReadinessScore")
FIELD_READINESS_LABEL          = os.getenv("FIELD_READINESS_LABEL",          "trainingReadinessDescription")

# Sleep physiology (SleepIntraday measurement)
MEASUREMENT_SLEEP_INTRADAY = os.getenv("MEASUREMENT_SLEEP_INTRADAY", "SleepIntraday")
FIELD_SLEEP_HR             = os.getenv("FIELD_SLEEP_HR",             "heartRate")
FIELD_SLEEP_HRV            = os.getenv("FIELD_SLEEP_HRV",           "hrvData")
FIELD_SLEEP_RESPIRATION    = os.getenv("FIELD_SLEEP_RESPIRATION",    "respirationValue")
FIELD_SLEEP_SPO2           = os.getenv("FIELD_SLEEP_SPO2",          "spo2Reading")
FIELD_SLEEP_STRESS         = os.getenv("FIELD_SLEEP_STRESS",        "stressValue")
FIELD_SLEEP_BODY_BATTERY   = os.getenv("FIELD_SLEEP_BODY_BATTERY",  "bodyBattery")
FIELD_SLEEP_RESTLESS       = os.getenv("FIELD_SLEEP_RESTLESS",      "sleepRestlessValue")

# Activity load (fields in ActivitySummary)
FIELD_TRAINING_LOAD  = os.getenv("FIELD_TRAINING_LOAD",  "activityTrainingLoad")
FIELD_AEROBIC_TE     = os.getenv("FIELD_AEROBIC_TE",     "aerobicTrainingEffect")
FIELD_ANAEROBIC_TE   = os.getenv("FIELD_ANAEROBIC_TE",   "anaerobicTrainingEffect")

# Daily energy balance (fields in DailyStats)
FIELD_SEDENTARY_SECONDS      = os.getenv("FIELD_SEDENTARY_SECONDS",      "sedentarySeconds")
FIELD_ACTIVE_SECONDS         = os.getenv("FIELD_ACTIVE_SECONDS",         "activeSeconds")
FIELD_HIGHLY_ACTIVE_SECONDS  = os.getenv("FIELD_HIGHLY_ACTIVE_SECONDS",  "highlyActiveSeconds")
FIELD_SLEEPING_SECONDS       = os.getenv("FIELD_SLEEPING_SECONDS",       "sleepingSeconds")
FIELD_BMR_KCAL               = os.getenv("FIELD_BMR_KCAL",              "bmrKilocalories")
FIELD_BB_DURING_SLEEP        = os.getenv("FIELD_BB_DURING_SLEEP",       "bodyBatteryDuringSleep")
FIELD_ACTIVITY_STRESS_DUR    = os.getenv("FIELD_ACTIVITY_STRESS_DUR",   "activityStressDuration")
FIELD_ACTIVITY_STRESS_PCT    = os.getenv("FIELD_ACTIVITY_STRESS_PCT",   "activityStressPercentage")

# Fitness age (FitnessAge measurement)
MEASUREMENT_FITNESS_AGE       = os.getenv("MEASUREMENT_FITNESS_AGE",       "FitnessAge")
FIELD_FITNESS_AGE             = os.getenv("FIELD_FITNESS_AGE",             "fitnessAge")
FIELD_CHRONOLOGICAL_AGE       = os.getenv("FIELD_CHRONOLOGICAL_AGE",       "chronologicalAge")
FIELD_ACHIEVABLE_FITNESS_AGE  = os.getenv("FIELD_ACHIEVABLE_FITNESS_AGE",  "achievableFitnessAge")

# Lactate threshold (LactateThreshold measurement)
MEASUREMENT_LACTATE_THRESHOLD      = os.getenv("MEASUREMENT_LACTATE_THRESHOLD",      "LactateThreshold")
FIELD_LACTATE_THRESHOLD_HR_RUNNING = os.getenv("FIELD_LACTATE_THRESHOLD_HR_RUNNING", "HeartRateThreshold_RUNNING")

# Examples of sports that use pace (min/km); see utils.is_pace_sport for the rule
PACE_SPORTS: frozenset[str] = frozenset({
    "running", "run",
    "swimming", "swim",
    "walk", "walking", "hiking",
    "trail_running", "trail running", "treadmill_running",
    "lap_swimming", "open_water_swimming",
})

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _v1_client():
    """Return the v1 client singleton (lazy, thread-safe)."""
    global _v1_singleton
    if _v1_singleton is None:
        with _client_lock:
            if _v1_singleton is None:
                from influxdb import InfluxDBClient  # type: ignore
                _v1_singleton = InfluxDBClient(
                    host=INFLUXDB_HOST,
                    port=INFLUXDB_PORT,
                    username=INFLUXDB_USERNAME,
                    password=INFLUXDB_PASSWORD,
                    database=INFLUXDB_DATABASE,
                )
    return _v1_singleton


def _v2_client():
    """Return the v2 client singleton (lazy, thread-safe)."""
    global _v2_singleton
    if _v2_singleton is None:
        with _client_lock:
            if _v2_singleton is None:
                from influxdb_client import InfluxDBClient  # type: ignore
                url = f"http://{INFLUXDB_HOST}:{INFLUXDB_PORT}"
                _v2_singleton = InfluxDBClient(url=url, token=INFLUXDB_TOKEN, org=INFLUXDB_ORG)
    return _v2_singleton


def _close_clients():
    """Close singleton clients on interpreter shutdown."""
    global _v1_singleton, _v2_singleton
    for client in (_v1_singleton, _v2_singleton):
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
    _v1_singleton = None
    _v2_singleton = None


atexit.register(_close_clients)


def get_client():
    """Return the shared client singleton based on INFLUXDB_VERSION."""
    if INFLUXDB_VERSION == 2:
        return _v2_client()
    return _v1_client()


def sanitize_sport_type(sport_type: str | None) -> str | None:
    """
    Sanitize a user-provided sport_type for safe interpolation into
    InfluxQL / Flux queries.

    Returns None if the value is None, empty, or "all".
    Raises ValueError for characters that could enable query injection.
    """
    if sport_type is None or sport_type.strip() == "" or sport_type.strip().lower() == "all":
        return None
    cleaned = sport_type.strip().lower()
    if not re.match(r'^[a-z0-9 _-]+$', cleaned):
        raise ValueError(f"Invalid sport_type: {sport_type!r}")
    return cleaned


def _utc_to_local_date(ts) -> str | None:
    """Convert a UTC timestamp to a YYYY-MM-DD string in QUERY_TIMEZONE.

    Accepts datetime objects or ISO-format strings.  Returns None if ts is
    falsy.  When QUERY_TIMEZONE is UTC this is equivalent to str(ts)[:10].
    """
    if not ts:
        return None
    if isinstance(ts, str):
        # Parse ISO string — handles both '2026-04-15T21:00:00Z' and
        # '2026-04-15T21:00:00+00:00' formats from InfluxDB.
        ts = ts.replace("Z", "+00:00")
        try:
            ts = datetime.fromisoformat(ts)
        except (ValueError, TypeError):
            return str(ts)[:10]
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(QUERY_TZ).strftime("%Y-%m-%d")


def local_week_label(ts) -> str | None:
    """ISO week label of a timestamp's calendar date in QUERY_TIMEZONE."""
    return iso_week_label(_utc_to_local_date(ts))


def bucket_week_label(ts) -> str | None:
    """ISO week label for a Monday-anchored weekly bucket start.

    Shifted 12 h so that a bucket starting at Monday 00:00 (local or UTC)
    never falls back onto Sunday after time zone conversion.
    """
    if not ts:
        return None
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return local_week_label(ts + timedelta(hours=12))


def normalise_activity(row: dict) -> dict:
    """
    Map raw InfluxDB field names (which vary across garmin-grafana versions)
    to the canonical schema expected by the MCP tools.
    Missing fields are silently set to None — never raised as errors.
    """
    sport = pick(row, "sport_type", "sport", "activityType", "activity_type") or "unknown"
    sport = sport.lower().strip()

    distance_raw = safe_float(pick(row, "distance", "total_distance"))
    # garmin-grafana always stores distance in metres
    distance_km = round(distance_raw / 1000.0, 3) if distance_raw else None

    duration_raw = safe_float(pick(
        row, "elapsedDuration", "duration", "elapsed_duration",
        "total_elapsed_time", "totalElapsedTime", "moving_duration", "movingDuration"
    ))
    # garmin-grafana always stores duration in seconds
    duration_minutes = round(duration_raw / 60.0, 2) if duration_raw else None

    moving_raw = safe_float(pick(row, "movingDuration", "moving_duration"))
    moving_minutes = round(moving_raw / 60.0, 2) if moving_raw else None

    avg_hr = safe_float(pick(row, "average_hr", "avg_hr", "averageHR", "average_heart_rate"))
    max_hr = safe_float(pick(row, "max_hr", "maxHR", "max_heart_rate"))
    if avg_hr: avg_hr = round(avg_hr, 1)
    if max_hr: max_hr = round(max_hr, 1)

    calories = safe_int(pick(row, "calories", "total_calories", "active_calories"))
    elev = safe_float(pick(row, "elevationGain", "totalAscent", "elevation_gain", "total_ascent", "ascent", "elevation_gain_m"))
    if elev: elev = round(elev, 1)

    cadence = safe_float(pick(row, "average_cadence", "avg_cadence", "averageCadence"))
    if cadence: cadence = round(cadence, 1)

    avg_power_val = safe_float(pick(row, "averagePower", "avg_power", "average_power"))
    if avg_power_val: avg_power_val = round(avg_power_val, 1)

    avg_speed_raw = safe_float(pick(
        row, "average_speed", "avg_speed", "averageSpeed", "enhanced_avg_speed"
    ))
    avg_speed_kmh = round(avg_speed_raw * 3.6, 2) if avg_speed_raw and avg_speed_raw < 100 else (
        round(avg_speed_raw, 2) if avg_speed_raw else None
    )

    max_speed_raw = safe_float(pick(row, "maxSpeed", "max_speed", "enhanced_max_speed"))
    max_speed_kmh = round(max_speed_raw * 3.6, 2) if max_speed_raw and max_speed_raw < 100 else (
        round(max_speed_raw, 2) if max_speed_raw else None
    )

    # Pace (min/km) for run/swim/walk/hike; speed (km/h) for cycling/row/etc.
    if avg_speed_kmh and avg_speed_kmh > 0:
        avg_pace = round(60.0 / avg_speed_kmh, 2) if is_pace_sport(sport) else None
        avg_speed_out = avg_speed_kmh if not is_pace_sport(sport) else None
    else:
        avg_pace = None
        avg_speed_out = None

    # HR zones: seconds → minutes + percentage of total zone time
    _zone_fields = [FIELD_HR_ZONE_1, FIELD_HR_ZONE_2, FIELD_HR_ZONE_3, FIELD_HR_ZONE_4, FIELD_HR_ZONE_5]
    _zone_secs = [safe_float(pick(row, f)) or 0.0 for f in _zone_fields]
    _zone_mins = [round(s / 60.0, 1) for s in _zone_secs]
    _total_zone_min = sum(_zone_mins)

    def _zone_pct(val):
        if not val or _total_zone_min <= 0:
            return None
        return round(val / _total_zone_min * 100.0, 1)

    hr_zones = {
        "zone_1_minutes": _zone_mins[0] or None,
        "zone_1_pct": _zone_pct(_zone_mins[0]),
        "zone_2_minutes": _zone_mins[1] or None,
        "zone_2_pct": _zone_pct(_zone_mins[1]),
        "zone_3_minutes": _zone_mins[2] or None,
        "zone_3_pct": _zone_pct(_zone_mins[2]),
        "zone_4_minutes": _zone_mins[3] or None,
        "zone_4_pct": _zone_pct(_zone_mins[3]),
        "zone_5_minutes": _zone_mins[4] or None,
        "zone_5_pct": _zone_pct(_zone_mins[4]),
    } if _total_zone_min > 0 else None

    activity_id = parse_activity_id(pick(row, "Activity_ID", "ActivityID", "activity_id", "activityId"))
    activity_name = pick(row, "activityName", "activity_name", "name")

    ts = row.get("time") or row.get("timestamp")
    if ts and hasattr(ts, "isoformat"):
        ts = ts.isoformat()

    return {
        "activity_id": activity_id,
        "timestamp": ts,
        "activity_name": activity_name,
        "sport_type": sport,
        "distance_km": distance_km,
        "duration_minutes": duration_minutes,
        "moving_duration_minutes": moving_minutes,
        "avg_hr": avg_hr,
        "max_hr": max_hr,
        "calories": calories,
        "avg_pace_min_per_km": avg_pace,
        "avg_speed_kmh": avg_speed_out,
        "max_speed_kmh": max_speed_kmh,
        "elevation_gain_m": elev,
        "avg_cadence": cadence,
        "avg_power": avg_power_val,
        "max_power": None,  # backfilled from ActivityGPS by query_all_activities()
        "training_load": safe_float(pick(row, FIELD_TRAINING_LOAD, "activityTrainingLoad", "training_load")),
        "aerobic_training_effect": safe_float(pick(row, FIELD_AEROBIC_TE, "aerobicTrainingEffect", "aerobic_te")),
        "anaerobic_training_effect": safe_float(pick(row, FIELD_ANAEROBIC_TE, "anaerobicTrainingEffect", "anaerobic_te")),
        "hr_zones": hr_zones,
        "moderate_intensity_min": safe_float(row.get("moderateIntensityMinutes")),
        "vigorous_intensity_min": safe_float(row.get("vigorousIntensityMinutes")),
    }


def normalise_daily_stats(row: dict) -> dict:
    """Map raw DailyStats fields to canonical schema with friendly units."""
    ts = row.get("time") or row.get("_time")
    date_str = _utc_to_local_date(ts)

    high_stress = safe_float(pick(row, "highStressDuration", "high_stress_duration"))
    med_stress = safe_float(pick(row, "mediumStressDuration", "medium_stress_duration"))
    low_stress = safe_float(pick(row, "lowStressDuration", "low_stress_duration"))
    rest_stress = safe_float(pick(row, "restStressDuration", "rest_stress_duration"))
    dist_raw = safe_float(pick(row, "totalDistanceMeters", "total_distance_meters"))

    def _secs_to_hours(val):
        f = safe_float(val)
        return round(f / 3600.0, 2) if f else None

    def _secs_to_mins(val):
        f = safe_float(val)
        return round(f / 60.0, 1) if f else None

    return {
        "date": date_str,
        "resting_hr": safe_float(pick(row, "restingHeartRate", "resting_heart_rate")),
        "body_battery_at_wake": safe_int(pick(row, "bodyBatteryAtWakeTime", "body_battery_at_wake")),
        "body_battery_high": safe_int(pick(row, "bodyBatteryHighestValue", "body_battery_highest")),
        "body_battery_low": safe_int(pick(row, "bodyBatteryLowestValue", "body_battery_lowest")),
        "body_battery_drained": safe_int(pick(row, "bodyBatteryDrainedValue", "body_battery_drained")),
        "body_battery_charged": safe_int(pick(row, "bodyBatteryChargedValue", "body_battery_charged")),
        "body_battery_during_sleep": safe_int(pick(row, FIELD_BB_DURING_SLEEP, "bodyBatteryDuringSleep")),
        "total_steps": safe_int(pick(row, "totalSteps", "total_steps")),
        "total_distance_km": round(dist_raw / 1000.0, 2) if dist_raw else None,
        "active_calories": safe_int(pick(row, "activeKilocalories", "active_kilocalories")),
        "bmr_kcal": safe_int(pick(row, FIELD_BMR_KCAL, "bmrKilocalories")),
        "moderate_intensity_min": safe_float(pick(row, "moderateIntensityMinutes", "moderate_intensity_minutes")),
        "vigorous_intensity_min": safe_float(pick(row, "vigorousIntensityMinutes", "vigorous_intensity_minutes")),
        "stress_high_min": round(high_stress / 60.0, 1) if high_stress else None,
        "stress_medium_min": round(med_stress / 60.0, 1) if med_stress else None,
        "stress_low_min": round(low_stress / 60.0, 1) if low_stress else None,
        "stress_rest_min": round(rest_stress / 60.0, 1) if rest_stress else None,
        "activity_stress_min": _secs_to_mins(pick(row, FIELD_ACTIVITY_STRESS_DUR, "activityStressDuration")),
        "activity_stress_pct": safe_float(pick(row, FIELD_ACTIVITY_STRESS_PCT, "activityStressPercentage")),
        "total_stress_min": _secs_to_mins(pick(row, "stressDuration", "stress_duration")),
        "stress_pct": safe_float(pick(row, "stressPercentage", "stress_percentage")),
        "uncategorized_stress_min": _secs_to_mins(pick(row, "uncategorizedStressDuration", "uncategorized_stress_duration")),
        "sedentary_hours": _secs_to_hours(pick(row, FIELD_SEDENTARY_SECONDS, "sedentarySeconds")),
        "active_hours": _secs_to_hours(pick(row, FIELD_ACTIVE_SECONDS, "activeSeconds")),
        "highly_active_hours": _secs_to_hours(pick(row, FIELD_HIGHLY_ACTIVE_SECONDS, "highlyActiveSeconds")),
        "sleeping_hours": _secs_to_hours(pick(row, FIELD_SLEEPING_SECONDS, "sleepingSeconds")),
        "avg_spo2": safe_float(pick(row, "averageSpo2", "average_spo2")),
        "lowest_spo2": safe_float(pick(row, "lowestSpo2", "lowest_spo2")),
        "max_hr": safe_float(pick(row, "maxHeartRate", "max_heart_rate")),
        "min_hr": safe_float(pick(row, "minHeartRate", "min_heart_rate")),
        "floors_ascended": safe_float(pick(row, "floorsAscended", "floors_ascended")),
        "floors_descended": safe_float(pick(row, "floorsDescended", "floors_descended")),
        "floors_ascended_meters": safe_float(pick(row, "floorsAscendedInMeters", "floors_ascended_in_meters")),
        "floors_descended_meters": safe_float(pick(row, "floorsDescendedInMeters", "floors_descended_in_meters")),
        "min_avg_hr": safe_float(row.get("minAvgHeartRate")),
        "max_avg_hr": safe_float(row.get("maxAvgHeartRate")),
        "stress_measurement_total_min": _secs_to_mins(row.get("totalStressDuration")),
        "stress_rest_pct": safe_float(row.get("restStressPercentage")),
        "stress_low_pct": safe_float(row.get("lowStressPercentage")),
        "stress_medium_pct": safe_float(row.get("mediumStressPercentage")),
        "stress_high_pct": safe_float(row.get("highStressPercentage")),
        "uncategorized_stress_pct": safe_float(row.get("uncategorizedStressPercentage")),
    }


def normalise_sleep(row: dict) -> dict:
    """Map raw SleepSummary fields to canonical schema. Seconds -> hours."""
    ts = row.get("time") or row.get("_time")
    date_str = _utc_to_local_date(ts)

    def _secs_to_hours(val):
        f = safe_float(val)
        return round(f / 3600.0, 2) if f else None

    return {
        "date": date_str,
        "sleep_score": safe_int(pick(row, "sleepScore", "sleep_score")),
        "total_sleep_hours": _secs_to_hours(pick(row, "sleepTimeSeconds", "sleep_time_seconds")),
        "deep_sleep_hours": _secs_to_hours(pick(row, "deepSleepSeconds", "deep_sleep_seconds")),
        "light_sleep_hours": _secs_to_hours(pick(row, "lightSleepSeconds", "light_sleep_seconds")),
        "rem_sleep_hours": _secs_to_hours(pick(row, "remSleepSeconds", "rem_sleep_seconds")),
        "awake_hours": _secs_to_hours(pick(row, "awakeSleepSeconds", "awake_sleep_seconds")),
        "awake_count": safe_int(pick(row, "awakeCount", "awake_count")),
        "avg_overnight_hrv": safe_float(pick(row, "avgOvernightHrv", "avg_overnight_hrv")),
        "avg_sleep_stress": safe_float(pick(row, "avgSleepStress", "avg_sleep_stress")),
        "body_battery_change": safe_int(pick(row, "bodyBatteryChange", "body_battery_change")),
        "resting_hr": safe_float(pick(row, "restingHeartRate", "resting_heart_rate")),
        "avg_spo2": safe_float(pick(row, "averageSpO2Value", "average_spo2_value")),
        "lowest_spo2": safe_float(pick(row, "lowestSpO2Value", "lowest_spo2_value")),
        "highest_spo2": safe_float(pick(row, "highestSpO2Value", "highest_spo2_value")),
        "avg_respiration": safe_float(pick(row, "averageRespirationValue", "average_respiration_value")),
        "highest_respiration": safe_float(pick(row, "highestRespirationValue", "highest_respiration_value")),
        "lowest_respiration": safe_float(pick(row, "lowestRespirationValue", "lowest_respiration_value")),
        "restless_count": safe_int(pick(row, "restlessMomentsCount", "restless_moments_count")),
    }


def normalise_lap(row: dict, sport: str = "unknown") -> dict:
    """Map raw ActivityLap fields to canonical schema."""
    index = safe_int(pick(row, "Index", "index", "lap_index"))

    dist_raw = safe_float(pick(row, "Distance", "distance"))
    # garmin-grafana always stores distance in metres
    dist_km = round(dist_raw / 1000.0, 3) if dist_raw else None

    elapsed_raw = safe_float(pick(row, "Elapsed_Time", "elapsed_time", "total_elapsed_time"))
    # Lap durations are typically < 300s, so use seconds-to-minutes without heuristic
    elapsed_min = round(elapsed_raw / 60.0, 2) if elapsed_raw else None

    avg_speed_raw = safe_float(pick(row, "Avg_Speed", "avg_speed"))
    avg_speed_kmh = round(avg_speed_raw * 3.6, 2) if avg_speed_raw and avg_speed_raw < 100 else (
        round(avg_speed_raw, 2) if avg_speed_raw else None
    )
    max_speed_raw = safe_float(pick(row, "Max_Speed", "max_speed"))
    max_speed_kmh = round(max_speed_raw * 3.6, 2) if max_speed_raw and max_speed_raw < 100 else (
        round(max_speed_raw, 2) if max_speed_raw else None
    )

    avg_pace = round(60.0 / avg_speed_kmh, 2) if avg_speed_kmh and avg_speed_kmh > 0 and is_pace_sport(sport) else None

    return {
        "index": index,
        "distance_km": dist_km,
        "elapsed_time_minutes": elapsed_min,
        "avg_hr": safe_float(pick(row, "Avg_HR", "avg_hr")),
        "max_hr": safe_float(pick(row, "Max_HR", "max_hr")),
        "avg_speed_kmh": avg_speed_kmh if not is_pace_sport(sport) else None,
        "max_speed_kmh": max_speed_kmh if not is_pace_sport(sport) else None,
        "avg_pace_min_per_km": avg_pace,
        "calories": safe_int(pick(row, "Calories", "calories")),
        "avg_cadence": safe_float(pick(row, "Avg_Cadence", "avg_cadence")),
        "avg_power": safe_float(pick(row, "Avg_Power", "avg_power")),
        "avg_temperature_c": safe_float(pick(row, "Avg_Temperature", "avg_temperature")),
        "standing_duration_seconds": safe_float(pick(row, "Standing_Duration", "standing_duration")),
        "ascent_m": safe_float(row.get("Ascent")),
        "descent_m": safe_float(row.get("Descent")),
        "cycles": safe_int(row.get("Cycles")),
        "avg_stroke_distance_m": safe_float(row.get("Avg_Stroke_Distance")),
        "lengths": safe_int(row.get("Lengths")),
    }


# Athlete-verified compound status→coaching-advice map.
# Each key is the full trainingStatusFeedbackPhrase string from garmin-grafana
# (e.g. "PRODUCTIVE_1").  Values are human-readable coaching text confirmed
# against the Garmin Connect app.  New statuses are added incrementally as
# the athlete encounters and verifies them.
TRAINING_STATUS_MAP: dict[str, str] = {
    "PRODUCTIVE_1": "Productive (Balanced)",
    "PRODUCTIVE_3": "Productive (High Aerobic Focus — load building well, maintain or increase slightly)",
    "PRODUCTIVE_4": "Productive (Building — acute load rising above chronic, training stimulus increasing)",
    "PRODUCTIVE_5": "Productive (Strong Build — acute load significantly above chronic, high training stimulus)",
    "PEAKING_1": "Peaking (Load tapering — acute load dropping below chronic, fitness is consolidating)",
    "MAINTAINING_2": "Maintaining (High Aerobic Shortage)",
    "MAINTAINING_1": "Maintaining (Balanced)",
    "DETRAINING": "Detraining",
    "RECOVERY_1": "Recovery (Above Targets - Load too high, scale back duration/frequency)",
}


def _decode_feedback_phrase(raw: str | None) -> str | None:
    """Look up compound phrase in TRAINING_STATUS_MAP; flag unmapped ones."""
    if not raw:
        return None
    if raw in TRAINING_STATUS_MAP:
        return TRAINING_STATUS_MAP[raw]
    return f"{raw} (UNMAPPED_STATUS)"


def _normalise_training_status(row: dict) -> dict:
    """Map raw TrainingStatus fields to a canonical dict."""
    ts = row.get("time") or row.get("timestamp")
    raw_phrase = pick(row, FIELD_TRAINING_STATUS_LABEL, "trainingStatusFeedbackPhrase", "status")
    return {
        "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
        "status_code": safe_int(pick(row, FIELD_TRAINING_STATUS_CODE, "trainingStatus")),
        "status_label": raw_phrase,
        "garmin_coaching_advice": _decode_feedback_phrase(raw_phrase),
        "acute_load": safe_int(pick(row, FIELD_ACUTE_LOAD, "dailyTrainingLoadAcute", "acute_load")),
        "chronic_load": safe_int(pick(row, FIELD_CHRONIC_LOAD, "dailyTrainingLoadChronic", "chronic_load")),
        "load_balance_ratio": safe_float(pick(row, FIELD_LOAD_BALANCE_RATIO, "dailyAcuteChronicWorkloadRatio", "load_balance")),
        "acwr_percent": safe_int(pick(row, FIELD_ACWR_PERCENT, "acwrPercent", "acwr_percent")),
        "fitness_trend": safe_int(pick(row, FIELD_FITNESS_TREND, "fitnessTrend", "fitness_trend")),
        "max_chronic_load": safe_float(pick(row, "maxTrainingLoadChronic", "max_chronic_load")),
        "min_chronic_load": safe_float(pick(row, "minTrainingLoadChronic", "min_chronic_load")),
    }


def _normalise_training_readiness(row: dict) -> dict:
    """Map raw TrainingReadiness fields to a canonical dict."""
    ts = row.get("time") or row.get("timestamp")
    return {
        "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
        "score": safe_int(pick(row, FIELD_READINESS_SCORE, "trainingReadinessScore", "readinessScore", "score")),
        "description": pick(row, FIELD_READINESS_LABEL, "trainingReadinessDescription", "description"),
        "sleep_score": safe_int(pick(row, "sleepScore", "sleep_score")),
        "hrv_ratio": safe_float(pick(row, "hrvRatio", "hrv_ratio")),
        "recovery_time_h": safe_int(pick(row, "recoveryTimeValue", "recoveryTime", "recovery_time")),
        "stress_history": safe_float(pick(row, "stressHistory", "stress_history")),
        "activity_history": safe_float(pick(row, "activityHistory", "activity_history")),
    }


# ---------------------------------------------------------------------------
# InfluxQL queries (v1)
# ---------------------------------------------------------------------------

def _flux_week_start(days: int) -> str:
    """Local Monday 00:00 (as UTC ISO) at least *days* ago: the first full weekly window."""
    start = datetime.now(QUERY_TZ) - timedelta(days=days)
    monday = (start - timedelta(days=start.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return monday.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Prefix for Flux queries whose weekly windows must follow QUERY_TIMEZONE
_FLUX_LOCATION = f'import "timezone"\noption location = timezone.location(name: "{_QUERY_TZ_NAME}")\n'


def _v1_query(q: str) -> list[dict]:
    client = _v1_client()
    result = client.query(q)
    return list(result.get_points())


def _v1_show_measurements() -> list[str]:
    client = _v1_client()
    result = client.query("SHOW MEASUREMENTS")
    return [p["name"] for p in result.get_points()]


# ---------------------------------------------------------------------------
# Flux queries (v2)
# ---------------------------------------------------------------------------

def _v2_query(q: str) -> list[dict]:
    client = _v2_client()
    qapi = client.query_api()
    tables = qapi.query(q)
    rows = []
    for table in tables:
        for record in table.records:
            rows.append(record.values)
    return rows


def _v2_show_measurements() -> list[str]:
    q = f'''
    import "influxdata/influxdb/schema"
    schema.measurements(bucket: "{INFLUXDB_DATABASE}")
    '''
    client = _v2_client()
    qapi = client.query_api()
    tables = qapi.query(q)
    names = []
    for table in tables:
        for record in table.records:
            names.append(record.get_value())
    return names


# ---------------------------------------------------------------------------
# Public API used by tools
# ---------------------------------------------------------------------------

def get_measurements() -> list[str]:
    """Return all measurement names in the database."""
    try:
        if INFLUXDB_VERSION == 2:
            return _v2_show_measurements()
        return _v1_show_measurements()
    except Exception as exc:
        logger.warning("Could not list measurements: %s", exc)
        return []


def ping() -> bool:
    """Return True if InfluxDB responds."""
    try:
        if INFLUXDB_VERSION == 2:
            _v2_client().health()
        else:
            _v1_client().ping()
        return True
    except Exception:
        return False


def _dedup_activities(rows: list[dict]) -> list[dict]:
    """One row per activity, in the order given, without "END" marker rows.

    garmin-grafana writes a "No Activity" end marker for every activity, and
    one copy of each row per device, so rows must be collapsed before any
    limit is applied.
    """
    groups: dict[Any, list[dict]] = {}
    for r in rows:
        if str(pick(r, "sport_type", "sport", "activityType", "activity_type") or "").lower() == "no activity":
            continue
        key = pick(r, "Activity_ID", "ActivityID") or r.get("time") or r.get("_time")
        groups.setdefault(str(key), []).append(r)
    return [max(g, key=_non_null_count) for g in groups.values()]


def _query_activity_rows(days: int | None) -> list[dict]:
    """Deduplicated raw ActivitySummary rows, newest first (all time if days is None)."""
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -{days or 3650}d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITIES}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> group()
              |> sort(columns: ["_time"], desc: true)
            '''
            rows = _v2_query(q)
        else:
            where = f"WHERE time >= now() - {days}d " if days else ""
            rows = _v1_query(
                f'SELECT * FROM "{MEASUREMENT_ACTIVITIES}" {where}ORDER BY time DESC'
            )
    except Exception as exc:
        raise ConnectionError(str(exc)) from exc
    return _dedup_activities(rows)


def _backfill_lap_metrics(activities: list[dict]) -> list[dict]:
    """Fill avg_power / avg_cadence from ActivityLap (ActivitySummary has neither)."""
    missing = [
        a for a in activities
        if a.get("activity_id") and (a.get("avg_power") is None or a.get("avg_cadence") is None)
    ]
    if not missing:
        return activities
    stamps = [str(a["timestamp"]) for a in missing if a.get("timestamp")]
    lap_metrics = _query_all_lap_power(min(stamps)[:10] if stamps else None)
    for act in missing:
        power, cadence = lap_metrics.get(str(act["activity_id"]), (None, None))
        if act.get("avg_power") is None:
            act["avg_power"] = power
        if act.get("avg_cadence") is None:
            act["avg_cadence"] = cadence
    return activities


def _activities(days: int | None, sport_type: str | None, limit: int | None) -> list[dict]:
    """Normalised activities, newest first, filtered then limited."""
    try:
        sport_type = sanitize_sport_type(sport_type)
    except ValueError:
        sport_type = None  # invalid input → no filter
    activities = [normalise_activity(r) for r in _query_activity_rows(days)]
    activities = [a for a in activities if sport_matches(sport_type, a["sport_type"])]
    return _backfill_lap_metrics(activities[:limit])


def query_last_activity() -> dict | None:
    """
    Return the single most-recent activity row, normalised.
    Returns None if there is none; raises ConnectionError if unreachable.
    """
    # Look at the last year first: it keeps the /health probe cheap
    rows = _activities(365, None, 1) or _activities(None, None, 1)
    return rows[0] if rows else None


def query_recent_activities(days: int, sport_type: str | None, limit: int) -> list[dict]:
    """
    Return activity rows for the last `days` days, optionally filtered
    by sport_type, newest-first, capped at `limit`.
    """
    return _activities(days, sport_type, limit)


def query_resting_hr_weekly(weeks: int) -> list[dict]:
    """
    Return weekly-average resting HR rows for the last `weeks` weeks.
    Returns [] silently if the measurement doesn't exist.
    """
    days = weeks * 7

    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            {_FLUX_LOCATION}from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {_flux_week_start(days)})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_RESTING_HR}")
              |> aggregateWindow(every: 1w, offset: 4d, timeSrc: "_start", fn: mean, createEmpty: false)
              |> yield(name: "mean")
            '''
            return _v2_query(q)
        else:
            q = (
                f'SELECT MEAN("{FIELD_RESTING_HR}") AS avg_rhr '
                f'FROM "{MEASUREMENT_RESTING_HR}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            return _v1_query(q)
    except Exception as exc:
        logger.debug("Resting HR query failed (non-fatal): %s", exc)
        return []


def query_hrv_weekly(weeks: int) -> list[dict]:
    """
    Return weekly-average HRV rows.
    Returns [] silently if the measurement doesn't exist.
    """
    days = weeks * 7

    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            {_FLUX_LOCATION}from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {_flux_week_start(days)})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_HRV}")
              |> aggregateWindow(every: 1w, offset: 4d, timeSrc: "_start", fn: mean, createEmpty: false)
              |> yield(name: "mean")
            '''
            return _v2_query(q)
        else:
            q = (
                f'SELECT MEAN("{FIELD_HRV}") AS avg_hrv '
                f'FROM "{MEASUREMENT_HRV}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            return _v1_query(q)
    except Exception as exc:
        logger.debug("HRV query failed (non-fatal): %s", exc)
        return []


# ---------------------------------------------------------------------------
# New query functions for recovery, detail, fitness, and zone tools
# ---------------------------------------------------------------------------

def query_daily_stats(days: int) -> list[dict]:
    """Return normalised DailyStats rows for the last `days` days."""
    if INFLUXDB_VERSION == 2:
        q = f'''
        from(bucket: "{INFLUXDB_DATABASE}")
          |> range(start: -{days}d)
          |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_DAILY_STATS}")
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
          |> sort(columns: ["_time"], desc: true)
        '''
        try:
            raw = _v2_query(q)
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc
    else:
        q = (
            f'SELECT * FROM "{MEASUREMENT_DAILY_STATS}" '
            f'WHERE time >= now() - {days}d '
            f'ORDER BY time DESC'
        )
        try:
            raw = _v1_query(q)
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc
    return [normalise_daily_stats(r) for r in _dedup_rows(raw)]


def query_stress_intraday_today() -> list[dict]:
    """Return raw StressIntraday readings from local midnight today to now.

    Returns [] silently if the measurement doesn't exist or has no data.
    """
    today_start = (
        datetime.now(QUERY_TZ)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {today_start})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_STRESS_INTRADAY}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> sort(columns: ["_time"], desc: false)
            '''
            return _dedup_rows(_v2_query(q))
        else:
            q = (
                f'SELECT * FROM "{MEASUREMENT_STRESS_INTRADAY}" '
                f"WHERE time >= '{today_start}' "
                f"ORDER BY time ASC"
            )
            return _dedup_rows(_v1_query(q))
    except Exception as exc:
        logger.debug("StressIntraday query failed (non-fatal): %s", exc)
        return []


def query_body_battery_intraday_today() -> list[dict]:
    """Return raw BodyBatteryIntraday readings from local midnight today to now.

    Returns [] silently if the measurement doesn't exist or has no data.
    """
    today_start = (
        datetime.now(QUERY_TZ)
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {today_start})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_BODY_BATTERY_INTRADAY}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> sort(columns: ["_time"], desc: false)
            '''
            return _dedup_rows(_v2_query(q))
        else:
            q = (
                f'SELECT * FROM "{MEASUREMENT_BODY_BATTERY_INTRADAY}" '
                f"WHERE time >= '{today_start}' "
                f"ORDER BY time ASC"
            )
            return _dedup_rows(_v1_query(q))
    except Exception as exc:
        logger.debug("BodyBatteryIntraday query failed (non-fatal): %s", exc)
        return []


def query_sleep_summary(days: int) -> list[dict]:
    """Return normalised SleepSummary rows for the last `days` days."""
    if INFLUXDB_VERSION == 2:
        q = f'''
        from(bucket: "{INFLUXDB_DATABASE}")
          |> range(start: -{days}d)
          |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_SLEEP_SUMMARY}")
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
          |> sort(columns: ["_time"], desc: true)
        '''
        try:
            raw = _v2_query(q)
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc
    else:
        q = (
            f'SELECT * FROM "{MEASUREMENT_SLEEP_SUMMARY}" '
            f'WHERE time >= now() - {days}d '
            f'ORDER BY time DESC'
        )
        try:
            raw = _v1_query(q)
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc
    return [normalise_sleep(r) for r in raw]


def _non_null_count(row: dict) -> int:
    """Count non-None, non-empty values (ignoring tag/meta keys)."""
    _SKIP = {"time", "_time", "Device", "Database_Name", "ActivitySelector", "ActivityID"}
    return sum(1 for k, v in row.items() if k not in _SKIP and v is not None and v != "")


def _dedup_rows(rows: list[dict], key: str = "time") -> list[dict]:
    """
    Remove duplicate rows caused by garmin-grafana writing one row per
    device (e.g. Edge 540 + Forerunner 165).  When duplicates exist, keeps
    the row with the most steps (a lower count is an earlier, incomplete
    snapshot), then the one with the most populated fields.
    """
    groups: dict[Any, list[dict]] = {}
    for r in rows:
        k = r.get(key)
        groups.setdefault(k, []).append(r)
    out: list[dict] = []
    for group in groups.values():
        best = max(
            group, key=lambda r: (safe_float(r.get("totalSteps")) or 0.0, _non_null_count(r))
        ) if len(group) > 1 else group[0]
        out.append(best)
    return out


def _dedup_laps(rows: list[dict]) -> list[dict]:
    """
    Remove duplicate lap rows using (time, Index) as composite key.
    Keeps the row with the most populated fields.
    """
    groups: dict[Any, list[dict]] = {}
    for r in rows:
        k = (r.get("time") or r.get("_time"), r.get("Index"))
        groups.setdefault(k, []).append(r)
    out: list[dict] = []
    for group in groups.values():
        best = max(group, key=_non_null_count) if len(group) > 1 else group[0]
        out.append(best)
    return out


def query_activity_summary_by_id(activity_id: int) -> list[dict]:
    """
    Return raw ActivitySummary rows for a specific activity ID.
    May include sentinel rows — caller should filter activityType='No Activity'.

    Strategy (v1): try ActivityID tag first (indexed, fast); if empty fall back
    to Activity_ID integer field scan over the last 5 years (reliable for all
    garmin-grafana versions regardless of whether the tag was written).
    """
    if INFLUXDB_VERSION == 2:
        q = f'''
        from(bucket: "{INFLUXDB_DATABASE}")
          |> range(start: -1825d)
          |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITIES}")
          |> filter(fn: (r) => r["ActivityID"] == "{activity_id}"
                            or r["Activity_ID"] == {activity_id})
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
        '''
        try:
            return _dedup_rows(_v2_query(q))
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc
    else:
        # Try tag-based lookup first (fast, indexed)
        q_tag = (
            f'SELECT * FROM "{MEASUREMENT_ACTIVITIES}" '
            f"WHERE \"ActivityID\" = '{activity_id}'"
        )
        try:
            rows = _dedup_rows(_v1_query(q_tag))
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc

        if rows:
            return rows

        # Fall back to field-based lookup — garmin-grafana doesn't always
        # write the ActivityID tag to ActivitySummary.
        try:
            activity_id_int = int(activity_id)
        except (TypeError, ValueError):
            return []

        q_field = (
            f'SELECT * FROM "{MEASUREMENT_ACTIVITIES}" '
            f'WHERE "Activity_ID" = {activity_id_int} '
            f"AND time >= now() - 1825d"
        )
        try:
            return _dedup_rows(_v1_query(q_field))
        except Exception as exc:
            raise ConnectionError(str(exc)) from exc


def query_activity_session_by_id(activity_id: int) -> list[dict]:
    """
    Return raw ActivitySession rows for a specific activity ID.
    Returns [] silently if measurement doesn't exist.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -365d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_SESSION}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
            '''
            return _dedup_rows(_v2_query(q))
        else:
            q = (
                f'SELECT * FROM "{MEASUREMENT_ACTIVITY_SESSION}" '
                f"WHERE \"ActivityID\" = '{activity_id}'"
            )
            return _dedup_rows(_v1_query(q))
    except Exception as exc:
        logger.debug("ActivitySession query failed (non-fatal): %s", exc)
        return []


def query_activity_laps_by_id(activity_id: int) -> list[dict]:
    """
    Return raw ActivityLap rows for a specific activity ID, ordered by time ASC.
    Returns [] silently if measurement doesn't exist.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -365d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_LAP}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> sort(columns: ["_time"], desc: false)
            '''
            return _dedup_laps(_v2_query(q))
        else:
            q = (
                f'SELECT * FROM "{MEASUREMENT_ACTIVITY_LAP}" '
                f"WHERE \"ActivityID\" = '{activity_id}' "
                f"ORDER BY time ASC"
            )
            return _dedup_laps(_v1_query(q))
    except Exception as exc:
        logger.debug("ActivityLap query failed (non-fatal): %s", exc)
        return []


def query_vo2max_weekly(weeks: int) -> list[dict]:
    """Return weekly-sampled VO2max values. Returns [] silently on failure."""
    days = weeks * 7
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            {_FLUX_LOCATION}from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {_flux_week_start(days)})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_VO2_MAX}")
              |> aggregateWindow(every: 1w, offset: 4d, timeSrc: "_start", fn: last, createEmpty: false)
              |> yield(name: "last")
            '''
            return _v2_query(q)
        else:
            q = (
                f'SELECT LAST("{FIELD_VO2_MAX_RUNNING}") AS vo2max_running, '
                f'LAST("{FIELD_VO2_MAX_CYCLING}") AS vo2max_cycling '
                f'FROM "{MEASUREMENT_VO2_MAX}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            return _v1_query(q)
    except Exception as exc:
        logger.debug("VO2max query failed (non-fatal): %s", exc)
        return []


def query_race_predictions_weekly(weeks: int) -> list[dict]:
    """Return weekly-sampled race prediction times. Returns [] silently on failure."""
    days = weeks * 7
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            {_FLUX_LOCATION}from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {_flux_week_start(days)})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_RACE_PREDICTIONS}")
              |> aggregateWindow(every: 1w, offset: 4d, timeSrc: "_start", fn: last, createEmpty: false)
              |> yield(name: "last")
            '''
            return _v2_query(q)
        else:
            q = (
                f'SELECT LAST("{FIELD_RACE_5K}") AS time_5k, '
                f'LAST("{FIELD_RACE_10K}") AS time_10k, '
                f'LAST("{FIELD_RACE_HALF}") AS time_half, '
                f'LAST("{FIELD_RACE_MARATHON}") AS time_marathon '
                f'FROM "{MEASUREMENT_RACE_PREDICTIONS}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            return _v1_query(q)
    except Exception as exc:
        logger.debug("Race predictions query failed (non-fatal): %s", exc)
        return []


def query_weight_weekly(weeks: int) -> list[dict]:
    """Return weekly-sampled weight values. Returns [] silently on failure."""
    days = weeks * 7
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            {_FLUX_LOCATION}from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {_flux_week_start(days)})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_BODY_COMPOSITION}")
              |> aggregateWindow(every: 1w, offset: 4d, timeSrc: "_start", fn: last, createEmpty: false)
              |> yield(name: "last")
            '''
            return _v2_query(q)
        else:
            q = (
                f'SELECT LAST("{FIELD_WEIGHT}") AS weight, LAST("bmi") AS bmi '
                f'FROM "{MEASUREMENT_BODY_COMPOSITION}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            return _v1_query(q)
    except Exception as exc:
        logger.debug("Weight query failed (non-fatal): %s", exc)
        return []


def query_field_keys(measurement: str) -> list[dict[str, str]]:
    """
    Return field keys and their types for a given measurement.
    Each entry: {"field": "<name>", "type": "<type>"}.
    Returns [] on failure.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            import "influxdata/influxdb/schema"
            schema.measurementFieldKeys(
                bucket: "{INFLUXDB_DATABASE}",
                measurement: "{measurement}",
            )
            '''
            tables = _v2_client().query_api().query(q)
            fields = []
            for table in tables:
                for record in table.records:
                    fields.append({
                        "field": record.get_value(),
                        "type": record.values.get("type", "unknown"),
                    })
            return fields
        else:
            result = _v1_client().query(
                f'SHOW FIELD KEYS FROM "{measurement}"'
            )
            return [
                {"field": p["fieldKey"], "type": p.get("fieldType", "unknown")}
                for p in result.get_points()
            ]
    except Exception as exc:
        logger.warning("Could not get field keys for %s: %s", measurement, exc)
        return []


def query_tag_keys(measurement: str) -> list[str]:
    """
    Return tag key names for a given measurement.
    Returns [] on failure.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            import "influxdata/influxdb/schema"
            schema.measurementTagKeys(
                bucket: "{INFLUXDB_DATABASE}",
                measurement: "{measurement}",
            )
            '''
            tables = _v2_client().query_api().query(q)
            tags = []
            for table in tables:
                for record in table.records:
                    val = record.get_value()
                    if not val.startswith("_"):
                        tags.append(val)
            return tags
        else:
            result = _v1_client().query(
                f'SHOW TAG KEYS FROM "{measurement}"'
            )
            return [p["tagKey"] for p in result.get_points()]
    except Exception as exc:
        logger.warning("Could not get tag keys for %s: %s", measurement, exc)
        return []


def query_activity_hr_zones(days: int) -> list[dict]:
    """
    Return one raw row per activity with HR zone fields for aggregation.
    Sport filtering is done in Python for consistency with field-name flexibility.
    """
    return _query_activity_rows(days)


def query_all_activities() -> list[dict]:
    """
    Return ALL activities from ActivitySummary (no time/limit filter),
    deduplicated and normalised.  Used for personal records computation.
    """
    activities = _activities(None, None, None)

    # Backfill max_power from ActivityGPS (single server-side MAX aggregate)
    gps_max = _query_all_max_power_from_gps()
    if gps_max:
        for act in activities:
            aid = act.get("activity_id")
            if aid is not None:
                act["max_power"] = gps_max.get(str(aid))

    return activities


def _query_all_lap_power(since: str | None = None) -> dict[str, tuple[float | None, float | None]]:
    """
    Bulk-fetch Avg_Power and Avg_Cadence from all ActivityLap rows,
    compute duration-weighted averages per ActivityID.  `since` (YYYY-MM-DD)
    limits the scan to laps from that day on.

    Returns {activity_id: (weighted_avg_power, weighted_avg_cadence)}.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {since or "-3650d"})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_LAP}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
            '''
            raw = _v2_query(q)
        else:
            where = f"WHERE time >= '{since}T00:00:00Z' " if since else ""
            q = f'SELECT * FROM "{MEASUREMENT_ACTIVITY_LAP}" {where}ORDER BY time ASC'
            raw = _v1_query(q)
    except Exception as exc:
        logger.debug("Lap power bulk query failed (non-fatal): %s", exc)
        return {}

    deduped = _dedup_laps(raw)

    # Group laps by ActivityID and compute weighted averages
    from collections import defaultdict
    by_activity: dict[str, list[dict]] = defaultdict(list)
    for lap in deduped:
        aid = lap.get("ActivityID") or lap.get("Activity_ID") or lap.get("activity_id")
        if aid:
            by_activity[str(aid)].append(lap)

    result: dict[str, tuple[float | None, float | None]] = {}
    for aid, laps in by_activity.items():
        total_power_dur = 0.0
        total_power_val = 0.0
        total_cad_dur = 0.0
        total_cad_val = 0.0
        for lap in laps:
            dur = safe_float(lap.get("Elapsed_Time") or lap.get("elapsed_time"))
            if not dur or dur <= 0:
                continue
            pw = safe_float(lap.get("Avg_Power") or lap.get("avg_power"))
            if pw is not None and pw > 0:
                total_power_val += pw * dur
                total_power_dur += dur
            cad = safe_float(lap.get("Avg_Cadence") or lap.get("avg_cadence"))
            if cad is not None and cad > 0:
                total_cad_val += cad * dur
                total_cad_dur += dur

        avg_pw = round(total_power_val / total_power_dur, 1) if total_power_dur > 0 else None
        avg_cad = round(total_cad_val / total_cad_dur, 1) if total_cad_dur > 0 else None
        if avg_pw is not None or avg_cad is not None:
            result[aid] = (avg_pw, avg_cad)

    return result


def _query_all_max_power_from_gps() -> dict[str, float]:
    """
    Return {activity_id: max_power_watts} via a server-side MAX() aggregate on
    ActivityGPS.  Returns one value per activity — no raw samples transferred.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["_field"] == "Power")
              |> group(columns: ["ActivityID"])
              |> max()
            '''
            raw = _v2_query(q)
            return {
                str(r["ActivityID"]): float(r["_value"])
                for r in raw
                if r.get("ActivityID") and r.get("_value") is not None
            }
        else:
            q = (
                f'SELECT MAX("Power") FROM "{MEASUREMENT_ACTIVITY_GPS}" '
                f'GROUP BY "ActivityID"'
            )
            result = _v1_client().query(q)
            mapping: dict[str, float] = {}
            for (_meas, tags), points in result.items():
                if not tags or "ActivityID" not in tags:
                    continue
                aid = str(tags["ActivityID"])
                for point in points:
                    val = safe_float(point.get("max"))
                    if val is not None:
                        mapping[aid] = val
            return mapping
    except Exception as exc:
        logger.debug("ActivityGPS max power query failed (non-fatal): %s", exc)
        return {}


def query_latest_training_status(limit: int = 1) -> dict | list[dict] | None:
    """
    Return the most recent TrainingStatus row(s), or None if unavailable.
    When limit=1 (default) returns a single dict.  When limit>1 returns a
    list (newest first) of up to `limit` rows.
    Non-fatal: missing measurement, empty result, or any DB error all return None.
    """
    limit = max(1, min(int(limit), 365))
    q = f'SELECT * FROM "{MEASUREMENT_TRAINING_STATUS}" ORDER BY time DESC LIMIT {limit}'
    try:
        rows = _v1_query(q)
    except Exception as exc:
        logger.debug("TrainingStatus query failed (non-fatal): %s", exc)
        return None
    if not rows:
        return None
    normalised = [_normalise_training_status(r) for r in rows]
    return normalised[0] if limit == 1 else normalised


def query_latest_training_readiness() -> dict | None:
    """
    Return the most recent TrainingReadiness row, or None if unavailable.
    Non-fatal: missing measurement, empty result, or any DB error all return None.
    """
    q = f'SELECT * FROM "{MEASUREMENT_TRAINING_READINESS}" ORDER BY time DESC LIMIT 1'
    try:
        rows = _v1_query(q)
    except Exception as exc:
        logger.debug("TrainingReadiness query failed (non-fatal): %s", exc)
        return None
    if not rows:
        return None
    return _normalise_training_readiness(rows[0])


# ---------------------------------------------------------------------------
# New query functions for coaching blind-spot tools
# ---------------------------------------------------------------------------

def query_sleep_intraday_aggregated(days: int) -> list[dict]:
    """Return per-day MIN/MAX/MEAN aggregates of SleepIntraday physiology.

    Returns [] silently if measurement doesn't exist.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -{days}d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_SLEEP_INTRADAY}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> window(every: 1d)
            '''
            raw = _v2_query(q)
            # v2 returns raw rows; aggregate in Python for now
            return _aggregate_sleep_intraday_by_day(raw)
        else:
            q = (
                f'SELECT '
                f'MIN("{FIELD_SLEEP_HR}") AS min_hr, MAX("{FIELD_SLEEP_HR}") AS max_hr, MEAN("{FIELD_SLEEP_HR}") AS mean_hr, '
                f'MIN("{FIELD_SLEEP_HRV}") AS min_hrv, MAX("{FIELD_SLEEP_HRV}") AS max_hrv, MEAN("{FIELD_SLEEP_HRV}") AS mean_hrv, '
                f'MIN("{FIELD_SLEEP_RESPIRATION}") AS min_resp, MAX("{FIELD_SLEEP_RESPIRATION}") AS max_resp, MEAN("{FIELD_SLEEP_RESPIRATION}") AS mean_resp, '
                f'MIN("{FIELD_SLEEP_SPO2}") AS min_spo2, MAX("{FIELD_SLEEP_SPO2}") AS max_spo2, MEAN("{FIELD_SLEEP_SPO2}") AS mean_spo2, '
                f'MEAN("{FIELD_SLEEP_STRESS}") AS mean_stress, '
                f'FIRST("{FIELD_SLEEP_BODY_BATTERY}") AS bb_first, LAST("{FIELD_SLEEP_BODY_BATTERY}") AS bb_last, '
                f'MIN("{FIELD_SLEEP_BODY_BATTERY}") AS bb_min, MAX("{FIELD_SLEEP_BODY_BATTERY}") AS bb_max, '
                f'MEAN("{FIELD_SLEEP_RESTLESS}") AS mean_restless, '
                f'COUNT("{FIELD_SLEEP_HR}") AS epoch_count '
                f'FROM "{MEASUREMENT_SLEEP_INTRADAY}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            raw = _v1_query(q)
            return [_normalise_sleep_physiology(r) for r in raw if r.get("epoch_count")]
    except Exception as exc:
        logger.debug("SleepIntraday aggregation failed (non-fatal): %s", exc)
        return []


def _aggregate_sleep_intraday_by_day(raw: list[dict]) -> list[dict]:
    """Aggregate raw SleepIntraday rows by calendar day (v2 fallback)."""
    from collections import defaultdict

    by_day: dict[str, list[dict]] = defaultdict(list)
    for row in raw:
        ts = row.get("_time") or row.get("time")
        if not ts:
            continue
        day_str = _utc_to_local_date(ts)
        if not day_str:
            continue
        by_day[day_str].append(row)

    results = []
    for day_str in sorted(by_day.keys(), reverse=True):
        rows = by_day[day_str]
        hrs = [safe_float(r.get(FIELD_SLEEP_HR)) for r in rows]
        hrs = [h for h in hrs if h is not None]
        hrvs = [safe_float(r.get(FIELD_SLEEP_HRV)) for r in rows]
        hrvs = [h for h in hrvs if h is not None]
        resps = [safe_float(r.get(FIELD_SLEEP_RESPIRATION)) for r in rows]
        resps = [r for r in resps if r is not None]
        spo2s = [safe_float(r.get(FIELD_SLEEP_SPO2)) for r in rows]
        spo2s = [s for s in spo2s if s is not None]
        stresses = [safe_float(r.get(FIELD_SLEEP_STRESS)) for r in rows]
        stresses = [s for s in stresses if s is not None]
        bbs = [safe_float(r.get(FIELD_SLEEP_BODY_BATTERY)) for r in rows]
        bbs = [b for b in bbs if b is not None]
        restless = [safe_float(r.get(FIELD_SLEEP_RESTLESS)) for r in rows]
        restless = [r for r in restless if r is not None]

        if not hrs:
            continue

        results.append({
            "date": day_str,
            "heart_rate": {"min": min(hrs), "max": max(hrs), "mean": round(sum(hrs) / len(hrs), 1)},
            "hrv": {"min": min(hrvs), "max": max(hrvs), "mean": round(sum(hrvs) / len(hrvs), 1)} if hrvs else None,
            "respiration": {"min": round(min(resps), 1), "max": round(max(resps), 1), "mean": round(sum(resps) / len(resps), 1)} if resps else None,
            "spo2": {"min": min(spo2s), "max": max(spo2s), "mean": round(sum(spo2s) / len(spo2s), 1)} if spo2s else None,
            "stress": {"mean": round(sum(stresses) / len(stresses), 1)} if stresses else None,
            "body_battery": {"first": bbs[0], "last": bbs[-1], "min": min(bbs), "max": max(bbs)} if bbs else None,
            "restlessness": {"mean": round(sum(restless) / len(restless), 1)} if restless else None,
            "epoch_count": len(hrs),
        })
    return results


def _normalise_sleep_physiology(row: dict) -> dict:
    """Map aggregated SleepIntraday row (from GROUP BY time(1d)) to canonical dict."""
    ts = row.get("time") or row.get("_time")
    date_str = _utc_to_local_date(ts)

    return {
        "date": date_str,
        "heart_rate": {
            "min": safe_float(row.get("min_hr")),
            "max": safe_float(row.get("max_hr")),
            "mean": round(safe_float(row.get("mean_hr")) or 0, 1) or None,
        },
        "hrv": {
            "min": safe_float(row.get("min_hrv")),
            "max": safe_float(row.get("max_hrv")),
            "mean": round(safe_float(row.get("mean_hrv")) or 0, 1) or None,
        },
        "respiration": {
            "min": round(safe_float(row.get("min_resp")) or 0, 1) or None,
            "max": round(safe_float(row.get("max_resp")) or 0, 1) or None,
            "mean": round(safe_float(row.get("mean_resp")) or 0, 1) or None,
        },
        "spo2": {
            "min": safe_float(row.get("min_spo2")),
            "max": safe_float(row.get("max_spo2")),
            "mean": round(safe_float(row.get("mean_spo2")) or 0, 1) or None,
        },
        "stress": {"mean": round(safe_float(row.get("mean_stress")) or 0, 1) or None},
        "body_battery": {
            "first": safe_int(row.get("bb_first")),
            "last": safe_int(row.get("bb_last")),
            "min": safe_int(row.get("bb_min")),
            "max": safe_int(row.get("bb_max")),
        },
        "restlessness": {"mean": round(safe_float(row.get("mean_restless")) or 0, 1) or None},
        "epoch_count": safe_int(row.get("epoch_count")),
    }


def query_fitness_age_weekly(weeks: int) -> list[dict]:
    """Return weekly-sampled fitness age values."""
    days = weeks * 7
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -{days}d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_FITNESS_AGE}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> sort(columns: ["_time"], desc: true)
            '''
            raw = _v2_query(q)
        else:
            q = (
                f'SELECT '
                f'LAST("{FIELD_FITNESS_AGE}") AS fitness_age, '
                f'LAST("{FIELD_CHRONOLOGICAL_AGE}") AS chrono_age, '
                f'LAST("{FIELD_ACHIEVABLE_FITNESS_AGE}") AS achievable_age '
                f'FROM "{MEASUREMENT_FITNESS_AGE}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            raw = _v1_query(q)
        return raw
    except Exception as exc:
        logger.debug("FitnessAge query failed (non-fatal): %s", exc)
        return []


def query_activity_load_history(days: int, sport_type: str | None, limit: int) -> list[dict]:
    """Return activity rows with training-load fields from ActivitySummary.

    Uses the same normalise_activity() as other activity tools so the load
    fields (training_load, aerobic_training_effect, anaerobic_training_effect)
    are included automatically.
    """
    return _activities(days, sport_type, limit)


# ---------------------------------------------------------------------------
# Power-meter query functions
# ---------------------------------------------------------------------------

def query_activity_gps_power_raw(activity_id: int) -> list[int]:
    """
    Return ordered list of per-second Power readings (watts) for one activity.

    Deduplicates by timestamp to handle multi-device writes (Edge + Forerunner).
    Returns [] silently if ActivityGPS has no data for this activity.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Power")
              |> sort(columns: ["_time"], desc: false)
            '''
            rows = _v2_query(q)
            # deduplicate by _time, keep first occurrence
            seen: set = set()
            out: list[int] = []
            for r in rows:
                ts = r.get("_time")
                if ts not in seen:
                    seen.add(ts)
                    val = safe_int(r.get("_value"))
                    if val is not None:
                        out.append(val)
            return out
        else:
            q = (
                f'SELECT "Power" FROM "{MEASUREMENT_ACTIVITY_GPS}" '
                f"WHERE \"ActivityID\" = '{activity_id}' "
                f"ORDER BY time ASC"
            )
            rows = _v1_query(q)
            # deduplicate by timestamp
            seen_ts: set = set()
            out2: list[int] = []
            for r in rows:
                ts = r.get("time")
                if ts not in seen_ts:
                    seen_ts.add(ts)
                    val = safe_int(r.get("Power"))
                    if val is not None:
                        out2.append(val)
            return out2
    except Exception as exc:
        logger.debug("ActivityGPS power raw query failed (non-fatal): %s", exc)
        return []


def query_activity_gps_stats(activity_id: int) -> dict:
    """
    Return aggregated power stats for a single activity from ActivityGPS.

    Runs two server-side aggregate queries (overall + pedaling-only) — no raw
    samples transferred.  Returns {} silently on any failure so the detail
    tool degrades gracefully for activities without power data.

    Returns keys: max_power, avg_power_total, avg_power_pedaling,
    total_work_kj, data_points.
    """
    try:
        if INFLUXDB_VERSION == 2:
            # Overall stats
            q_all = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Power" or r["_field"] == "Accumulated_Power")
              |> group(columns: ["_field"])
              |> reduce(fn: (r, accumulator) => ({{
                  max: (if r._value > accumulator.max then r._value else accumulator.max),
                  sum: accumulator.sum + r._value,
                  count: accumulator.count + 1,
              }}), identity: {{max: 0, sum: 0.0, count: 0}})
            '''
            # For v2 fall back to separate queries to keep it simple
            q_max = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Power")
              |> max()
            '''
            q_mean = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Power")
              |> mean()
            '''
            q_pedal = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Power" and r["_value"] > 0)
              |> mean()
            '''
            q_accum = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Accumulated_Power")
              |> max()
            '''
            q_count = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> filter(fn: (r) => r["_field"] == "Power")
              |> count()
            '''
            max_rows = _v2_query(q_max)
            mean_rows = _v2_query(q_mean)
            pedal_rows = _v2_query(q_pedal)
            accum_rows = _v2_query(q_accum)
            count_rows = _v2_query(q_count)

            max_p = safe_int(max_rows[0].get("_value")) if max_rows else None
            avg_total = safe_float(mean_rows[0].get("_value")) if mean_rows else None
            avg_pedal = safe_float(pedal_rows[0].get("_value")) if pedal_rows else None
            accum_j = safe_float(accum_rows[0].get("_value")) if accum_rows else None
            n = safe_int(count_rows[0].get("_value")) if count_rows else None
        else:
            # InfluxQL: two queries
            q_all = (
                f'SELECT MAX("Power") AS max_p, MEAN("Power") AS avg_p, '
                f'COUNT("Power") AS n, MAX("Accumulated_Power") AS max_accum '
                f'FROM "{MEASUREMENT_ACTIVITY_GPS}" '
                f"WHERE \"ActivityID\" = '{activity_id}'"
            )
            q_pedal = (
                f'SELECT MEAN("Power") AS avg_pedal '
                f'FROM "{MEASUREMENT_ACTIVITY_GPS}" '
                f"WHERE \"ActivityID\" = '{activity_id}' AND \"Power\" > 0"
            )
            all_rows = _v1_query(q_all)
            pedal_rows = _v1_query(q_pedal)

            if not all_rows:
                return {}
            row = all_rows[0]
            max_p = safe_int(row.get("max_p"))
            avg_total = safe_float(row.get("avg_p"))
            accum_j = safe_float(row.get("max_accum"))
            n = safe_int(row.get("n"))
            avg_pedal = safe_float(pedal_rows[0].get("avg_pedal")) if pedal_rows else None

        if max_p is None and avg_total is None:
            return {}

        return {
            "max_power": max_p,
            "avg_power_total": round(avg_total, 1) if avg_total is not None else None,
            "avg_power_pedaling": round(avg_pedal, 1) if avg_pedal is not None else None,
            "total_work_kj": round(accum_j / 1000.0, 1) if accum_j else None,
            "data_points": n,
        }
    except Exception as exc:
        logger.debug("ActivityGPS stats query failed (non-fatal): %s", exc)
        return {}


def query_power_history_bulk(days: int) -> dict[str, float]:
    """
    Return {activity_id: total_work_kj} for all activities in the last *days*
    days that have GPS accumulated-power data.

    Uses a server-side MAX(Accumulated_Power) GROUP BY ActivityID — no per-
    activity round-trips.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -{days}d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["_field"] == "Accumulated_Power")
              |> group(columns: ["ActivityID"])
              |> max()
            '''
            raw = _v2_query(q)
            return {
                str(r["ActivityID"]): round(float(r["_value"]) / 1000.0, 1)
                for r in raw
                if r.get("ActivityID") and r.get("_value") is not None
            }
        else:
            q = (
                f'SELECT MAX("Accumulated_Power") FROM "{MEASUREMENT_ACTIVITY_GPS}" '
                f'WHERE time >= now() - {days}d '
                f'GROUP BY "ActivityID"'
            )
            result = _v1_client().query(q)
            mapping: dict[str, float] = {}
            for (_meas, tags), points in result.items():
                if not tags or "ActivityID" not in tags:
                    continue
                aid = str(tags["ActivityID"])
                for point in points:
                    val = safe_float(point.get("max"))
                    if val is not None:
                        mapping[aid] = round(val / 1000.0, 1)
            return mapping
    except Exception as exc:
        logger.debug("Power history bulk query failed (non-fatal): %s", exc)
        return {}


# ---------------------------------------------------------------------------
# Cycling dynamics query
# ---------------------------------------------------------------------------

def _ftp_from_rows(rows: list[dict]) -> float | None:
    """FTP implied by the newest row with both Normalized Power and IF."""
    for row in reversed(rows):
        np_w = safe_float(row.get("normalized_power"))
        intensity = safe_float(row.get("intensity_factor"))
        if np_w and intensity:
            return float(round(np_w / intensity))
    return None


def query_activity_ftp(activity_id: int) -> float | None:
    """FTP the Garmin device applied to this ride (Normalized Power / IF)."""
    try:
        return _ftp_from_rows(query_rows(MEASUREMENT_CYCLING_DYNAMICS, activity_id=activity_id))
    except ConnectionError:
        return None


def query_latest_ftp() -> float | None:
    """FTP implied by the newest CyclingDynamics row in the last 180 days."""
    try:
        return _ftp_from_rows(
            query_rows(MEASUREMENT_CYCLING_DYNAMICS, start=datetime.now(timezone.utc) - timedelta(days=180))
        )
    except ConnectionError:
        return None


def query_rows(
    measurement: str,
    start: datetime | None = None,
    end: datetime | None = None,
    activity_id: int | None = None,
) -> list[dict]:
    """Raw rows of *measurement*, oldest first, each with an ISO "time" key.

    `start` / `end` are aware datetimes (end exclusive).  Rows from several
    devices are returned as they are; see utils.merge_by_time.
    Raises ConnectionError on query failure, returns [] when there is no data.
    """
    if activity_id is not None and not str(activity_id).isdigit():
        return []

    def _iso(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        if INFLUXDB_VERSION == 2:
            span = f"start: {_iso(start) if start else '-3650d'}"
            if end:
                span += f", stop: {_iso(end)}"
            tag = f'|> filter(fn: (r) => r["ActivityID"] == "{activity_id}")' if activity_id else ""
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range({span})
              |> filter(fn: (r) => r["_measurement"] == "{measurement}")
              {tag}
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
              |> group()
              |> sort(columns: ["_time"], desc: false)
            '''
            rows = _v2_query(q)
            for r in rows:
                r["time"] = r["_time"].isoformat()
            return rows
        clauses = []
        if start:
            clauses.append(f"time >= '{_iso(start)}'")
        if end:
            clauses.append(f"time < '{_iso(end)}'")
        if activity_id:
            clauses.append(f"\"ActivityID\" = '{activity_id}'")
        where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
        return _v1_query(f'SELECT * FROM "{measurement}" {where}ORDER BY time ASC')
    except Exception as exc:
        raise ConnectionError(str(exc)) from exc


def query_latest_row(measurement: str) -> dict | None:
    """Newest row of *measurement* with an ISO "time" key, or None.

    Raises ConnectionError on query failure.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{measurement}")
              |> last()
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
            '''
            rows = _v2_query(q)
            if not rows:
                return None
            row = max(rows, key=lambda r: r["_time"])
            row["time"] = row["_time"].isoformat()
            return row
        rows = _v1_query(f'SELECT * FROM "{measurement}" ORDER BY time DESC LIMIT 1')
        return rows[0] if rows else None
    except Exception as exc:
        raise ConnectionError(str(exc)) from exc


def query_latest_time(measurement: str) -> str | None:
    """ISO timestamp of the newest row in *measurement*, or None."""
    try:
        if INFLUXDB_VERSION == 2:
            # last() per series, then the newest in Python: merging tables
            # whose _value types differ (string vs number) would fail in Flux.
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{measurement}")
              |> last()
              |> keep(columns: ["_time"])
            '''
            rows = _v2_query(q)
            return max(r["_time"] for r in rows).isoformat() if rows else None
        row = query_latest_row(measurement)
        return row["time"] if row else None
    except Exception as exc:
        logger.debug("Latest-time query failed for %s (non-fatal): %s", measurement, exc)
        return None


_GPS_MEAN_FIELDS = ("HeartRate", "Speed", "Cadence", "Power", "Altitude", "Temperature")


def query_activity_gps_buckets(activity_id: int, points: int) -> tuple[str | None, list[dict]]:
    """Averages of one activity's ActivityGPS samples over about *points* equal time buckets.

    The bucketing runs inside InfluxDB, so at most ~points rows are returned
    however long the activity is.  Returns (first sample time, rows); each row
    has "time" (bucket start), the mean of every field in _GPS_MEAN_FIELDS and
    the bucket's max "Distance".  Raises ConnectionError on query failure.
    """
    if not str(activity_id).isdigit():
        return None, []
    try:
        if INFLUXDB_VERSION == 2:
            base = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_ACTIVITY_GPS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
            '''
            ends = _v2_query(base + '''
              |> filter(fn: (r) => r["_field"] == "DurationSeconds")
              |> group()
              |> reduce(fn: (r, accumulator) => ({first: if r._time < accumulator.first then r._time else accumulator.first,
                                                   last: if r._time > accumulator.last then r._time else accumulator.last}),
                        identity: {first: 2100-01-01T00:00:00Z, last: 1970-01-01T00:00:00Z})
            ''')
            if not ends:
                return None, []
            first, last = ends[0]["first"], ends[0]["last"]
            width = max(1, int((last - first).total_seconds() // points) + 1)
            fields = " or ".join(f'r["_field"] == "{f}"' for f in _GPS_MEAN_FIELDS)
            rows: dict = {}
            for flt, fn in ((fields, "mean"), ('r["_field"] == "Distance"', "max")):
                q = base + f'''
              |> filter(fn: (r) => {flt})
              |> group(columns: ["_field"])
              |> aggregateWindow(every: {width}s, fn: {fn}, timeSrc: "_start", createEmpty: false)
            '''
                for r in _v2_query(q):
                    rows.setdefault(r["_time"], {"time": r["_time"].isoformat()})[r["_field"]] = r["_value"]
            return first.isoformat(), [rows[t] for t in sorted(rows)]

        where = f"WHERE \"ActivityID\" = '{activity_id}'"
        first = _v1_query(f'SELECT "DurationSeconds" FROM "{MEASUREMENT_ACTIVITY_GPS}" {where} ORDER BY time ASC LIMIT 1')
        last = _v1_query(f'SELECT "DurationSeconds" FROM "{MEASUREMENT_ACTIVITY_GPS}" {where} ORDER BY time DESC LIMIT 1')
        if not first:
            return None, []
        start = datetime.fromisoformat(first[0]["time"].replace("Z", "+00:00"))
        end = datetime.fromisoformat(last[0]["time"].replace("Z", "+00:00"))
        width = max(1, int((end - start).total_seconds() // points) + 1)
        means = ", ".join(f'MEAN("{f}") AS "{f}"' for f in _GPS_MEAN_FIELDS)
        rows = _v1_query(
            f'SELECT {means}, MAX("Distance") AS "Distance" FROM "{MEASUREMENT_ACTIVITY_GPS}" '
            f"{where} AND time >= '{first[0]['time']}' AND time <= '{last[0]['time']}' "
            f"GROUP BY time({width}s, {int(start.timestamp()) % width}s) fill(none)"
        )
        return first[0]["time"], rows
    except Exception as exc:
        raise ConnectionError(str(exc)) from exc


def query_cycling_dynamics(activity_id: int) -> dict:
    """
    Return cycling dynamics for one activity from the CyclingDynamics measurement.

    Written by the garmin-grafana CyclingDynamics patch — requires a
    compatible Garmin power meter (Rally, Vector, or similar).

    Returns the first (deduplicated) row dict, or {} if no data.
    Silently returns {} on any connection / query error.
    """
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: -3650d)
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_CYCLING_DYNAMICS}")
              |> filter(fn: (r) => r["ActivityID"] == "{activity_id}")
              |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
            '''
            rows = _dedup_rows(_v2_query(q))
        else:
            q = (
                f'SELECT * FROM "{MEASUREMENT_CYCLING_DYNAMICS}" '
                f"WHERE \"ActivityID\" = '{activity_id}'"
            )
            rows = _dedup_rows(_v1_query(q))
        return rows[0] if rows else {}
    except Exception as exc:
        logger.warning("query_cycling_dynamics failed: %s", exc)
        return {}


def query_lactate_threshold(weeks: int) -> list[dict]:
    """
    Return weekly-sampled lactate threshold HR from the LactateThreshold
    measurement.  Returns [] silently on any error or if the measurement
    doesn't exist.
    """
    days = weeks * 7
    try:
        if INFLUXDB_VERSION == 2:
            q = f'''
            {_FLUX_LOCATION}from(bucket: "{INFLUXDB_DATABASE}")
              |> range(start: {_flux_week_start(days)})
              |> filter(fn: (r) => r["_measurement"] == "{MEASUREMENT_LACTATE_THRESHOLD}")
              |> filter(fn: (r) => r["_field"] == "{FIELD_LACTATE_THRESHOLD_HR_RUNNING}")
              |> aggregateWindow(every: 1w, offset: 4d, timeSrc: "_start", fn: last, createEmpty: false)
            '''
            return _v2_query(q)
        else:
            q = (
                f'SELECT LAST("{FIELD_LACTATE_THRESHOLD_HR_RUNNING}") AS hr_threshold '
                f'FROM "{MEASUREMENT_LACTATE_THRESHOLD}" '
                f'WHERE time >= now() - {days}d '
                f"GROUP BY time(1w, 4d) fill(none) tz('{_QUERY_TZ_NAME}')"
            )
            return _v1_query(q)
    except Exception as exc:
        logger.debug("query_lactate_threshold failed (non-fatal): %s", exc)
        return []

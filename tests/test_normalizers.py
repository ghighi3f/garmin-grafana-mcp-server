"""
Unit tests for influx.py normalizer functions and utils.py helpers.

These tests are fully offline — they use static dicts mimicking raw InfluxDB
rows and never create a database connection.
"""

import asyncio
import datetime
import pytest

import influx
from influx import (
    normalise_activity,
    normalise_daily_stats,
    normalise_sleep,
    normalise_lap,
    PACE_SPORTS,
    sanitize_sport_type,
)
from utils import pick, safe_float, safe_int, iso_week_label, week_start_from_label
from tools.stress import (
    _aggregate_stress_intraday,
    _aggregate_body_battery_intraday,
    _synthesize_today_row,
)
from tools.records import _compute_records
from utils import is_pace_sport, merge_by_time, sport_matches
from tools.compare import build_comparison
from tools.cycling_dynamics import build_cycling_history
from tools.device import build_gear
from tools.intraday import bucket_by_hour
from tools.lactate import get_lactate_threshold_trend
from tools.power import get_power_zones
from tools.sleep_physiology import build_stage_timeline
from tools.strength import build_sessions
from tools.timeseries import format_buckets


# ===================================================================
# utils.py helpers
# ===================================================================

class TestPick:
    def test_returns_first_present_key(self):
        row = {"a": 1, "b": 2, "c": 3}
        assert pick(row, "x", "b", "c") == 2

    def test_returns_none_when_no_match(self):
        assert pick({"a": 1}, "x", "y") is None

    def test_skips_none_values(self):
        row = {"a": None, "b": 42}
        assert pick(row, "a", "b") == 42

    def test_returns_zero(self):
        """0 is a valid value, not None — pick() should return it."""
        row = {"a": 0, "b": 99}
        assert pick(row, "a", "b") == 0

    def test_empty_row(self):
        assert pick({}, "a") is None


class TestSafeFloat:
    def test_normal(self):
        assert safe_float("3.14") == 3.14

    def test_int_input(self):
        assert safe_float(42) == 42.0

    def test_none(self):
        assert safe_float(None) is None

    def test_garbage_string(self):
        assert safe_float("not-a-number") is None

    def test_default(self):
        assert safe_float(None, default=-1) == -1


class TestSafeInt:
    def test_normal(self):
        assert safe_int("42") == 42

    def test_float_input(self):
        assert safe_int(3.9) == 3

    def test_none(self):
        assert safe_int(None) is None

    def test_garbage(self):
        assert safe_int("abc") is None


class TestIsoWeekLabel:
    def test_string_timestamp(self):
        label = iso_week_label("2024-01-15T12:00:00Z")
        assert label == "2024-W03"

    def test_datetime_object(self):
        dt = datetime.datetime(2024, 1, 1, 0, 0, 0)
        label = iso_week_label(dt)
        assert label == "2024-W01"

    def test_none(self):
        assert iso_week_label(None) is None


class TestWeekStartFromLabel:
    def test_normal(self):
        assert week_start_from_label("2024-W03") == "2024-01-15"

    def test_garbage(self):
        # Should return the input string unchanged on parse failure
        assert week_start_from_label("not-a-week") == "not-a-week"


# ===================================================================
# normalise_activity
# ===================================================================

class TestNormaliseActivity:
    """Tests for normalise_activity() — the core activity row mapper."""

    # -- A realistic garmin-grafana row (camelCase, metres, seconds) --------
    FULL_ROW = {
        "time": "2024-06-15T08:30:00Z",
        "Activity_ID": "123456",
        "activityType": "Running",
        "distance": 10500.0,            # metres
        "elapsedDuration": 3120.0,       # seconds (52 min)
        "averageHR": 155.0,
        "maxHR": 178.0,
        "calories": 620,
        "totalAscent": 85.3,
        "averageCadence": 88.5,
        "averageSpeed": 3.37,            # m/s  → ~12.1 km/h
        "hrTimeInZone_1": 600.0,         # 10 min
        "hrTimeInZone_2": 720.0,         # 12 min
        "hrTimeInZone_3": 900.0,         # 15 min
        "hrTimeInZone_4": 480.0,         # 8 min
        "hrTimeInZone_5": 300.0,         # 5 min (total 50 min)
    }

    def test_full_row_basic_fields(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["activity_id"] == 123456
        assert result["sport_type"] == "running"
        assert result["timestamp"] == "2024-06-15T08:30:00Z"

    def test_distance_converted_from_metres(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["distance_km"] == 10.5

    def test_duration_converted_from_seconds(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["duration_minutes"] == 52.0

    def test_heart_rate(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["avg_hr"] == 155.0
        assert result["max_hr"] == 178.0

    def test_elevation(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["elevation_gain_m"] == 85.3

    def test_cadence(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["avg_cadence"] == 88.5

    def test_calories(self):
        result = normalise_activity(self.FULL_ROW)
        assert result["calories"] == 620

    def test_pace_for_running(self):
        """Running activities should have pace, not speed."""
        result = normalise_activity(self.FULL_ROW)
        assert result["avg_pace_min_per_km"] is not None
        assert result["avg_speed_kmh"] is None

    def test_speed_for_cycling(self):
        """Cycling activities should have speed, not pace."""
        row = {**self.FULL_ROW, "activityType": "Cycling", "averageSpeed": 8.33}  # ~30 km/h
        result = normalise_activity(row)
        assert result["avg_speed_kmh"] is not None
        assert result["avg_pace_min_per_km"] is None

    def test_hr_zones_present(self):
        result = normalise_activity(self.FULL_ROW)
        zones = result["hr_zones"]
        assert zones is not None
        assert zones["zone_1_minutes"] == 10.0
        assert zones["zone_3_minutes"] == 15.0

    def test_hr_zone_percentages_sum_to_100(self):
        result = normalise_activity(self.FULL_ROW)
        zones = result["hr_zones"]
        total_pct = sum(
            zones[f"zone_{i}_pct"]
            for i in range(1, 6)
            if zones.get(f"zone_{i}_pct") is not None
        )
        assert abs(total_pct - 100.0) < 0.5

    # -- Edge cases ---------------------------------------------------------

    def test_empty_row(self):
        """An empty dict should return a valid structure with all-None values."""
        result = normalise_activity({})
        assert result["sport_type"] == "unknown"
        assert result["distance_km"] is None
        assert result["duration_minutes"] is None
        assert result["hr_zones"] is None

    def test_sentinel_row_produces_no_activity(self):
        """Sentinel rows written by garmin-grafana have activityType='No Activity'."""
        row = {"activityType": "No Activity", "time": "2024-01-01T00:00:00Z"}
        result = normalise_activity(row)
        assert result["sport_type"] == "no activity"

    def test_missing_hr_zones_yields_none(self):
        """If no zone data exists, hr_zones should be None, not empty."""
        row = {"activityType": "Running", "distance": 5000}
        result = normalise_activity(row)
        assert result["hr_zones"] is None

    def test_zero_zone_times(self):
        """All zone seconds = 0.0 → total is 0 → hr_zones should be None."""
        row = {
            "activityType": "Running",
            "hrTimeInZone_1": 0.0,
            "hrTimeInZone_2": 0.0,
            "hrTimeInZone_3": 0.0,
            "hrTimeInZone_4": 0.0,
            "hrTimeInZone_5": 0.0,
        }
        result = normalise_activity(row)
        assert result["hr_zones"] is None

    def test_small_distance_always_converted_from_metres(self):
        """Short distances (< 500 m) are still divided by 1000."""
        row = {"distance": 230.28, "activityType": "Cycling"}
        result = normalise_activity(row)
        assert result["distance_km"] == 0.23

    def test_short_duration_always_converted_from_seconds(self):
        """Short durations (< 300 s) are still divided by 60."""
        row = {"elapsedDuration": 120.0, "activityType": "Running"}
        result = normalise_activity(row)
        assert result["duration_minutes"] == 2.0

    def test_snake_case_field_variants(self):
        """normalise_activity handles snake_case alternatives too."""
        row = {
            "activity_type": "Running",
            "total_distance": 8000.0,
            "elapsed_duration": 2400.0,
            "average_heart_rate": 150.0,
        }
        result = normalise_activity(row)
        assert result["sport_type"] == "running"
        assert result["distance_km"] == 8.0
        assert result["avg_hr"] == 150.0

    def test_datetime_timestamp(self):
        """datetime objects should be serialised via .isoformat()."""
        row = {"time": datetime.datetime(2024, 3, 1, 10, 0, 0), "activityType": "Run"}
        result = normalise_activity(row)
        assert result["timestamp"] == "2024-03-01T10:00:00"

    def test_activity_id_variants(self):
        """Should pick activity ID from multiple possible field names."""
        for key in ("Activity_ID", "ActivityID", "activity_id", "activityId"):
            row = {key: "999"}
            result = normalise_activity(row)
            assert result["activity_id"] == 999, f"Failed for key: {key}"


# ===================================================================
# normalise_daily_stats
# ===================================================================

class TestNormaliseDailyStats:
    FULL_ROW = {
        "time": "2024-06-15T00:00:00Z",
        "restingHeartRate": 52.0,
        "bodyBatteryAtWakeTime": 78,
        "bodyBatteryHighestValue": 95,
        "bodyBatteryLowestValue": 12,
        "bodyBatteryDrainedValue": 83,
        "bodyBatteryChargedValue": 66,
        "totalSteps": 9845,
        "totalDistanceMeters": 7500.0,
        "activeKilocalories": 450,
        "moderateIntensityMinutes": 30.0,
        "vigorousIntensityMinutes": 15.0,
        "highStressDuration": 3600.0,       # 1 hour
        "mediumStressDuration": 7200.0,     # 2 hours
        "lowStressDuration": 10800.0,       # 3 hours
        "restStressDuration": 14400.0,      # 4 hours
        "averageSpo2": 97.0,
        "lowestSpo2": 92.0,
        "maxHeartRate": 120.0,
        "minHeartRate": 48.0,
        "floorsAscended": 8.0,
    }

    def test_basic_fields(self):
        result = normalise_daily_stats(self.FULL_ROW)
        assert result["date"] == "2024-06-15"
        assert result["resting_hr"] == 52.0
        assert result["total_steps"] == 9845
        assert result["active_calories"] == 450

    def test_distance_converted(self):
        result = normalise_daily_stats(self.FULL_ROW)
        assert result["total_distance_km"] == 7.5

    def test_stress_converted_to_minutes(self):
        result = normalise_daily_stats(self.FULL_ROW)
        assert result["stress_high_min"] == 60.0
        assert result["stress_medium_min"] == 120.0

    def test_body_battery(self):
        result = normalise_daily_stats(self.FULL_ROW)
        assert result["body_battery_at_wake"] == 78
        assert result["body_battery_high"] == 95
        assert result["body_battery_low"] == 12

    def test_empty_row(self):
        result = normalise_daily_stats({})
        assert result["date"] is None
        assert result["resting_hr"] is None
        assert result["total_steps"] is None

    def test_snake_case_variants(self):
        row = {
            "time": "2024-01-01T00:00:00Z",
            "resting_heart_rate": 55.0,
            "total_steps": 5000,
        }
        result = normalise_daily_stats(row)
        assert result["resting_hr"] == 55.0
        assert result["total_steps"] == 5000


# ===================================================================
# normalise_sleep
# ===================================================================

class TestNormaliseSleep:
    FULL_ROW = {
        "time": "2024-06-15T07:00:00Z",
        "sleepScore": 82,
        "sleepTimeSeconds": 27000.0,        # 7.5 hours
        "deepSleepSeconds": 5400.0,         # 1.5 hours
        "lightSleepSeconds": 14400.0,       # 4.0 hours
        "remSleepSeconds": 5400.0,          # 1.5 hours
        "awakeSleepSeconds": 1800.0,        # 0.5 hours
        "awakeCount": 3,
        "avgOvernightHrv": 45.0,
        "avgSleepStress": 18.0,
        "bodyBatteryChange": 55,
        "restingHeartRate": 50.0,
        "averageSpO2Value": 96.5,
        "lowestSpO2Value": 91.0,
        "averageRespirationValue": 15.0,
        "restlessMomentsCount": 7,
    }

    def test_basic_fields(self):
        result = normalise_sleep(self.FULL_ROW)
        assert result["date"] == "2024-06-15"
        assert result["sleep_score"] == 82
        assert result["awake_count"] == 3

    def test_seconds_to_hours_conversion(self):
        result = normalise_sleep(self.FULL_ROW)
        assert result["total_sleep_hours"] == 7.5
        assert result["deep_sleep_hours"] == 1.5
        assert result["rem_sleep_hours"] == 1.5
        assert result["awake_hours"] == 0.5

    def test_hrv_and_stress(self):
        result = normalise_sleep(self.FULL_ROW)
        assert result["avg_overnight_hrv"] == 45.0
        assert result["avg_sleep_stress"] == 18.0

    def test_empty_row(self):
        result = normalise_sleep({})
        assert result["date"] is None
        assert result["sleep_score"] is None
        assert result["total_sleep_hours"] is None


# ===================================================================
# normalise_lap
# ===================================================================

class TestNormaliseLap:
    RUNNING_LAP = {
        "Index": 1,
        "Distance": 1000.0,        # metres
        "Elapsed_Time": 300.0,      # seconds (5 min)
        "Avg_HR": 160.0,
        "Max_HR": 175.0,
        "Avg_Speed": 3.33,          # m/s  → ~12 km/h
        "Max_Speed": 4.17,          # m/s  → ~15 km/h
        "Calories": 95,
        "Avg_Cadence": 90.0,
        "Avg_Power": None,
        "Avg_Temperature": 22.0,
    }

    def test_running_lap_basic(self):
        result = normalise_lap(self.RUNNING_LAP, sport="running")
        assert result["index"] == 1
        assert result["distance_km"] == 1.0
        assert result["elapsed_time_minutes"] == 5.0

    def test_running_lap_has_pace_not_speed(self):
        result = normalise_lap(self.RUNNING_LAP, sport="running")
        assert result["avg_pace_min_per_km"] is not None
        assert result["avg_speed_kmh"] is None
        assert result["max_speed_kmh"] is None

    def test_cycling_lap_has_speed_not_pace(self):
        result = normalise_lap(self.RUNNING_LAP, sport="cycling")
        assert result["avg_speed_kmh"] is not None
        assert result["avg_pace_min_per_km"] is None

    def test_empty_lap(self):
        result = normalise_lap({})
        assert result["index"] is None
        assert result["distance_km"] is None

    def test_snake_case_fields(self):
        row = {"index": 2, "distance": 2000.0, "avg_hr": 145.0}
        result = normalise_lap(row)
        assert result["index"] == 2
        assert result["avg_hr"] == 145.0


# ===================================================================
# Stress intraday aggregation helpers
# ===================================================================

class TestAggregateStressIntraday:
    """Tests for _aggregate_stress_intraday from tools/stress.py."""

    def test_all_buckets(self):
        rows = [
            {"stressLevel": 10},   # rest
            {"stressLevel": 40},   # low
            {"stressLevel": 60},   # medium
            {"stressLevel": 85},   # high
        ]
        result = _aggregate_stress_intraday(rows)
        assert result is not None
        assert result["rest_min"] == 3.0
        assert result["low_min"] == 3.0
        assert result["medium_min"] == 3.0
        assert result["high_min"] == 3.0

    def test_boundary_values(self):
        """Test exact boundary values between buckets."""
        rows = [
            {"stressLevel": 25},   # rest (upper bound)
            {"stressLevel": 26},   # low (lower bound)
            {"stressLevel": 50},   # low (upper bound)
            {"stressLevel": 51},   # medium (lower bound)
            {"stressLevel": 75},   # medium (upper bound)
            {"stressLevel": 76},   # high (lower bound)
            {"stressLevel": 100},  # high (upper bound)
        ]
        result = _aggregate_stress_intraday(rows)
        assert result["rest_min"] == 3.0      # 1 reading
        assert result["low_min"] == 6.0       # 2 readings
        assert result["medium_min"] == 6.0    # 2 readings
        assert result["high_min"] == 6.0      # 2 readings

    def test_skips_negative_and_zero(self):
        rows = [
            {"stressLevel": -1},
            {"stressLevel": 0},
            {"stressLevel": -2},
            {"stressLevel": 50},   # low
        ]
        result = _aggregate_stress_intraday(rows)
        assert result is not None
        assert result["low_min"] == 3.0
        assert result["rest_min"] == 0.0
        assert result["high_min"] == 0.0

    def test_empty_rows(self):
        assert _aggregate_stress_intraday([]) is None

    def test_all_unmeasured(self):
        rows = [{"stressLevel": -1}, {"stressLevel": 0}]
        assert _aggregate_stress_intraday(rows) is None

    def test_missing_field(self):
        rows = [{"other_field": 42}]
        assert _aggregate_stress_intraday(rows) is None


class TestAggregateBodyBatteryIntraday:
    """Tests for _aggregate_body_battery_intraday from tools/stress.py."""

    def test_high_low(self):
        rows = [
            {"BodyBatteryLevel": 80},
            {"BodyBatteryLevel": 65},
            {"BodyBatteryLevel": 50},
            {"BodyBatteryLevel": 55},
        ]
        result = _aggregate_body_battery_intraday(rows)
        assert result is not None
        assert result["high"] == 80
        assert result["low"] == 50
        assert result["at_wake"] is None

    def test_charged_drained(self):
        rows = [
            {"BodyBatteryLevel": 80},   # start
            {"BodyBatteryLevel": 65},   # -15 drained
            {"BodyBatteryLevel": 70},   # +5  charged
            {"BodyBatteryLevel": 50},   # -20 drained
        ]
        result = _aggregate_body_battery_intraday(rows)
        assert result["drained"] == 35   # 15 + 20
        assert result["charged"] == 5

    def test_only_draining(self):
        rows = [
            {"BodyBatteryLevel": 90},
            {"BodyBatteryLevel": 80},
            {"BodyBatteryLevel": 70},
        ]
        result = _aggregate_body_battery_intraday(rows)
        assert result["drained"] == 20
        assert result["charged"] is None

    def test_only_charging(self):
        rows = [
            {"BodyBatteryLevel": 50},
            {"BodyBatteryLevel": 60},
            {"BodyBatteryLevel": 70},
        ]
        result = _aggregate_body_battery_intraday(rows)
        assert result["charged"] == 20
        assert result["drained"] is None

    def test_empty_rows(self):
        assert _aggregate_body_battery_intraday([]) is None

    def test_zero_values_skipped(self):
        rows = [{"BodyBatteryLevel": 0}]
        assert _aggregate_body_battery_intraday(rows) is None

    def test_single_reading(self):
        rows = [{"BodyBatteryLevel": 75}]
        result = _aggregate_body_battery_intraday(rows)
        assert result["high"] == 75
        assert result["low"] == 75
        assert result["charged"] is None
        assert result["drained"] is None


class TestSynthesizeTodayRow:
    """Tests for _synthesize_today_row from tools/stress.py."""

    def test_no_data_returns_none(self):
        assert _synthesize_today_row("2026-03-20", [], []) is None

    def test_stress_only(self):
        stress = [{"stressLevel": 80}]
        result = _synthesize_today_row("2026-03-20", stress, [])
        assert result is not None
        assert result["date"] == "2026-03-20"
        assert result["stress_high_min"] == 3.0
        assert result["body_battery_high"] is None

    def test_body_battery_only(self):
        bb = [{"BodyBatteryLevel": 75}, {"BodyBatteryLevel": 60}]
        result = _synthesize_today_row("2026-03-20", [], bb)
        assert result is not None
        assert result["date"] == "2026-03-20"
        assert result["stress_high_min"] is None
        assert result["body_battery_high"] == 75
        assert result["body_battery_low"] == 60

    def test_both_sources(self):
        stress = [{"stressLevel": 30}, {"stressLevel": 80}]
        bb = [{"BodyBatteryLevel": 90}, {"BodyBatteryLevel": 70}]
        result = _synthesize_today_row("2026-03-20", stress, bb)
        assert result is not None
        assert result["stress_low_min"] == 3.0
        assert result["stress_high_min"] == 3.0
        assert result["body_battery_high"] == 90
        assert result["body_battery_at_wake"] is None


# ===================================================================
# PACE_SPORTS constant
# ===================================================================

class TestPaceSports:
    """Tests for the PACE_SPORTS constant and its integration."""

    def test_known_pace_sports(self):
        for sport in ("running", "run", "swimming", "swim", "walk",
                      "hiking", "trail_running", "trail running"):
            assert sport in PACE_SPORTS, f"{sport} should be in PACE_SPORTS"

    def test_known_speed_sports(self):
        for sport in ("cycling", "rowing", "kayaking"):
            assert sport not in PACE_SPORTS, f"{sport} should NOT be in PACE_SPORTS"

    def test_walk_gets_pace_not_speed(self):
        """Regression: walk previously got both pace AND speed."""
        row = {"activityType": "Walk", "averageSpeed": 1.39}  # ~5 km/h
        result = normalise_activity(row)
        assert result["avg_pace_min_per_km"] is not None
        assert result["avg_speed_kmh"] is None

    def test_hiking_gets_pace_not_speed(self):
        """Regression: hiking previously got both pace AND speed."""
        row = {"activityType": "Hiking", "averageSpeed": 1.11}  # ~4 km/h
        result = normalise_activity(row)
        assert result["avg_pace_min_per_km"] is not None
        assert result["avg_speed_kmh"] is None

    def test_trail_running_gets_pace(self):
        row = {"activityType": "Trail_Running", "averageSpeed": 2.78}  # ~10 km/h
        result = normalise_activity(row)
        assert result["avg_pace_min_per_km"] is not None
        assert result["avg_speed_kmh"] is None

    def test_cycling_gets_speed_not_pace(self):
        row = {"activityType": "Cycling", "averageSpeed": 8.33}  # ~30 km/h
        result = normalise_activity(row)
        assert result["avg_speed_kmh"] is not None
        assert result["avg_pace_min_per_km"] is None

    def test_lap_walk_gets_pace_not_speed(self):
        row = {"Index": 1, "Avg_Speed": 1.39, "Distance": 1000.0, "Elapsed_Time": 720.0}
        result = normalise_lap(row, sport="walk")
        assert result["avg_pace_min_per_km"] is not None
        assert result["avg_speed_kmh"] is None

    def test_lap_cycling_gets_speed_not_pace(self):
        row = {"Index": 1, "Avg_Speed": 8.33, "Distance": 5000.0, "Elapsed_Time": 600.0}
        result = normalise_lap(row, sport="cycling")
        assert result["avg_speed_kmh"] is not None
        assert result["avg_pace_min_per_km"] is None


# ===================================================================
# sanitize_sport_type
# ===================================================================

class TestSanitizeSportType:
    """Tests for the sanitize_sport_type() query safety function."""

    def test_none_returns_none(self):
        assert sanitize_sport_type(None) is None

    def test_empty_returns_none(self):
        assert sanitize_sport_type("") is None
        assert sanitize_sport_type("   ") is None

    def test_all_returns_none(self):
        assert sanitize_sport_type("all") is None
        assert sanitize_sport_type("ALL") is None
        assert sanitize_sport_type("  All  ") is None

    def test_valid_sport_passes_through(self):
        assert sanitize_sport_type("running") == "running"
        assert sanitize_sport_type("Trail_Running") == "trail_running"
        assert sanitize_sport_type("  Cycling  ") == "cycling"

    def test_sport_with_space(self):
        assert sanitize_sport_type("trail running") == "trail running"

    def test_sport_with_hyphen(self):
        assert sanitize_sport_type("e-bike") == "e-bike"

    def test_injection_attempt_raises(self):
        with pytest.raises(ValueError):
            sanitize_sport_type("running'; DROP MEASUREMENT --")

    def test_quotes_rejected(self):
        with pytest.raises(ValueError):
            sanitize_sport_type('running"')

    def test_special_chars_rejected(self):
        with pytest.raises(ValueError):
            sanitize_sport_type("running|cycling")


# ===================================================================
# normalise_activity: max_speed_kmh field
# ===================================================================

class TestNormaliseActivityMaxSpeed:
    """Tests for the max_speed_kmh field added to normalise_activity."""

    def test_max_speed_converted_from_ms(self):
        row = {"activityType": "Cycling", "maxSpeed": 13.89}  # ~50 km/h
        result = normalise_activity(row)
        assert result["max_speed_kmh"] == round(13.89 * 3.6, 2)

    def test_max_speed_none_when_absent(self):
        row = {"activityType": "Running"}
        result = normalise_activity(row)
        assert result["max_speed_kmh"] is None

    def test_max_speed_assumed_kmh_when_large(self):
        """Values >= 100 assumed already km/h."""
        row = {"activityType": "Cycling", "maxSpeed": 120.0}
        result = normalise_activity(row)
        assert result["max_speed_kmh"] == 120.0


# ===================================================================
# normalise_activity: activity_name field
# ===================================================================

class TestNormaliseActivityName:
    def test_activity_name_present(self):
        row = {"activityType": "Running", "activityName": "Morning Run"}
        result = normalise_activity(row)
        assert result["activity_name"] == "Morning Run"

    def test_activity_name_absent(self):
        row = {"activityType": "Running"}
        result = normalise_activity(row)
        assert result["activity_name"] is None


# ===================================================================
# normalise_activity: moving_duration_minutes field
# ===================================================================

class TestNormaliseActivityMovingDuration:
    """Tests for the moving_duration_minutes field added to normalise_activity."""

    def test_moving_duration_present(self):
        row = {"activityType": "Cycling", "movingDuration": 3600.0}  # 60 min
        result = normalise_activity(row)
        assert result["moving_duration_minutes"] == 60.0

    def test_moving_duration_absent(self):
        row = {"activityType": "Running", "elapsedDuration": 3120.0}
        result = normalise_activity(row)
        assert result["moving_duration_minutes"] is None

    def test_moving_duration_differs_from_elapsed(self):
        """Moving duration should be less than elapsed when pauses occurred."""
        row = {
            "activityType": "Cycling",
            "elapsedDuration": 7200.0,    # 2 hours total
            "movingDuration": 3600.0,     # 1 hour moving
        }
        result = normalise_activity(row)
        assert result["duration_minutes"] == 120.0
        assert result["moving_duration_minutes"] == 60.0

    def test_moving_duration_snake_case(self):
        row = {"activityType": "Running", "moving_duration": 1800.0}  # 30 min
        result = normalise_activity(row)
        assert result["moving_duration_minutes"] == 30.0

    def test_moving_duration_small_value_always_converted(self):
        """Short durations (< 300 s) are still divided by 60."""
        row = {"activityType": "Running", "movingDuration": 45.0}
        result = normalise_activity(row)
        assert result["moving_duration_minutes"] == 0.75


# ===================================================================
# Personal records helpers (tools/records.py)
# ===================================================================

class TestComputeRecords:
    """Tests for _compute_records from tools/records.py."""

    CYCLING_ACTIVITIES = [
        {
            "activity_id": 100, "timestamp": "2026-01-10T10:00:00Z",
            "activity_name": "Short Ride", "sport_type": "cycling",
            "distance_km": 20.0, "duration_minutes": 60.0,
            "moving_duration_minutes": 55.0,
            "avg_speed_kmh": 20.0, "max_speed_kmh": 35.0,
            "avg_hr": 130.0, "max_hr": 165.0, "calories": 500,
            "avg_pace_min_per_km": None, "avg_power": None,
        },
        {
            "activity_id": 200, "timestamp": "2026-02-15T09:00:00Z",
            "activity_name": "Long Ride", "sport_type": "cycling",
            "distance_km": 80.0, "duration_minutes": 240.0,
            "moving_duration_minutes": 210.0,
            "avg_speed_kmh": 25.0, "max_speed_kmh": 52.0,
            "avg_hr": 140.0, "max_hr": 180.0, "calories": 1800,
            "avg_pace_min_per_km": None, "avg_power": 185.0,
        },
        {
            "activity_id": 300, "timestamp": "2026-03-01T14:00:00Z",
            "activity_name": "Fast Ride", "sport_type": "cycling",
            "distance_km": 40.0, "duration_minutes": 90.0,
            "moving_duration_minutes": 88.0,
            "avg_speed_kmh": 30.0, "max_speed_kmh": 48.0,
            "avg_hr": 150.0, "max_hr": 175.0, "calories": 900,
            "avg_pace_min_per_km": None, "avg_power": 210.0,
        },
    ]

    RUNNING_ACTIVITIES = [
        {
            "activity_id": 400, "timestamp": "2026-01-05T07:00:00Z",
            "activity_name": "Easy Run", "sport_type": "running",
            "distance_km": 5.0, "duration_minutes": 30.0,
            "moving_duration_minutes": 28.0,
            "avg_speed_kmh": None, "max_speed_kmh": 14.0,
            "avg_hr": 145.0, "max_hr": 170.0, "calories": 350,
            "avg_pace_min_per_km": 6.0, "avg_power": None,
        },
        {
            "activity_id": 500, "timestamp": "2026-02-20T06:30:00Z",
            "activity_name": "Tempo Run", "sport_type": "running",
            "distance_km": 10.0, "duration_minutes": 45.0,
            "moving_duration_minutes": 44.0,
            "avg_speed_kmh": None, "max_speed_kmh": 18.0,
            "avg_hr": 165.0, "max_hr": 185.0, "calories": 600,
            "avg_pace_min_per_km": 4.5, "avg_power": None,
        },
    ]

    def test_cycling_longest_distance(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["longest_distance"]
        assert rec["value"] == 80.0
        assert rec["activity_id"] == 200
        assert rec["date"] == "2026-02-15"

    def test_cycling_fastest_speed(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["fastest_avg_speed"]
        assert rec["value"] == 30.0
        assert rec["unit"] == "km/h"
        assert rec["activity_id"] == 300

    def test_cycling_longest_duration_uses_moving(self):
        """longest_duration should use moving_duration_minutes, not elapsed."""
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["longest_duration"]
        assert rec["value"] == 210.0   # moving, not 240 elapsed
        assert rec["activity_id"] == 200

    def test_cycling_highest_avg_power(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["highest_avg_power"]
        assert rec["value"] == 210.0
        assert rec["unit"] == "watts"
        assert rec["activity_id"] == 300

    def test_power_null_when_no_data(self):
        """Running activities with no power should have null record."""
        records = _compute_records(self.RUNNING_ACTIVITIES, "running")
        assert records["highest_avg_power"] is None

    def test_cycling_no_pace(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        assert "fastest_avg_pace" not in records

    def test_cycling_top_speed(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["top_speed"]
        assert rec["value"] == 52.0
        assert rec["activity_id"] == 200

    def test_cycling_highest_max_hr(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["highest_max_hr"]
        assert rec["value"] == 180.0
        assert rec["unit"] == "bpm"

    def test_cycling_most_calories(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        rec = records["most_calories"]
        assert rec["value"] == 1800
        assert rec["unit"] == "kcal"

    def test_cycling_total_activities(self):
        records = _compute_records(self.CYCLING_ACTIVITIES, "cycling")
        assert records["total_activities"] == 3

    def test_running_fastest_pace(self):
        records = _compute_records(self.RUNNING_ACTIVITIES, "running")
        rec = records["fastest_avg_pace"]
        assert rec["value"] == 4.5  # lower = faster
        assert rec["unit"] == "min/km"
        assert rec["activity_id"] == 500

    def test_running_no_speed(self):
        records = _compute_records(self.RUNNING_ACTIVITIES, "running")
        assert "fastest_avg_speed" not in records

    def test_running_longest_distance(self):
        records = _compute_records(self.RUNNING_ACTIVITIES, "running")
        rec = records["longest_distance"]
        assert rec["value"] == 10.0
        assert rec["activity_name"] == "Tempo Run"

    def test_empty_activities(self):
        records = _compute_records([], "cycling")
        assert records["longest_distance"] is None
        assert records["total_activities"] == 0

    def test_single_activity_is_record_holder(self):
        records = _compute_records([self.CYCLING_ACTIVITIES[0]], "cycling")
        assert records["longest_distance"]["value"] == 20.0
        assert records["longest_distance"]["activity_id"] == 100
        assert records["fastest_avg_speed"]["value"] == 20.0

    def test_null_fields_skipped(self):
        """Activities with null values for a metric shouldn't break records."""
        activities = [
            {
                "activity_id": 1, "timestamp": "2026-01-01T00:00:00Z",
                "activity_name": None, "sport_type": "cycling",
                "distance_km": None, "duration_minutes": 30.0,
                "moving_duration_minutes": 28.0,
                "avg_speed_kmh": 20.0, "max_speed_kmh": None,
                "avg_hr": None, "max_hr": None, "calories": None,
                "avg_pace_min_per_km": None, "avg_power": None,
            },
        ]
        records = _compute_records(activities, "cycling")
        assert records["longest_distance"] is None
        assert records["longest_duration"]["value"] == 28.0
        assert records["fastest_avg_speed"]["value"] == 20.0
        assert records["highest_avg_power"] is None


# ===================================================================
# Audit fixes and the tools added with them
# ===================================================================

class TestSportMatches:
    def test_cycling_includes_road_and_virtual_rides(self):
        for sport in ("cycling", "indoor_cycling", "gravel_cycling", "road_biking", "virtual_ride",
                      "e_bike_mountain", "cyclocross", "mountain_biking"):
            assert sport_matches("cycling", sport), sport

    def test_cycling_excludes_other_sports(self):
        assert not sport_matches("cycling", "walking")

    def test_all_and_substring(self):
        assert sport_matches("all", "walking")
        assert sport_matches(None, "walking")
        assert sport_matches("running", "treadmill_running")


class TestPaceSportsGarminNames:
    def test_garmin_type_keys_report_pace(self):
        for sport in ("walking", "lap_swimming", "open_water_swimming", "treadmill_running"):
            out = normalise_activity({"activityType": sport, "averageSpeed": 1.5})
            assert out["avg_pace_min_per_km"] is not None and out["avg_speed_kmh"] is None, sport


class TestActivityDedupAndBackfill:
    ROWS = [
        {"time": "t3", "Activity_ID": 2, "activityType": "No Activity"},
        {"time": "t2", "Activity_ID": 2, "activityType": "cycling"},
        {"time": "t2", "Activity_ID": 2, "activityType": "cycling", "distance": 1000},
        {"time": "t1", "Activity_ID": 1, "activityType": "walking"},
    ]

    def test_drops_end_markers_and_keeps_richest_row(self):
        out = influx._dedup_activities(self.ROWS)
        assert [r["Activity_ID"] for r in out] == [2, 1]
        assert out[0]["distance"] == 1000

    def test_limit_applies_after_dedup(self, monkeypatch):
        monkeypatch.setattr(influx, "_query_activity_rows", lambda days: influx._dedup_activities(self.ROWS))
        monkeypatch.setattr(influx, "_query_all_lap_power", lambda since=None: {"2": (200.0, 85.0)})
        out = influx.query_recent_activities(90, None, 2)
        assert len(out) == 2
        assert (out[0]["avg_power"], out[0]["avg_cadence"]) == (200.0, 85.0)
        assert out[1]["avg_power"] is None

    def test_intensity_minutes(self):
        out = normalise_activity({"moderateIntensityMinutes": 12, "vigorousIntensityMinutes": 3})
        assert (out["moderate_intensity_min"], out["vigorous_intensity_min"]) == (12.0, 3.0)


class TestWeekLabels:
    def test_bucket_starting_monday_local_midnight(self):
        # Monday 14 Dec 2026 00:00 at UTC+2 is still Sunday in UTC
        assert influx.bucket_week_label("2026-12-13T22:00:00Z") == "2026-W51"
        assert influx.bucket_week_label("2026-12-14T00:00:00Z") == "2026-W51"


class TestLactateTrendDirection:
    def test_rising_values_are_improving(self, monkeypatch):
        rows = [{"time": f"2026-{m:02d}-15T00:00:00Z", "hr_threshold": v}
                for m, v in ((7, 150), (8, 155), (9, 180), (10, 190))]
        monkeypatch.setattr(influx, "query_lactate_threshold", lambda weeks: rows)
        out = asyncio.run(get_lactate_threshold_trend(52))
        assert (out["trend"], out["change_bpm"]) == ("improving", 40.0)


class TestMergeByTime:
    def test_two_devices_count_once(self):
        rows = [{"time": "b", "StepsCount": 5, "Device": "x"}, {"time": "a", "StepsCount": 3},
                {"time": "b", "StepsCount": 5, "Device": "y"}]
        assert [r["StepsCount"] for r in merge_by_time(rows)] == [3, 5]


class TestConflictingStepCopies:
    ROWS = [{"time": "a", "StepsCount": 200, "Device": "Edge"},
            {"time": "a", "StepsCount": 900, "Device": "Watch"}]

    def test_hourly_view_takes_the_higher_count_in_any_order(self):
        for rows in (self.ROWS, self.ROWS[::-1]):
            assert merge_by_time(rows, ("StepsCount",))[0]["StepsCount"] == 900

    def test_daily_stats_keep_the_higher_count_in_any_order(self):
        rows = [{"time": "d", "totalSteps": 5224, "a": 1, "b": 1},
                {"time": "d", "totalSteps": 10935, "a": 1}]
        for order in (rows, rows[::-1]):
            assert influx._dedup_rows(order)[0]["totalSteps"] == 10935


class TestBucketByHour:
    def test_summaries(self):
        t = datetime.datetime(2026, 12, 1, 9, 0)
        out = bucket_by_hour({"steps": [(t, 10.0), (t, 5.0)], "stress": [(t, -1.0), (t, 40.0)], "hrv": []})
        assert out["hours"] == [{"hour": "09:00", "steps": 15, "stress": 40.0, "hrv": None}]


class TestFormatBuckets:
    def test_converts_units_and_offsets(self):
        rows = [
            {"time": "2026-12-01T09:59:50Z", "Speed": 5.0, "HeartRate": 105.0, "Distance": 50.0},
            {"time": "2026-12-01T10:02:00Z", "Speed": None, "HeartRate": 125.0, "Distance": 1500.0},
            {"time": "2026-12-01T10:04:00Z"},
        ]
        out = format_buckets("2026-12-01T10:00:00Z", rows)
        assert [b["minute"] for b in out] == [0.0, 2.0]
        assert out[0]["speed_kmh"] == 18.0 and "power_w" not in out[0]
        assert out[1]["distance_km"] == 1.5 and "speed_kmh" not in out[1]


class TestStageTimeline:
    def test_totals_ignore_terminal_point(self):
        rows = [
            {"time": "2026-12-01T01:00:00Z", "SleepStageLevel": 0, "SleepStageSeconds": 600,
             "SleepMovementActivityLevel": 1.0},
            {"time": "2026-12-01T01:10:00Z", "SleepStageLevel": 2, "SleepStageSeconds": 300},
            {"time": "2026-12-01T01:15:00Z", "SleepStageLevel": 2},
        ]
        out = build_stage_timeline(rows)
        assert out["stage_minutes"] == {"deep": 10.0, "rem": 5.0}
        assert len(out["timeline"]) == 2


class TestCyclingHistory:
    def test_devices_do_not_double_tss(self):
        row = {"time": "2026-12-01T10:00:00Z", "ActivityID": "1", "training_stress_score": 50.0,
               "normalized_power": 180.0, "intensity_factor": 0.75}
        out = build_cycling_history([row, dict(row)])
        assert len(out["rides"]) == 1 and out["weeks"][0]["total_tss"] == 50.0
        assert out["rides"][0]["activity_id"] == 1


class TestBuildComparison:
    def test_windows_exclude_today(self):
        daily = [{"date": f"2026-12-{d:02d}", "resting_hr": d} for d in (10, 11, 12, 13, 14)]
        out = build_comparison(2, datetime.date(2026, 12, 14), [], daily, [])
        assert out["current_period"]["from"] == "2026-12-12"
        assert out["comparison"]["avg_resting_hr"] == {
            "current": 12.5, "previous": 10.5, "change": 2.0, "change_pct": 19.0}


class TestStrengthSessions:
    def test_groups_and_drops_placeholder_weight(self):
        row = {"time": "2024-09-08T10:00:00Z", "Activity_ID": 1, "SetOrder": 1, "Reps": 30,
               "Weight_kg": -0.001, "ExerciseLabel": "PUSH_UP"}
        out = build_sessions([row, dict(row)], [])
        assert out[0]["total_sets"] == 1 and out[0]["sets"][0]["weight_kg"] is None
        assert out[0]["activity_id"] == 1


class TestPowerZonesFtp:
    def test_uses_garmin_figure(self, monkeypatch):
        monkeypatch.setattr(influx, "query_activity_ftp", lambda aid: None)
        monkeypatch.setattr(influx, "query_latest_ftp", lambda: 300.0)
        monkeypatch.setattr(influx, "query_activity_gps_power_raw", lambda aid: [150, 300])
        out = asyncio.run(get_power_zones("1"))
        assert (out["ftp_used"], out["ftp_source"]) == (300.0, "garmin_latest")

    def test_no_figure_asks_instead_of_assuming(self, monkeypatch):
        monkeypatch.setattr(influx, "query_activity_ftp", lambda aid: None)
        monkeypatch.setattr(influx, "query_latest_ftp", lambda: None)
        out = asyncio.run(get_power_zones("1"))
        assert out["zones"] is None and "ftp_used" not in out


class TestBuildGear:
    def test_latest_snapshot_and_no_limit(self):
        rows = [
            {"time": "2026-12-13T00:00:00Z", "GearName": "a", "TotalDistance": 1000, "MaximumDistance": 0},
            {"time": "2026-12-14T00:00:00Z", "GearName": "a", "TotalDistance": 2000, "MaximumDistance": 0},
        ]
        (gear,) = build_gear(rows)
        assert gear["total_distance_km"] == 2.0 and gear["used_pct"] is None


class TestHighAverageHrRecord:
    def test_high_average_hr_is_kept(self):
        acts = [{"activity_id": 1, "timestamp": "2026-01-01T10:00:00Z", "avg_hr": 192.0}]
        assert _compute_records(acts, "running")["highest_avg_hr"]["value"] == 192.0


class TestIsPaceSport:
    def test_pace_types(self):
        for sport in ("running", "virtual_run", "track_running", "speed_walking", "hiking", "lap_swimming"):
            assert is_pace_sport(sport), sport

    def test_speed_types(self):
        for sport in ("cycling", "road_biking", "rowing", "kayaking", "stand_up_paddleboarding_v2"):
            assert not is_pace_sport(sport), sport


class TestDedupMarkerOnSportType:
    def test_marker_under_sport_type_is_dropped(self):
        rows = [{"time": "t", "Activity_ID": 1, "sport_type": "No Activity"}]
        assert influx._dedup_activities(rows) == []


class TestIntradayNoReading:
    def test_negative_breathing_values_ignored(self):
        t = datetime.datetime(2026, 12, 1, 9, 0)
        out = bucket_by_hour({"breathing": [(t, -1.0), (t, -2.0), (t, 12.0), (t, 14.0)]})
        assert out["hours"][0]["breathing"] == 13.0

    def test_repeated_dst_hour_stays_separate(self):
        tz = influx.QUERY_TZ
        first = datetime.datetime(2026, 10, 25, 3, 30, tzinfo=tz)
        second = datetime.datetime(2026, 10, 25, 3, 30, fold=1, tzinfo=tz)
        out = bucket_by_hour({"steps": [(first, 10.0), (second, 20.0)]})
        assert [h["steps"] for h in out["hours"]] == [10, 20]


class TestPowerZonesActivityFtp:
    def test_prefers_the_rides_own_ftp(self, monkeypatch):
        monkeypatch.setattr(influx, "query_activity_ftp", lambda aid: 200.0)
        monkeypatch.setattr(influx, "query_latest_ftp", lambda: 238.0)
        monkeypatch.setattr(influx, "query_activity_gps_power_raw", lambda aid: [150])
        out = asyncio.run(get_power_zones("1"))
        assert (out["ftp_used"], out["ftp_source"]) == (200.0, "garmin_activity")


class TestFluxWeekStart:
    def test_is_local_monday_midnight(self):
        start = datetime.datetime.fromisoformat(influx._flux_week_start(20).replace("Z", "+00:00"))
        local = start.astimezone(influx.QUERY_TZ)
        assert (local.weekday(), local.hour, local.minute) == (0, 0, 0)

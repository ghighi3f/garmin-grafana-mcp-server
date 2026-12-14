"""Shared helpers used across influx.py and tools."""

from __future__ import annotations

import datetime


def pick(row: dict, *keys):
    """Return the first non-None value from *keys* in *row*."""
    for k in keys:
        v = row.get(k)
        if v is not None:
            return v
    return None


def safe_float(val, default=None):
    try:
        return float(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def safe_int(val, default=None):
    try:
        return int(val) if val is not None else default
    except (TypeError, ValueError):
        return default


def parse_activity_id(value) -> int | None:
    """Activity ID given as int or str, as an int; None unless it is a positive number.

    Every tool returns IDs as ints.  Accepting only digits also keeps
    arbitrary text out of the InfluxDB queries the ID is placed in, and 0 is
    refused because the queries treat a falsy ID as "no filter".
    """
    text = "" if value is None else str(value).strip()
    return (int(text) or None) if text.isascii() and text.isdigit() else None


# Fragments of Garmin activity type keys
_CYCLING_FRAGMENTS = ("cycl", "bik", "ride")   # road_biking, e_bike_*, virtual_ride
_PACE_FRAGMENTS = ("run", "walk", "swim", "hik")


def is_pace_sport(sport: str | None) -> bool:
    """True for sports reported as pace (min/km): running, walking, swimming, hiking."""
    sport = (sport or "").lower()
    return any(f in sport for f in _PACE_FRAGMENTS)


def sport_matches(requested: str | None, actual: str | None) -> bool:
    """True when activity type *actual* satisfies the *requested* sport filter.

    Substring match (so "cycling" matches "indoor_cycling"); "cycling" also
    matches every bike type (road_biking, e_bike_*, virtual_ride ...).
    None / "" / "all" match all.
    """
    if not requested or requested == "all":
        return True
    actual = (actual or "").lower()
    if requested in actual:
        return True
    return requested == "cycling" and any(f in actual for f in _CYCLING_FRAGMENTS)


def merge_by_time(rows: list[dict], highest: tuple[str, ...] = ()) -> list[dict]:
    """Merge rows sharing a timestamp (one per device) into one, oldest first.

    The first non-None value of each field wins, so two devices reporting the
    same sample are not counted twice.  For the fields named in *highest* the
    largest value wins instead: counters such as steps can differ between
    copies, the lower one being an earlier, incomplete snapshot.
    """
    merged: dict = {}
    for row in rows:
        target = merged.setdefault(row.get("time"), {})
        for key, val in row.items():
            if val is None:
                continue
            if target.get(key) is None or (key in highest and val > target[key]):
                target[key] = val
    return [merged[t] for t in sorted(merged, key=str)]


def mean(values, ndigits: int = 1):
    """Rounded mean of the non-None *values*, or None when there are none."""
    vals = [v for v in values if v is not None]
    return round(sum(vals) / len(vals), ndigits) if vals else None


def iso_week_label(ts) -> str | None:
    """Convert a timestamp (string or datetime) to 'YYYY-Www' label."""
    if ts is None:
        return None
    if hasattr(ts, "isoformat"):
        ts = ts.isoformat()
    s = str(ts).replace("Z", "+00:00")
    try:
        dt = datetime.datetime.fromisoformat(s)
        year, week, _ = dt.isocalendar()
        return f"{year}-W{week:02d}"
    except (ValueError, AttributeError):
        return None


def week_start_from_label(label: str) -> str:
    """Return the Monday date string for a given 'YYYY-Www' label."""
    try:
        year, week_part = label.split("-W")
        monday = datetime.datetime.fromisocalendar(int(year), int(week_part), 1)
        return monday.date().isoformat()
    except Exception:
        return label


def compute_trend(
    values: list[float],
    higher_is_better: bool,
    threshold_pct: float = 5.0,
) -> str | None:
    """Compare average of newer half vs older half of values.

    Values are ordered newest-first (from query_daily_stats).
    Requires >= 4 data points, else returns None.
    """
    if len(values) < 4:
        return None
    mid = len(values) // 2
    newer_avg = sum(values[:mid]) / mid
    older_avg = sum(values[mid:]) / (len(values) - mid)
    if older_avg == 0:
        return "stable"
    diff_pct = (newer_avg - older_avg) / older_avg * 100
    if higher_is_better:
        if diff_pct > threshold_pct:
            return "improving"
        elif diff_pct < -threshold_pct:
            return "declining"
    else:
        if diff_pct < -threshold_pct:
            return "improving"
        elif diff_pct > threshold_pct:
            return "worsening"
    return "stable"

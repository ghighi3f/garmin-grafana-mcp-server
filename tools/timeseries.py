"""
In-activity time series MCP tool.
InfluxDB averages the per-second ActivityGPS records into a fixed number of
time buckets, so the server never loads the raw samples.
Pure data retrieval — no planning logic.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import influx
from utils import parse_activity_id, safe_float

# output key -> (ActivityGPS field, multiplier)
_FIELDS = {
    "heart_rate": ("HeartRate", 1.0),
    "speed_kmh": ("Speed", 3.6),
    "cadence": ("Cadence", 1.0),
    "power_w": ("Power", 1.0),
    "altitude_m": ("Altitude", 1.0),
    "temperature_c": ("Temperature", 1.0),
}


def format_buckets(first: str, rows: list[dict]) -> list[dict]:
    """Convert aggregated bucket rows to output entries.

    "minute" is the bucket start relative to the first sample,
    "distance_km" the cumulative distance at the end of the bucket.
    Fields without a value in a bucket are omitted.
    """
    def _ts(value: str) -> datetime:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    origin = _ts(first)
    out = []
    for row in rows:
        entry: dict[str, Any] = {
            "minute": round(max(0.0, (_ts(row["time"]) - origin).total_seconds()) / 60.0, 1)
        }
        distance = safe_float(row.get("Distance"))
        if distance is not None:
            entry["distance_km"] = round(distance / 1000.0, 2)
        for key, (field, factor) in _FIELDS.items():
            value = safe_float(row.get(field))
            if value is not None:
                entry[key] = round(value * factor, 1)
        if len(entry) > 1:
            out.append(entry)
    return out


async def get_activity_timeseries(activity_id: int | str, points: int = 120) -> dict[str, Any]:
    """Return a downsampled time series for one activity."""
    activity_id = parse_activity_id(activity_id)
    if activity_id is None:
        return {"error": "activity_id must be the numeric ID returned by get_recent_activities"}
    points = max(10, min(points, 500))

    try:
        first, rows = await asyncio.to_thread(influx.query_activity_gps_buckets, activity_id, points)
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}

    if not rows:
        return {"activity_id": activity_id, "data_note": "No per-second data for this activity", "series": []}

    series = format_buckets(first, rows)
    return {"activity_id": activity_id, "bucket_count": len(series), "series": series}

"""
Device sync status and gear MCP tools.
Pure data retrieval — no planning logic.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

import influx
from utils import safe_float, safe_int

_FRESHNESS_MEASUREMENTS = (
    influx.MEASUREMENT_HEART_RATE_INTRADAY, influx.MEASUREMENT_DAILY_STATS,
    influx.MEASUREMENT_SLEEP_SUMMARY, influx.MEASUREMENT_ACTIVITIES,
    influx.MEASUREMENT_TRAINING_STATUS, influx.MEASUREMENT_VO2_MAX,
    influx.MEASUREMENT_BODY_COMPOSITION, influx.MEASUREMENT_GEAR_STATS,
)


def _hours_since(ts: str | None) -> float | None:
    if not ts:
        return None
    then = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return round((datetime.now(timezone.utc) - then).total_seconds() / 3600.0, 1)


async def get_device_status() -> dict[str, Any]:
    """Return the last watch sync and the newest data per measurement."""
    try:
        last = await asyncio.to_thread(influx.query_latest_row, influx.MEASUREMENT_DEVICE_SYNC)
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}

    newest = await asyncio.gather(
        *(asyncio.to_thread(influx.query_latest_time, m) for m in _FRESHNESS_MEASUREMENTS)
    )
    return {
        "device": last.get("Device_Name") if last else None,
        "last_sync": last["time"] if last else None,
        "hours_since_last_sync": _hours_since(last["time"]) if last else None,
        "newest_data": {m: ts for m, ts in zip(_FRESHNESS_MEASUREMENTS, newest) if ts},
    }


def build_gear(rows: list[dict]) -> list[dict]:
    """Latest snapshot per gear item from time-ordered GearStats rows."""
    latest: dict[tuple, dict] = {}
    for row in rows:
        latest[(row.get("GearName"), row.get("GearType"))] = row

    out = []
    for (name, gear_type), row in latest.items():
        total = safe_float(row.get("TotalDistance"))
        maximum = safe_float(row.get("MaximumDistance")) or None  # 0 = no limit set
        out.append({
            "name": name,
            "type": gear_type,
            "status": row.get("GearStatus"),
            "total_distance_km": round(total / 1000.0, 1) if total is not None else None,
            "total_activities": safe_int(row.get("TotalActivities")),
            "max_distance_km": round(maximum / 1000.0, 1) if maximum else None,
            "used_pct": round(total / maximum * 100.0, 1) if maximum and total is not None else None,
            "as_of": row["time"][:10],
        })
    return sorted(out, key=lambda g: g["total_distance_km"] or 0, reverse=True)


async def get_gear_stats() -> dict[str, Any]:
    """Return the latest lifetime totals for every gear item."""
    try:
        rows = await asyncio.to_thread(influx.query_rows, influx.MEASUREMENT_GEAR_STATS)
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}
    gear = build_gear(rows)
    if not gear:
        return {"data_note": "No GearStats data. Add 'gear' to the fetcher's FETCH_SELECTION.", "gear": []}
    return {"gear": gear}

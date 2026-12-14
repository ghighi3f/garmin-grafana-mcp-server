"""
Strength training MCP tool.
Exercise sets and HR zones from StrengthExerciseSet / StrengthHRZones.
Pure data retrieval — no planning logic.
"""

from __future__ import annotations

import asyncio
from typing import Any

import influx
from utils import parse_activity_id, pick, safe_float, safe_int


def build_sessions(set_rows: list[dict], zone_rows: list[dict]) -> list[dict]:
    """Group set and zone rows by activity, newest first, one copy per device."""
    sessions: dict[int | None, dict] = {}

    def _session(row):
        aid = parse_activity_id(pick(row, "Activity_ID", "ActivityID"))
        return sessions.setdefault(aid, {
            "activity_id": aid,
            "activity_name": row.get("ActivityName"),
            "timestamp": row.get("time"),
            "sets": {},
            "zones": {},
        })

    for row in set_rows:
        session = _session(row)
        session["timestamp"] = min(session["timestamp"], row["time"])
        weight = safe_float(row.get("Weight_kg"))
        session["sets"][(row["time"], safe_int(row.get("SetOrder")))] = {
            "set": safe_int(row.get("SetOrder")),
            "exercise": pick(row, "ExerciseLabel", "ExerciseCategory"),
            "set_type": row.get("SetType"),
            "reps": safe_int(row.get("Reps")),
            # Garmin reports -1 g or 0 g when no weight was entered
            "weight_kg": weight if weight and weight > 0 else None,
            "duration_seconds": safe_float(row.get("Duration_s")),
        }

    for row in zone_rows:
        zone = safe_int(row.get("ZoneNumber"))
        seconds = safe_float(row.get("SecsInZone"))
        _session(row)["zones"][zone] = {
            "zone": zone,
            "minutes": round(seconds / 60.0, 1) if seconds is not None else None,
            "low_boundary_bpm": safe_int(row.get("ZoneLowBoundary")),
        }

    out = []
    for session in sorted(sessions.values(), key=lambda s: s["timestamp"], reverse=True):
        sets = [session["sets"][k] for k in sorted(session["sets"], key=lambda k: (k[0], k[1] or 0))]
        out.append({
            **{k: session[k] for k in ("activity_id", "activity_name", "timestamp")},
            "total_sets": len(sets),
            "total_reps": sum(s["reps"] or 0 for s in sets),
            "sets": sets,
            "hr_zones": [session["zones"][z] for z in sorted(session["zones"])] or None,
        })
    return out


async def get_strength_sets(activity_id: int | str | None = None, limit: int = 10) -> dict[str, Any]:
    """Return strength sessions, or just the one with *activity_id*."""
    if activity_id is None or not str(activity_id).strip():
        activity_id = None  # all sessions
    else:
        activity_id = parse_activity_id(activity_id)
        if activity_id is None:
            return {"error": "activity_id must be the numeric ID returned by get_recent_activities"}
    limit = max(1, min(limit, 50))
    try:
        set_rows, zone_rows = await asyncio.gather(
            asyncio.to_thread(influx.query_rows, influx.MEASUREMENT_STRENGTH_SETS, None, None, activity_id),
            asyncio.to_thread(influx.query_rows, influx.MEASUREMENT_STRENGTH_HR_ZONES, None, None, activity_id),
        )
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}

    sessions = build_sessions(set_rows, zone_rows)[:limit]
    if not sessions:
        return {"data_note": "No strength set data found", "sessions": []}
    return {"sessions": sessions}

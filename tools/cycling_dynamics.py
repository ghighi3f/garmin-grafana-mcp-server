"""
Cycling dynamics MCP tool.

Surfaces advanced pedaling metrics from the CyclingDynamics measurement
written by the garmin-grafana CyclingDynamics patch.  Requires a compatible
Garmin power meter (Rally, Vector, or similar).

Provides per-activity:
  - Normalized Power, TSS, Intensity Factor
  - Left/right power balance
  - Torque effectiveness (left + right)
  - Pedal smoothness (left + right)
  - Power phase angles (start/end, left + right)
  - Peak power phase angles (start/end, left + right)
  - Platform Center Offset (left + right)
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import influx
from utils import mean, parse_activity_id, pick, safe_float, week_start_from_label


async def get_cycling_dynamics(activity_id: int | str) -> dict[str, Any]:
    """
    Return cycling dynamics for a single activity.

    Data comes from the CyclingDynamics measurement added by the
    garmin-grafana CyclingDynamics patch.  If the measurement does not exist
    or the activity has no dynamics data, a descriptive data_note is returned
    instead of an error so callers can handle missing hardware gracefully.

    Parameters:
        activity_id – the activity ID (from get_recent_activities or
                      get_activity_details)

    Returns:
        activity_id     – echoed back for traceability
        power           – normalized_power (W), training_stress_score,
                          intensity_factor, left_right_balance
                          ({left_pct, right_pct})
        left_pedal      – torque_effectiveness (%), pedal_smoothness (%),
                          platform_center_offset_mm,
                          power_phase {start_deg, end_deg},
                          power_phase_peak {start_deg, end_deg}
        right_pedal     – same structure as left_pedal
        data_note       – present (instead of the above) when no data found
    """
    activity_id = parse_activity_id(activity_id)
    if activity_id is None:
        return {"error": "activity_id must be the numeric ID returned by get_recent_activities"}

    row = await asyncio.to_thread(influx.query_cycling_dynamics, activity_id)

    if not row:
        return {
            "activity_id": activity_id,
            "data_note": (
                "No CyclingDynamics data found for this activity. "
                "This requires the garmin-grafana CyclingDynamics patch and "
                "a compatible Garmin power meter (Rally, Vector, or similar)."
            ),
            "cycling_dynamics": None,
        }

    lr = safe_float(row.get("left_right_balance"))

    return {
        "activity_id": activity_id,
        "power": {
            "normalized_power":      safe_float(row.get("normalized_power")),
            "training_stress_score": safe_float(row.get("training_stress_score")),
            "intensity_factor":      safe_float(row.get("intensity_factor")),
            "left_right_balance": {
                "left_pct":  lr,
                "right_pct": round(100.0 - lr, 1) if lr is not None else None,
            } if lr is not None else None,
        },
        "left_pedal": {
            "torque_effectiveness":      safe_float(row.get("avg_left_torque_effectiveness")),
            "pedal_smoothness":          safe_float(row.get("avg_left_pedal_smoothness")),
            "platform_center_offset_mm": safe_float(row.get("avg_left_pco")),
            "power_phase": {
                "start_deg": safe_float(row.get("avg_left_power_phase_start")),
                "end_deg":   safe_float(row.get("avg_left_power_phase_end")),
            },
            "power_phase_peak": {
                "start_deg": safe_float(row.get("avg_left_power_phase_peak_start")),
                "end_deg":   safe_float(row.get("avg_left_power_phase_peak_end")),
            },
        },
        "right_pedal": {
            "torque_effectiveness":      safe_float(row.get("avg_right_torque_effectiveness")),
            "pedal_smoothness":          safe_float(row.get("avg_right_pedal_smoothness")),
            "platform_center_offset_mm": safe_float(row.get("avg_right_pco")),
            "power_phase": {
                "start_deg": safe_float(row.get("avg_right_power_phase_start")),
                "end_deg":   safe_float(row.get("avg_right_power_phase_end")),
            },
            "power_phase_peak": {
                "start_deg": safe_float(row.get("avg_right_power_phase_peak_start")),
                "end_deg":   safe_float(row.get("avg_right_power_phase_peak_end")),
            },
        },
    }


def build_cycling_history(rows: list[dict]) -> dict[str, Any]:
    """Per-ride entries (newest first) and weekly TSS from CyclingDynamics rows."""
    rides: dict[int | None, dict] = {}
    for row in rows:
        aid = parse_activity_id(pick(row, "ActivityID", "Activity_ID"))
        target = rides.setdefault(aid, {})
        for key, val in row.items():
            if val is not None:
                target.setdefault(key, val)

    entries = []
    for aid, row in rides.items():
        balance = safe_float(row.get("left_right_balance"))
        entries.append({
            "activity_id": aid,
            "date": influx._utc_to_local_date(row.get("time")),
            "sport_type": row.get("ActivityName"),
            "normalized_power": safe_float(row.get("normalized_power")),
            "training_stress_score": safe_float(row.get("training_stress_score")),
            "intensity_factor": safe_float(row.get("intensity_factor")),
            "left_pct": balance,
            "right_pct": round(100.0 - balance, 2) if balance is not None else None,
            "_time": row.get("time"),
        })
    entries.sort(key=lambda e: e["_time"], reverse=True)

    weeks: dict[str, list[dict]] = {}
    for entry in entries:
        weeks.setdefault(influx.local_week_label(entry.pop("_time")), []).append(entry)

    return {
        "rides": entries,
        "weeks": [
            {
                "week_label": label,
                "week_start_date": week_start_from_label(label),
                "rides": len(items),
                "total_tss": round(sum(e["training_stress_score"] or 0.0 for e in items), 1),
                "avg_intensity_factor": mean((e["intensity_factor"] for e in items), 3),
                "avg_normalized_power": mean(e["normalized_power"] for e in items),
            }
            for label, items in weeks.items()
        ],
    }


async def get_cycling_history(days: int = 90) -> dict[str, Any]:
    """Return NP / TSS / IF / balance per ride and per week."""
    days = max(7, min(days, 730))
    start = datetime.now(timezone.utc) - timedelta(days=days)
    try:
        rows = await asyncio.to_thread(influx.query_rows, influx.MEASUREMENT_CYCLING_DYNAMICS, start)
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}
    if not rows:
        return {"data_note": "No CyclingDynamics data in this period", "rides": [], "weeks": []}
    return {"period_days": days, **build_cycling_history(rows)}

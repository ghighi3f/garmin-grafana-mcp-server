"""
Single-day intraday MCP tool.
Hourly view of heart rate, steps, breathing, stress, Body Battery and HRV.
Pure data retrieval — no planning logic.
"""

from __future__ import annotations

import asyncio
from datetime import date as date_cls, datetime, timedelta
from typing import Any

import influx
from utils import mean, merge_by_time, safe_float

# metric -> (measurement, field)
_SERIES = {
    "heart_rate": (influx.MEASUREMENT_HEART_RATE_INTRADAY, "HeartRate"),
    "steps": (influx.MEASUREMENT_STEPS_INTRADAY, "StepsCount"),
    "breathing": (influx.MEASUREMENT_BREATHING_INTRADAY, "BreathingRate"),
    "stress": (influx.MEASUREMENT_STRESS_INTRADAY, influx.FIELD_STRESS_LEVEL),
    "body_battery": (influx.MEASUREMENT_BODY_BATTERY_INTRADAY, influx.FIELD_BODY_BATTERY_LEVEL),
    "hrv": (influx.MEASUREMENT_HRV, influx.FIELD_HRV),
}


def _summarise(metric: str, values: list[float]) -> Any:
    """Collapse one bucket of samples (in time order) into the reported value."""
    if metric != "steps":
        values = [v for v in values if v > 0]  # Garmin writes -1 / -2 for "no reading"
    if not values:
        return None
    if metric == "steps":
        return int(sum(values))
    if metric == "heart_rate":
        return {"mean": mean(values), "min": min(values), "max": max(values)}
    if metric == "body_battery":
        return {"first": values[0], "last": values[-1], "min": min(values), "max": max(values)}
    return mean(values)


def bucket_by_hour(series: dict[str, list[tuple[datetime, float]]]) -> dict[str, Any]:
    """Build {"hours": [...], "day": {...}} from local-time samples per metric."""
    # Keyed by (hour, fold): the hour repeated when clocks go back stays separate
    hours: dict[tuple[int, int], dict[str, list[float]]] = {}
    for metric, samples in series.items():
        for ts, value in samples:
            hours.setdefault((ts.hour, ts.fold), {}).setdefault(metric, []).append(value)

    return {
        "hours": [
            {
                "hour": f"{h:02d}:00" + (" (repeated)" if fold else ""),
                **{m: _summarise(m, hours[(h, fold)].get(m, [])) for m in series},
            }
            for h, fold in sorted(hours)
        ],
        "day": {m: _summarise(m, [v for _, v in samples]) for m, samples in series.items()},
    }


def _fetch_day(day: date_cls) -> dict[str, list[tuple[datetime, float]]]:
    start = datetime(day.year, day.month, day.day, tzinfo=influx.QUERY_TZ)
    end = datetime.combine(day + timedelta(days=1), start.timetz())
    series: dict[str, list[tuple[datetime, float]]] = {}
    for metric, (measurement, field) in _SERIES.items():
        samples = []
        highest = (field,) if metric == "steps" else ()
        for row in merge_by_time(influx.query_rows(measurement, start, end), highest):
            value = safe_float(row.get(field))
            if value is None:
                continue
            ts = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
            samples.append((ts.astimezone(influx.QUERY_TZ), value))
        series[metric] = samples
    return series


async def get_intraday_day(date: str = "today") -> dict[str, Any]:
    """Return the hourly view of one local calendar day."""
    today = datetime.now(influx.QUERY_TZ).date()
    text = (date or "today").strip().lower()
    try:
        if text == "today":
            day = today
        elif text == "yesterday":
            day = today - timedelta(days=1)
        else:
            day = date_cls.fromisoformat(text)
    except ValueError:
        return {"error": "date must be 'today', 'yesterday' or YYYY-MM-DD"}

    try:
        series = await asyncio.to_thread(_fetch_day, day)
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}

    if not any(series.values()):
        return {"date": day.isoformat(), "data_note": "No intraday data for this date", "hours": []}
    return {"date": day.isoformat(), **bucket_by_hour(series)}

"""
Period-over-period comparison MCP tool.
Compares the last N complete days with the N days before them.
Pure data retrieval — no planning logic.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from typing import Any

import influx
from utils import mean


def _delta(current, previous) -> dict[str, Any]:
    change = change_pct = None
    if current is not None and previous is not None:
        change = round(current - previous, 2)
        if previous:
            change_pct = round(change / previous * 100.0, 1)
    return {"current": current, "previous": previous, "change": change, "change_pct": change_pct}


def _period_metrics(activities: list[dict], daily: list[dict], sleep: dict[str, dict]) -> dict[str, Any]:
    def _total(key):
        return round(sum(a.get(key) or 0.0 for a in activities), 1)

    def _stress(row):
        parts = [row.get(f"stress_{k}_min") for k in ("low", "medium", "high")]
        parts = [p for p in parts if p is not None]
        return sum(parts) if parts else None

    return {
        "activities": len(activities),
        "duration_hours": round(_total("duration_minutes") / 60.0, 1),
        "distance_km": _total("distance_km"),
        "training_load": _total("training_load"),
        "elevation_gain_m": _total("elevation_gain_m"),
        "avg_sleep_score": mean(n.get("sleep_score") for n in sleep.values()),
        "avg_sleep_hours": mean((n.get("total_sleep_hours") for n in sleep.values()), 2),
        "avg_overnight_hrv": mean(n.get("avg_overnight_hrv") for n in sleep.values()),
        "avg_resting_hr": mean(d.get("resting_hr") for d in daily),
        "avg_stress_min": mean(_stress(d) for d in daily),
        "avg_steps": mean((d.get("total_steps") for d in daily), 0),
    }


def build_comparison(days: int, today: date, activities: list[dict], daily: list[dict], sleep: list[dict]) -> dict[str, Any]:
    """Split the rows into two adjacent windows of *days* complete days and compare."""
    periods = {}
    for name, offset in (("current", 0), ("previous", days)):
        last = today - timedelta(days=1 + offset)
        first = last - timedelta(days=days - 1)
        lo, hi = first.isoformat(), last.isoformat()

        def _in(d, lo=lo, hi=hi):
            return d is not None and lo <= d <= hi

        nights = {n["date"]: n for n in sleep if _in(n.get("date"))}
        periods[name] = {
            "from": lo,
            "to": hi,
            "metrics": _period_metrics(
                [a for a in activities if _in(influx._utc_to_local_date(a.get("timestamp")))],
                [d for d in daily if _in(d.get("date"))],
                nights,
            ),
            "days_with_daily_stats": sum(1 for d in daily if _in(d.get("date"))),
        }

    cur, prev = periods["current"], periods["previous"]
    return {
        "period_days": days,
        "current_period": {k: cur[k] for k in ("from", "to", "days_with_daily_stats")},
        "previous_period": {k: prev[k] for k in ("from", "to", "days_with_daily_stats")},
        "comparison": {k: _delta(cur["metrics"][k], prev["metrics"][k]) for k in cur["metrics"]},
    }


async def compare_periods(days: int = 14) -> dict[str, Any]:
    """Compare the last *days* complete days with the *days* before them."""
    days = max(1, min(days, 90))
    window = days * 2 + 2
    try:
        activities, daily, sleep = await asyncio.gather(
            asyncio.to_thread(influx.query_activity_load_history, window, "all", 10000),
            asyncio.to_thread(influx.query_daily_stats, window),
            asyncio.to_thread(influx.query_sleep_summary, window),
        )
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}

    return build_comparison(days, datetime.now(influx.QUERY_TZ).date(), activities, daily, sleep)

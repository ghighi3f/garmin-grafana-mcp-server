"""
Overnight sleep physiology MCP tool.
Aggregates SleepIntraday epoch data (HR, HRV, respiration, SpO2, stress,
body battery, restlessness) per night, enriched with SleepSummary ranges.
Pure data retrieval — no planning logic.
"""

from __future__ import annotations

import asyncio
from datetime import date as date_cls, datetime, timedelta, timezone
from typing import Any

import influx
from utils import compute_trend, mean, merge_by_time, safe_float, safe_int


async def get_sleep_physiology(days: int = 7) -> dict[str, Any]:
    """
    Return nightly autonomic physiology from SleepIntraday (min/max/mean
    of HR, HRV, respiration, SpO2) merged with enriched SleepSummary data.

    Parameters:
        days – look-back window in days (1–14, default 7)
    """
    days = max(1, min(days, 14))

    try:
        intraday_rows, sleep_rows = await asyncio.gather(
            asyncio.to_thread(influx.query_sleep_intraday_aggregated, days),
            asyncio.to_thread(influx.query_sleep_summary, days),
        )
    except ConnectionError as exc:
        return {
            "error": "InfluxDB connection failed",
            "hint": "Is garmin-grafana running? Check docker ps",
            "detail": str(exc),
        }

    # Index by date
    intraday_by_date: dict[str, dict] = {}
    for row in intraday_rows:
        d = row.get("date")
        if d:
            intraday_by_date[d] = row

    sleep_by_date: dict[str, dict] = {}
    for row in sleep_rows:
        d = row.get("date")
        if d:
            sleep_by_date[d] = row

    all_dates = sorted(
        set(intraday_by_date.keys()) | set(sleep_by_date.keys()),
        reverse=True,
    )

    if not all_dates:
        return {
            "data_note": "No sleep physiology data found for this period",
            "nights": [],
            "summary": None,
        }

    nights = []
    min_hr_vals: list[float] = []
    mean_hrv_vals: list[float] = []
    mean_resp_vals: list[float] = []
    min_spo2_vals: list[float] = []
    bb_charged_vals: list[float] = []

    for date in all_dates:
        intraday = intraday_by_date.get(date)
        sleep_raw = sleep_by_date.get(date)

        # Build summary from normalised sleep row
        summary_out = None
        if sleep_raw:
            summary_out = {k: v for k, v in sleep_raw.items() if k != "date"}

        # Build intraday block (already in canonical format from influx.py)
        intraday_out = None
        if intraday:
            intraday_out = {k: v for k, v in intraday.items() if k != "date"}

        nights.append({
            "date": date,
            "intraday": intraday_out,
            "summary": summary_out,
        })

        # Accumulate for summary
        if intraday:
            hr = intraday.get("heart_rate")
            if hr and hr.get("min") is not None:
                min_hr_vals.append(hr["min"])
            hrv = intraday.get("hrv")
            if hrv and hrv.get("mean") is not None:
                mean_hrv_vals.append(hrv["mean"])
            resp = intraday.get("respiration")
            if resp and resp.get("mean") is not None:
                mean_resp_vals.append(resp["mean"])
            spo2 = intraday.get("spo2")
            if spo2 and spo2.get("min") is not None:
                min_spo2_vals.append(spo2["min"])
            bb = intraday.get("body_battery")
            if bb and bb.get("first") is not None and bb.get("last") is not None:
                bb_charged_vals.append(bb["last"] - bb["first"])

    summary = {
        "nights_with_data": len(all_dates),
        "avg_min_hr": round(sum(min_hr_vals) / len(min_hr_vals), 1) if min_hr_vals else None,
        "avg_mean_hrv": round(sum(mean_hrv_vals) / len(mean_hrv_vals), 1) if mean_hrv_vals else None,
        "avg_mean_respiration": round(sum(mean_resp_vals) / len(mean_resp_vals), 1) if mean_resp_vals else None,
        "avg_min_spo2": round(sum(min_spo2_vals) / len(min_spo2_vals), 1) if min_spo2_vals else None,
        "avg_body_battery_charged": round(sum(bb_charged_vals) / len(bb_charged_vals)) if bb_charged_vals else None,
        "min_hr_trend": compute_trend(min_hr_vals, higher_is_better=False),
        "hrv_trend": compute_trend(mean_hrv_vals, higher_is_better=True),
        "respiration_trend": compute_trend(mean_resp_vals, higher_is_better=False),
    }

    return {"nights": nights, "summary": summary}


_STAGES = {0: "deep", 1: "light", 2: "rem", 3: "awake"}


def build_stage_timeline(rows: list[dict]) -> dict[str, Any]:
    """Stage timeline, minutes per stage and mean movement from merged SleepIntraday rows.

    Only rows with SleepStageSeconds start a stage; the fetcher's duplicate
    end-of-night point has no duration and is ignored.
    """
    def _ts(row):
        return datetime.fromisoformat(row["time"].replace("Z", "+00:00"))

    movement = [
        (_ts(r), v) for r in rows
        if (v := safe_float(r.get("SleepMovementActivityLevel"))) is not None and v >= 0
    ]
    timeline, totals, all_movement = [], {}, []
    for row in rows:
        seconds = safe_float(row.get("SleepStageSeconds"))
        if seconds is None:
            continue
        start = _ts(row)
        end = start + timedelta(seconds=seconds)
        stage = _STAGES.get(safe_int(row.get("SleepStageLevel")), "unmeasured")
        during = [v for ts, v in movement if start <= ts < end]
        all_movement += during
        totals[stage] = totals.get(stage, 0.0) + seconds
        timeline.append({
            "start": start.astimezone(influx.QUERY_TZ).strftime("%H:%M"),
            "stage": stage,
            "minutes": round(seconds / 60.0, 1),
            "avg_movement": mean(during, 2),
        })

    return {
        "stage_minutes": {k: round(v / 60.0, 1) for k, v in totals.items()},
        "avg_movement": mean(all_movement, 2),
        "timeline": timeline,
    }


async def get_sleep_stages(date: str = "latest") -> dict[str, Any]:
    """Return the stage timeline of the night that ended on *date*."""
    text = (date or "latest").strip().lower()
    try:
        if text != "latest":
            date_cls.fromisoformat(text)
    except ValueError:
        return {"error": "date must be 'latest' or YYYY-MM-DD (the wake-up date)"}

    def _fetch():
        since = datetime.now(timezone.utc) - timedelta(days=7)
        if text != "latest":
            since = datetime.fromisoformat(text).replace(tzinfo=influx.QUERY_TZ) - timedelta(days=1)
        nights = [
            r for r in influx.query_rows(influx.MEASUREMENT_SLEEP_SUMMARY, since)
            if text == "latest" or influx._utc_to_local_date(r["time"]) == text
        ]
        if not nights:
            return None, []
        wake = nights[-1]["time"]
        end = datetime.fromisoformat(wake.replace("Z", "+00:00"))
        rows = influx.query_rows(
            influx.MEASUREMENT_SLEEP_INTRADAY, end - timedelta(hours=18), end + timedelta(minutes=1)
        )
        return wake, merge_by_time(rows)

    try:
        wake, rows = await asyncio.to_thread(_fetch)
    except ConnectionError as exc:
        return {"error": "InfluxDB connection failed", "detail": str(exc)}

    if wake is None:
        return {"data_note": "No sleep recorded for that date", "timeline": []}
    result = build_stage_timeline(rows)
    if not result["timeline"]:
        result["data_note"] = "No sleep stage data for this night"
    return {"date": influx._utc_to_local_date(wake), **result}

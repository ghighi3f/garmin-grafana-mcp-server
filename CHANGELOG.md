# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.11.0] - 2026-12-14

### Changed

- Upgraded to version 2 of the MCP Python SDK (`mcp>=2.3,<3`). Rebuild the
  image, or reinstall the requirements, when updating.
- `activity_id` is now a number in every tool's output. The activity lists
  already returned a number; `get_activity_details`, `get_peak_power`,
  `get_power_zones`, `get_cycling_dynamics`, `get_activity_timeseries`,
  `get_cycling_history` and `get_strength_sets` returned a string.
- A non-numeric `activity_id` now returns an error instead of being looked up.
- The server now reports its own version to MCP clients, not the SDK's.
- `ALLOWED_HOSTS` now also protects the deprecated `/sse` endpoint (it only
  covered `/mcp` before). If you set it and connect over `/sse`, make sure the
  host you connect with is listed.

### Fixed

- `get_activity_details`, `get_peak_power`, `get_power_zones`,
  `get_cycling_dynamics`, `get_activity_timeseries` and `get_strength_sets`
  rejected a numeric `activity_id`; they now accept a number or a string.

## [1.10.2] - 2026-12-14

### Fixed
- The server crashed on startup in images and fresh installs built after the release of `mcp` 2.0. `requirements.txt` now requires `mcp` below 2.
- Publishing now starts the built image and checks `/health` before pushing it.

## [1.10.1] - 2026-12-14

### Fixed

- `get_intraday_day` could undercount steps when two devices stored different
  counts for the same 15 minutes; the higher count is now used.
- Daily tools now explicitly keep the daily-stats row with the most steps when
  a day has one row per device.

## [1.10.0] - 2026-12-14

### Added

- New tools: `get_cycling_history`, `compare_periods`, `get_intraday_day`,
  `get_activity_timeseries`, `get_sleep_stages`, `get_strength_sets`,
  `get_device_status`, `get_gear_stats`.
- Previously dropped fields: min/max average HR and stress percentages (daily);
  HR zone boundaries, VO2max, elevation loss, BMR calories, pool length and
  swim lengths (activity details); ascent, descent, cycles, stroke distance and
  lengths (laps); half/marathon seconds and BMI (fitness trend).

### Changed

- `total_stress_min` in `get_stress_body_battery` now excludes rest, matching
  `get_daily_energy_balance`; the old figure is `total_measured_min`.
- `get_power_zones` no longer has a built-in FTP. When `ftp` is omitted it uses
  the FTP Garmin applied to that ride (Normalized Power / Intensity Factor),
  else to the latest ride, reports `ftp_source`, and asks for a value if
  there is none.
- The `cycling` sport filter includes every bike type (road, mountain, gravel,
  e-bike, virtual rides).
- Every running, walking, swimming and hiking type reports pace instead of
  speed (e.g. `walking`, `lap_swimming`, `treadmill_running`, `virtual_run`).
- New env overrides for the measurements the new tools read:
  `MEASUREMENT_HEART_RATE_INTRADAY`, `MEASUREMENT_STEPS_INTRADAY`,
  `MEASUREMENT_BREATHING_INTRADAY`, `MEASUREMENT_ACTIVITY_LENGTH`,
  `MEASUREMENT_STRENGTH_SETS`, `MEASUREMENT_STRENGTH_HR_ZONES`,
  `MEASUREMENT_DEVICE_SYNC`, `MEASUREMENT_GEAR_STATS`.

### Fixed

- Activity lists returned far fewer rows than `limit` because end markers and
  per-device copies were counted against it.
- Recent/last activities had no `avg_power` or `avg_cadence`.
- `get_training_zones` counted activities recorded by two devices twice.
- `intensity_minutes` was always null in load history.
- `moving_duration_minutes` showed seconds for activities under 5 minutes.
- Weekly averages ran Thursday–Wednesday; weeks now start on Monday.
- Lactate threshold trend direction was inverted.
- Tool descriptions no longer claim Normalized Power is unavailable.
- Personal records no longer discard average heart rates of 185 bpm or more.

## [1.9.0] - 2026-06-30

### Changed

- **`get_training_status_tool`** — added optional `limit` parameter (default 1,
  range 1–365).  When `limit=1` (default) the response is unchanged — a single
  `training_status` dict.  When `limit>1` the tool returns a list of rows
  (newest first), exposing the full historical time series stored in the
  `TrainingStatus` measurement so callers can inspect how status has changed
  across recent syncs.

## [1.8.0] - 2026-05-04

### Added

- **`get_lactate_threshold_trend_tool`** — new MCP tool (20th) querying the
  `LactateThreshold` measurement. Returns the weekly lactate threshold HR
  (the highest avg HR sustainable for ~60 min) with trend direction and
  change in bpm over the look-back window. A rising LTHR indicates
  cardiovascular adaptation.
  - `weeks` parameter (4–52, default 12).
  - Gracefully returns a `data_note` when the measurement is absent
    (e.g. cycling-only athletes or older firmware that doesn't estimate LTHR).
  - New env vars: `MEASUREMENT_LACTATE_THRESHOLD` (default: `LactateThreshold`),
    `FIELD_LACTATE_THRESHOLD_HR_RUNNING` (default: `HeartRateThreshold_RUNNING`).
  - New query function `query_lactate_threshold()` in `influx.py`.
  - New tool module: `tools/lactate.py`.

### Fixed

- **`get_activity_details_tool` broken for cycling activities** — the
  `query_activity_summary_by_id` function was filtering by the `ActivityID`
  tag, which recent garmin-grafana versions do not write to `ActivitySummary`.
  Now falls back to a field-based query on `Activity_ID` (integer field) when
  the tag lookup returns empty. Confirmed working: the tool now returns full
  lap data, cadence, power, training effect, and elevation for cycling activities.

- **Duplicate activities in `get_recent_activities_tool`** — garmin-grafana
  writes one row per paired device (e.g. Edge 540 + Forerunner 165) for the
  same activity. `query_recent_activities` was missing the deduplication step
  applied in `query_all_activities`. Added post-normalisation dedup by
  `activity_id` — the same activity now appears exactly once.

- **`elevation_gain_m` always null** — `normalise_activity` was trying
  `totalAscent` first (a field that does not exist in `ActivitySummary`).
  The actual field name is `elevationGain`. Added it as the first candidate in
  the `pick()` call. Elevation now returns correctly for all activities.

- **`highest_avg_hr` artefact in `get_personal_records_tool`** — a sustained
  average HR ≥ 185 bpm over a full activity is physiologically impossible and
  indicates a sensor glitch. Records with `avg_hr >= 185` are now silently
  skipped, exposing the true best real-world effort.

- **`stress_or_load_score` always null in `get_weekly_load_summary_tool`** —
  the field was hardcoded to `None`. Now computed as the sum of
  `activityTrainingLoad` across all activities in each ISO week (data already
  in memory from the activity fetch — no additional query).


## [1.7.0] - 2026-04-30

### Added

- **`get_cycling_dynamics_tool`** — new MCP tool (19th) exposing pedaling
  efficiency metrics from the `CyclingDynamics` measurement added by the
  [garmin-grafana CyclingDynamics patch](https://github.com/arpanghosh8453/garmin-grafana).
  Requires a compatible pedal-based power meter (Garmin Rally, Vector, or similar).
  Returns per-activity:
  - **Power** — Normalized Power (W), Training Stress Score, Intensity Factor,
    left/right power balance (%).
  - **Left pedal** — torque effectiveness (%), pedal smoothness (%),
    platform center offset (mm), power phase start/end (°), peak power phase
    start/end (°).
  - **Right pedal** — same structure as left pedal.
  - **Graceful fallback** — returns a descriptive `data_note` when the
    `CyclingDynamics` measurement is absent or empty (safe for all users,
    regardless of whether the patch is installed or a power meter is paired).
  - New query function `query_cycling_dynamics()` in `influx.py`.
  - New env var `MEASUREMENT_CYCLING_DYNAMICS` (default: `CyclingDynamics`).
  - New tool module: `tools/cycling_dynamics.py`.

## [1.6.0] - 2026-04-24

### Added

- **3 new MCP tools for power meter data** (15 → 18 total), built on per-second
  `ActivityGPS.Power` and per-lap `ActivityLap.Avg_Power`:

  - **`get_peak_power_tool(activity_id)`** — rolling-window peak efforts using
    an O(n) sliding-sum algorithm. Returns best average watts over 1s / 5s / 10s /
    30s / 60s / 5min / 20min windows (20min peak is the standard FTP estimation
    input), plus avg power total (including coasting zeros, matches Garmin display),
    avg power pedaling-only (Power > 0), coasting percentage, total work in kJ from
    `Accumulated_Power`, and sample count.

  - **`get_power_zones_tool(activity_id, ftp)`** — Coggan 7-zone time-in-zone
    distribution from per-second GPS data. Zone boundaries computed as percentages
    of the supplied FTP (default 211 W). Coasting (0 W) samples excluded from zone
    percentages and reported separately as `coasting_minutes`. Returns minutes and
    percentage per zone, `total_power_minutes`, and the FTP value applied.

  - **`get_power_history_tool(days, sport_type)`** — per-session avg power, total
    work (kJ), and power trend over the last N days. Uses three bulk queries in
    parallel (no N+1): ActivitySummary for activity metadata, ActivityLap for
    duration-weighted avg power, and ActivityGPS `Accumulated_Power` for kJ totals.
    Summary includes `avg_power_trend` ("improving"/"declining"/"stable"),
    `best_avg_power_session`, and `period_avg_power`.

- **`max_power` and `avg_power_pedaling_only` in `get_activity_details_tool`** —
  `ActivityGPS` stats are now fetched as a third concurrent query in
  `asyncio.gather()` alongside ActivitySession and ActivityLap. The activity summary
  block now includes `max_power` (peak instantaneous watt) and `avg_power_pedaling_only`
  (mean watts excluding coasting), in addition to the existing `avg_power`.

- **`standing_duration_seconds` in lap data** — `normalise_lap()` now extracts
  `Standing_Duration` from ActivityLap (confirmed present in schema). Surfaced in
  every lap dict returned by `get_activity_details_tool`.

- **New `influx.py` query functions:**
  - `query_activity_gps_power_raw(activity_id)` — fetches ordered per-second Power
    samples as `list[int]`; deduplicates by timestamp to handle multi-device writes.
  - `query_activity_gps_stats(activity_id)` — server-side MAX/MEAN aggregates for
    a single activity (max power, avg total, avg pedaling, total work kJ, count).
    Two queries, no raw samples transferred.
  - `query_lap_power_bulk(days)` — duration-weighted avg power from ActivityLap
    for a time window; used to backfill `avg_power` for activities where
    ActivitySummary has no power fields.
  - `query_power_history_bulk(days)` — bulk `MAX(Accumulated_Power) GROUP BY
    ActivityID` for kJ totals across a time range.

### Not added (schema investigation)

- **Power dynamics fields** (`Left_Right_Balance`, `Power_Phase_Start/End`,
  `Platform_Center_Offset`) — confirmed absent from the database via
  `SHOW FIELD KEYS FROM "ActivityGPS"`. garmin-grafana does not sync these
  fields from Garmin Connect; no tool added.
- **Normalized Power (NP)** — raw 1s samples are available but NP requires a
  30-second rolling mean of 4th-power values, which is too expensive without
  dedicated server-side support. Already documented as unsupported in existing
  tool docstrings.

## [1.5.0] - 2026-04-16

### Fixed

- **Daily metrics shifted one day into the past for UTC+ users** — garmin-grafana
  anchors daily measurements (DailyStats, SleepSummary, etc.) to local midnight
  (e.g., `21:00:00Z` for UTC+3 EEST), but the MCP server was naively truncating
  UTC timestamps to extract dates, causing all daily data to be assigned to the
  previous UTC day. Added `QUERY_TIMEZONE` environment variable to shift query
  day boundaries and date extraction to match the user's local timezone. Set
  `QUERY_TIMEZONE` to the same value as `USER_TIMEZONE` in garmin-grafana.
  Default `"UTC"` preserves existing behaviour — UTC users see no change.

  **Changes:**
  - New `QUERY_TIMEZONE` env var (IANA identifier, e.g., `Europe/Athens`).
  - `_utc_to_local_date()` helper for timezone-aware date extraction in normalizers.
  - Injected `tz()` clause into all 7 `GROUP BY time()` queries (daily + weekly).
  - Fixed "today" boundary computation in stress/body battery intraday queries.
  - Activity queries (which use actual event timestamps) unaffected.

## [1.4.0] - 2026-04-10

### Changed

- **Replaced FastAPI with a plain Starlette `Router` as the root ASGI app** — the
  server no longer depends on FastAPI. `/health` is a lightweight Starlette route
  backed by `starlette.responses.JSONResponse`. The `/sse` and `/messages/` handlers
  are raw ASGI callables that own the full response lifecycle, eliminating all
  "response already completed" runtime errors that occurred when the SSE transport
  and FastAPI both tried to send a response.

- **SSE and Streamable HTTP always active simultaneously** — both transports are mounted
  in a single `Router` at startup and active on the same port. `MCP_TRANSPORT` only
  needs to be set for stdio (subprocess) clients; HTTP deployments require no transport
  configuration at all.

### Fixed

- **`GET /sse` returning 404** — Starlette's `Mount` path-regex requires a sub-path
  after the mount point, so `Mount("/sse")` silently fell through to the `Mount("/")`
  catch-all. Fixed by registering the SSE route as a `Route` (exact-path matching) with
  its `.app` overridden to the raw ASGI callable, bypassing `Route.__init__`'s
  `request_response()` wrapping.

- **`POST /messages/?session_id=...` returning 404** — same root cause as the `/sse`
  issue above, resolved together in the `Router` refactor.

## [1.3.0] - 2026-04-01

### Added

- **4 new MCP tools** (11 → 15 total) for coaching blind-spot coverage:

  - **`get_sleep_physiology_tool`** — overnight autonomic deep-dive. Aggregates
    SleepIntraday epoch data (HR, HRV, respiration, SpO2, stress, body battery,
    restlessness) into per-night min/max/mean summaries, merged with enriched
    SleepSummary respiration and SpO2 ranges. Includes trends for overnight
    minimum HR, mean HRV, and mean respiration.

  - **`get_activity_load_history_tool`** — per-session load attribution. Shows
    `training_load` (Garmin EPOC), `aerobic_training_effect` (0–5), and
    `anaerobic_training_effect` (0–5) per activity. Summary includes total load,
    load-by-sport breakdown, highest-load activity, and average training effects.
    Complements `get_training_status` (which only gives aggregate ACWR).

  - **`get_daily_energy_balance_tool`** — non-training recovery context. Surfaces
    daily time-use breakdown (sedentary/active/highly-active/sleeping hours),
    caloric data (BMR + active kcal), movement patterns (steps, floors), stress
    attribution (activity stress vs life stress), and overnight body battery
    recovery. Includes sedentary and body-battery-during-sleep trends.

  - **`get_fitness_age_tool`** — long-term base-building compass. Weekly-sampled
    fitness age, chronological age, and achievable fitness age from the FitnessAge
    measurement. Computes fitness_age_gap (biological vs actual) and
    improvement_potential (current vs achievable). Includes period trends.

- **Enriched existing normalisers** — high-value fields previously discarded by
  `normalise_activity()`, `normalise_daily_stats()`, and `normalise_sleep()` are
  now surfaced by all tools that use them:

  - `normalise_activity()` now includes `training_load`, `aerobic_training_effect`,
    and `anaerobic_training_effect` (affects `get_last_activity`,
    `get_recent_activities`, `get_activity_details`, `get_personal_records`).

  - `normalise_daily_stats()` now includes 14 previously-discarded fields:
    `sedentary_hours`, `active_hours`, `highly_active_hours`, `sleeping_hours`,
    `bmr_kcal`, `body_battery_during_sleep`, `activity_stress_min`,
    `activity_stress_pct`, `total_stress_min`, `stress_pct`,
    `uncategorized_stress_min`, `floors_descended`, `floors_ascended_meters`,
    `floors_descended_meters` (affects `get_daily_recovery`,
    `get_stress_body_battery`).

  - `normalise_sleep()` now includes `highest_respiration`, `lowest_respiration`,
    and `highest_spo2` (affects `get_daily_recovery`).

- **`compute_trend()` extracted to `utils.py`** — the trend computation function
  (compare newer half vs older half of a value series) is now a shared utility.
  Used by `get_stress_body_battery`, `get_sleep_physiology`,
  `get_daily_energy_balance`.

- **New environment variables** for schema overrides (all commented out in
  `.env.example` — defaults match standard garmin-grafana):
  - `MEASUREMENT_SLEEP_INTRADAY`, `FIELD_SLEEP_HR`, `FIELD_SLEEP_HRV`,
    `FIELD_SLEEP_RESPIRATION`, `FIELD_SLEEP_SPO2`, `FIELD_SLEEP_STRESS`,
    `FIELD_SLEEP_BODY_BATTERY`, `FIELD_SLEEP_RESTLESS`
  - `FIELD_TRAINING_LOAD`, `FIELD_AEROBIC_TE`, `FIELD_ANAEROBIC_TE`
  - `FIELD_SEDENTARY_SECONDS`, `FIELD_ACTIVE_SECONDS`,
    `FIELD_HIGHLY_ACTIVE_SECONDS`, `FIELD_SLEEPING_SECONDS`, `FIELD_BMR_KCAL`,
    `FIELD_BB_DURING_SLEEP`, `FIELD_ACTIVITY_STRESS_DUR`,
    `FIELD_ACTIVITY_STRESS_PCT`
  - `MEASUREMENT_FITNESS_AGE`, `FIELD_FITNESS_AGE`, `FIELD_CHRONOLOGICAL_AGE`,
    `FIELD_ACHIEVABLE_FITNESS_AGE`

- **`garmin_coaching_advice` field** — `get_training_status_tool` now decodes the
  compact Garmin FIT SDK `trainingStatusFeedbackPhrase` code (e.g. `"PRODUCTIVE_6"`)
  into a human-readable coaching string (e.g. `"Primarily aerobic training"`).
  Uses the FIT SDK 21.x `training_status_feedback_phrase` enum (6 phrases: indices
  0–6). Gracefully returns `null` for unrecognised codes. Allows LLM-based coaching
  agents to access Garmin's Firstbeat algorithm insights alongside raw training
  loads and metrics.

### Changed

- **Replaced FastAPI with a plain Starlette `Router` as the root ASGI app** — the
  server no longer depends on FastAPI. `/health` is a lightweight Starlette route
  backed by `starlette.responses.JSONResponse`. The `/sse` and `/messages/` handlers
  are raw ASGI callables that own the full response lifecycle, eliminating all
  "response already completed" runtime errors that occurred when the SSE transport
  and FastAPI both tried to send a response.

- **SSE and Streamable HTTP always active simultaneously** — both transports are mounted
  in a single `Router` at startup and active on the same port. `MCP_TRANSPORT` only
  needs to be set for stdio (subprocess) clients; HTTP deployments require no transport
  configuration at all.

### Fixed

- **`GET /sse` returning 404** — Starlette's `Mount` path-regex requires a sub-path
  after the mount point, so `Mount("/sse")` silently fell through to the `Mount("/")`
  catch-all. Fixed by registering the SSE route as a `Route` (exact-path matching) with
  its `.app` overridden to the raw ASGI callable, bypassing `Route.__init__`'s
  `request_response()` wrapping.

- **`POST /messages/?session_id=...` returning 404** — same root cause as the `/sse`
  issue above, resolved together in the `Router` refactor.

## [1.2.0] - 2026-03-21

### Added

- **`get_training_status_tool`** — new MCP tool (11th) exposing Garmin Training
  Status and Training Readiness data from InfluxDB.
  - Queries two measurements in parallel via `asyncio.gather()`:
    - `TrainingStatus` — acute load, chronic load, ACWR, fitness trend, and
      training status label (e.g. `"PRODUCTIVE_6"`).
    - `TrainingReadiness` — readiness score (0–100), description, sleep score,
      HRV ratio, recovery time, stress history, and activity history.
  - **Fully graceful fallback:** both query functions are Tier-2 (non-fatal). If
    either measurement is absent (e.g. `TrainingReadiness` requires
    garmin-grafana v0.4.0+), the field returns `null` plus a human-readable
    `data_note` or `training_readiness_note`. The server never crashes.
  - Confirmed `TrainingStatus` schema against live InfluxDB: fields verified as
    `trainingStatus` (int enum), `trainingStatusFeedbackPhrase` (string),
    `dailyTrainingLoadAcute`, `dailyTrainingLoadChronic`,
    `dailyAcuteChronicWorkloadRatio`, `acwrPercent`, `fitnessTrend`,
    `maxTrainingLoadChronic`, `minTrainingLoadChronic`.
  - New normaliser functions in `influx.py`: `_normalise_training_status()` and
    `_normalise_training_readiness()`, both using `pick()` with camelCase-first
    field candidates and env-var-overridable defaults.
  - New query functions in `influx.py`: `query_latest_training_status()` and
    `query_latest_training_readiness()` (both non-fatal: catch all exceptions,
    return `None` on empty result or DB error).
  - New tool module: `tools/training_status.py`.
  - Registered in `server.py` as the 11th MCP tool.
  - Added to `test_tools.py` integration test (test 10/10).

- **New environment variables** for Training Status schema overrides (all
  commented out in `.env.example` — defaults match the standard garmin-grafana
  schema and require no changes for most users):
  - `MEASUREMENT_TRAINING_STATUS` (default: `TrainingStatus`)
  - `MEASUREMENT_TRAINING_READINESS` (default: `TrainingReadiness`)
  - `FIELD_TRAINING_STATUS_CODE` (default: `trainingStatus`)
  - `FIELD_TRAINING_STATUS_LABEL` (default: `trainingStatusFeedbackPhrase`)
  - `FIELD_ACUTE_LOAD` (default: `dailyTrainingLoadAcute`)
  - `FIELD_CHRONIC_LOAD` (default: `dailyTrainingLoadChronic`)
  - `FIELD_LOAD_BALANCE_RATIO` (default: `dailyAcuteChronicWorkloadRatio`)
  - `FIELD_ACWR_PERCENT` (default: `acwrPercent`)
  - `FIELD_FITNESS_TREND` (default: `fitnessTrend`)
  - `FIELD_READINESS_SCORE` (default: `trainingReadinessScore`)
  - `FIELD_READINESS_LABEL` (default: `trainingReadinessDescription`)

## [1.1.0] - 2026-03-20

### Highlights

- **FIX:** Removed dangerous distance/duration heuristics, replacing them with strict SI unit divisions to resolve the phantom PR bug.
- **FEAT:** Added `highest_max_power` personal record via memory-safe, server-side `MAX()` aggregate.
- **DOCS:** Added explicit tool documentation instructing LLMs that Normalized Power (NP) cannot be calculated, preventing OOM hallucinations.

### Changed

- **Expanded sport type support** — `get_recent_activities` and
  `get_training_zones` now accept any Garmin sport type string (e.g.
  "hiking", "trail_running", "strength_training"), not just the
  previously hardcoded set of "running", "cycling", and "swimming".
  The special value "all" still means "no filter".
  - Removed hardcoded validation gates in `tools/activity.py` and
    `tools/fitness.py`.
  - Centralised pace-vs-speed sport set as `PACE_SPORTS` constant in
    `influx.py`, used by both `normalise_activity()` and `normalise_lap()`.
  - Added `trail_running` and `trail running` to the pace sports set.
  - Updated MCP tool docstrings in `server.py` to document arbitrary
    sport type support.

- **Regex-based sport filtering** — InfluxQL and Flux queries now use
  regex matching (`=~ /.*{sport_type}.*/`) instead of strict equality
  for sport_type filtering. This catches sub-sports automatically (e.g.
  filtering by "cycling" also matches "indoor_cycling", "road_biking").
  Post-fetch filtering in `tools/fitness.py` uses substring matching
  for consistency.

### Fixed

- **Unit conversion heuristics removed** — `normalise_activity()` and
  `normalise_lap()` had heuristics that treated small raw values as "already
  converted" (distance < 500 → assumed km, duration < 300 → assumed minutes).
  Since garmin-grafana always stores distance in metres and duration in seconds,
  short activities (e.g. a 230-metre ride) were reported with wildly inflated
  values (230 km). Conversions are now unconditional: always divide by 1000 for
  distance, always divide by 60 for duration.

- **`longest_duration` personal record used elapsed time instead of moving time**
  — paused activities (e.g. a ride with a 12-hour cafe stop) inflated the record.
  Now uses `moving_duration_minutes` (from `movingDuration`) which excludes pauses.

- **Walk and hiking activities now correctly suppress speed** —
  `normalise_activity()` had an inconsistency where walk/hiking got
  pace (min/km) but also kept speed (km/h). Now uses the unified
  `PACE_SPORTS` constant, matching the existing `normalise_lap()` behavior.

- **`_get_sport()` field priority mismatch** — `tools/fitness.py` used
  a different field lookup order (`activityType` first) than
  `normalise_activity()` (`sport_type` first), which could produce
  different sport type strings for the same row. Now uses `pick()` with
  the same priority order.

- **Sport type query injection prevention** — added `sanitize_sport_type()`
  in `influx.py` that validates user-provided sport strings before
  interpolation into InfluxQL/Flux queries. Only alphanumeric characters,
  spaces, underscores, and hyphens are allowed.

- **CI:** Fixed version extraction in `.github/workflows/auto-tag-on-merge.yml`
  — the workflow used `${{ }}` expression syntax for bash parameter
  expansion (`#prefix`), which is not valid in GitHub Actions expressions.
  Now correctly assigns to a bash variable first and uses `${BRANCH#release/v}`.

### Added

- **`get_personal_records_tool`** — new MCP tool for all-time personal records
  per sport type. Uses a full scan of ActivitySummary with Python-side
  aggregation to find the best value for each metric (longest distance, longest
  duration, fastest pace/speed, top speed, highest HR, most calories, highest
  avg power) along with the **activity_id, date, and activity_name** of the
  record-setting activity. Pace/speed convention follows `PACE_SPORTS` (pace
  for running/swimming/walking/hiking, speed for cycling and other sports).
  - New query function in `influx.py`: `query_all_activities()`.
  - New tool module: `tools/records.py`.
  - Registered in `server.py` as the 10th MCP tool.
  - Added to `test_tools.py` integration test and `tests/test_normalizers.py`
    unit tests.

- **`moving_duration_minutes` field** added to `normalise_activity()` output —
  extracted from `movingDuration` / `moving_duration` in ActivitySummary.
  Represents actual moving time excluding pauses. All activity-level tool
  responses now include moving duration alongside elapsed duration.

- **Power/cadence backfill in `get_personal_records`** — `query_all_activities()`
  now bulk-fetches `Avg_Power` and `Avg_Cadence` from ActivityLap and computes
  duration-weighted averages per activity. Activities with power meter data (e.g.
  indoor trainer) now have `avg_power` and `avg_cadence` populated even
  though ActivitySummary lacks these fields. Adds `highest_avg_power` (watts)
  as a personal record metric.

- **`highest_max_power` personal record** — peak instantaneous power (watts) tracked
  across all activities via a server-side `MAX("Power")` aggregate on `ActivityGPS`.
  Lightweight: returns one row per activity, no raw samples transferred to Python.

- **`max_speed_kmh` field** added to `normalise_activity()` output — extracted
  from `maxSpeed` / `max_speed` / `enhanced_max_speed` in ActivitySummary.
  All activity-level tool responses now include top speed.

- **`activity_name` field** added to `normalise_activity()` output — extracted
  from `activityName` / `activity_name` / `name` in ActivitySummary.

- **`get_stress_body_battery_tool`** — new MCP tool for daily stress breakdown
  and body battery trend over 7–30 days. Returns per-day stress minutes
  (high/medium/low/rest) and body battery levels (at wake/high/low/drained/charged),
  plus summary averages and trend direction ("improving"/"declining"/"stable").
  - New tool module: `tools/stress.py`.
  - Registered in `server.py` as the 9th MCP tool.
  - Added to `test_tools.py` integration test.

- **Duration-weighted cadence/power backfill** in `get_activity_details` —
  `avg_cadence` and `avg_power` are now computed from ActivityLap data
  (weighted by lap duration) when ActivitySummary lacks these fields.

### Changed

- **Connection pooling** — `influx.py` now uses lazy thread-safe singletons
  (double-checked locking) instead of creating a new InfluxDB client on every
  query. Graceful cleanup via `atexit`. Removes all per-call `client.close()`
  patterns from `_v1_query`, `_v2_query`, `ping`, `query_field_keys`,
  `query_tag_keys`, and measurement-list helpers.

- **Async I/O** — all tool functions now wrap synchronous InfluxDB calls in
  `asyncio.to_thread()` to avoid blocking uvicorn's event loop. Independent
  queries parallelized with `asyncio.gather()` (fitness trend: 4 queries,
  activity detail: session+laps, schema: fields+tags, load: resting HR+HRV).

- **DRY refactor of `tools/detail.py`** — replaced ~65 lines of duplicated
  normalisation logic with a call to `influx.normalise_activity()` for base
  fields, overlaying detail-only extras (activity name, moving duration, max
  speed, lap count, location, description). Eliminates field-name candidate
  drift between the two code paths.

### Fixed

- **Multi-device row deduplication** — garmin-grafana writes one row per paired
  Garmin device (e.g. Edge 540 + Forerunner 165), causing doubled data. Added
  `_dedup_rows()` and `_dedup_laps()` helpers in `influx.py` that group rows by
  timestamp (and lap index for laps), keeping the row with the most populated
  fields. Applied to `query_activity_summary_by_id`,
  `query_activity_session_by_id`, `query_activity_laps_by_id`, and
  `query_daily_stats`.

- **`get_stress_body_battery` now includes today's partial data** — when DailyStats
  lacks today's row (common before end-of-day sync), the tool synthesises today's
  entry from `StressIntraday` and `BodyBatteryIntraday` measurements. Stress readings
  are categorised into Garmin's standard rest/low/medium/high buckets; body battery
  reports today's high, low, charged, and drained values. Each day now includes a
  `"source"` field (`"daily_stats"` or `"intraday"`) to distinguish complete vs
  partial data. `body_battery_at_wake` is `null` for intraday days (requires
  sleep-tracking context). New env vars: `MEASUREMENT_STRESS_INTRADAY`,
  `MEASUREMENT_BODY_BATTERY_INTRADAY`, `FIELD_STRESS_LEVEL`,
  `FIELD_BODY_BATTERY_LEVEL`.

## [1.0.0] - 2026-03-19

### Fixed

- **CI:** Prevent double Docker build on release — `.github/workflows/docker-publish.yml`
  now triggers only on pushed tags `v*.*.*` (and `workflow_dispatch`), and
  `docker/metadata-action` now applies both the semantic version tag and
  the `latest` tag when a `v*.*.*` tag is pushed. Updated
  `copilot-instructions.md` Release Management Workflow to clarify the change.


### Added

- **Automated GitHub Releases** — `docker-publish.yml` now triggers on `v*.*.*`
  tag pushes in addition to `main` branch pushes. Tag pushes build versioned
  Docker images (e.g. `:1.2.0`, `:1.2`) and create a GitHub Release with
  auto-generated release notes via `softprops/action-gh-release@v2`.
  Added "Release Management Workflow" section to `copilot-instructions.md`.

- **`pytest` test suite** — regression protection and upstream schema validation.
  - `tests/test_normalizers.py` — offline unit tests for `normalise_activity`,
    `normalise_daily_stats`, `normalise_sleep`, `normalise_lap`, and `utils.py`
    helpers (`pick`, `safe_float`, `safe_int`, `iso_week_label`,
    `week_start_from_label`). Covers edge cases: empty rows, zero-value zones,
    sentinel rows, camelCase/snake_case field variants, unit conversions.
  - `tests/test_live_schema.py` — live InfluxDB schema assertions. Verifies
    mandatory measurements exist and critical fields haven't been renamed.
    Auto-skipped when no DB connection is available.
  - `tests/conftest.py` — shared fixtures and `sys.path` setup.
  - Added `pytest>=8.0.0` and `pytest-asyncio>=0.23.0` to `requirements.txt`.
  - Added "Testing Requirements" section to `copilot-instructions.md`.
  - **CI:** GitHub Actions workflow (`.github/workflows/python-tests.yml`) runs
    offline unit tests on every PR targeting `development`.

- **`explore_schema_tool`** — new MCP tool for runtime InfluxDB schema
  introspection. Call with no arguments to list all measurements; call with a
  measurement name to get exact field names, types, and tag keys.  AI agents
  should use this tool to verify field names before building queries.
  - New query functions in `influx.py`: `query_field_keys()`, `query_tag_keys()`
    (InfluxQL v1 and Flux v2 support).
  - New tool module: `tools/schema.py`.

### Changed

- **Branch model now uses `development` as the base branch** — feature branches
  are checked out from `development` and PRs target `development`.  Merges into
  `main` only happen for batch releases (triggering the Docker image build).
  Updated `copilot-instructions.md` accordingly.

### Fixed

- **Sentinel "No Activity" rows no longer leak into tool responses** — `query_last_activity()`
  now fetches up to 5 rows and skips rows where `sport_type` normalises to `"no activity"`,
  returning the first real activity. `query_recent_activities()` filters sentinel rows from
  the returned list before it reaches any tool. Both `get_last_activity` and
  `get_recent_activities` / `get_weekly_load_summary` subsequently receive clean data.

- **`duration_minutes` now populated for all activities** — `normalise_activity()` was
  missing the camelCase field variants used by garmin-grafana (`elapsedDuration`,
  `movingDuration`, `totalElapsedTime`). The `pick()` call now tries these names first,
  so elapsed duration converts correctly from seconds to minutes.

- **`avg_resting_hr` and `hrv_weekly_avg` now populated in weekly tools** — the default
  field names `FIELD_RESTING_HR` and `FIELD_HRV` were `resting_hr` and `hrv5MinHigh`
  respectively, but the actual garmin-grafana field names are `restingHeartRate` and
  `hrvValue`. Defaults corrected in `influx.py`; `.env.example` updated to match.
  Existing deployments must update `FIELD_RESTING_HR=restingHeartRate` and
  `FIELD_HRV=hrvValue` in their `.env` and redeploy.

- **`zone_N_pct` is now `null` when `zone_N_minutes` is `null`** — previously, minutes
  for a zero-time zone were `null` (via `0.0 or None`) but the percentage was `0.0`,
  an inconsistent pair. The `_zone_pct()` helper in both `normalise_activity()` and
  `tools/detail.py` now returns `null` when the per-zone value is zero or absent.

- **`elevation_gain_m` now picks up `totalAscent`** — garmin-grafana stores this field
  as `totalAscent` (camelCase); added as first candidate in the `pick()` call inside
  `normalise_activity()`.

### Added

- **`test_tools.py`** — standalone validation script that calls all seven MCP tool
  functions directly (no HTTP layer) and prints the full JSON response or any traceback
  to stdout. Useful for verifying InfluxDB schema field names against live data.

### Changed

- **Sensible defaults for zero-config Docker deployment** — fix
  `MEASUREMENT_ACTIVITIES` default from `Activities` → `ActivitySummary`,
  `MEASUREMENT_RESTING_HR` default from `RestingHeartRate` → `DailyStats`, and
  `MEASUREMENT_HRV` default from `HRV` → `HRV_Intraday` in `influx.py` to
  match the standard garmin-grafana schema. Users pulling the pre-built GHCR
  image no longer need to provide any schema environment variables.

### Added

- **Quick Start (Docker Compose) section** in `README.md` — copy-pasteable
  `docker-compose.yml` snippet using the public GHCR image with an inline
  `environment:` block. Lists required variables (URL, credentials, database)
  and optional schema overrides (measurement and field names, commented out).

- **HR zone percentages** across all tools that return zone data:
  - `get_recent_activities` / `get_last_activity` — `normalise_activity()` now
    returns an `hr_zones` object with `zone_N_minutes` **and** `zone_N_pct`
    (percentage of total zone time) for zones 1–5. `hr_zones` is `null` when
    no zone data is present for that activity.
  - `get_activity_details` — `hr_zones` now includes `zone_N_pct` alongside
    the existing `zone_N_minutes` fields, with a stable shape (null values)
    even when no zone data was recorded.

- **CI:** Add GitHub Actions workflow to build and push the Docker image
  to GitHub Container Registry (`.github/workflows/docker-image.yml`).
  This introduced the first automated image build and push.

- **CI:** Remove duplicate `docker-image.yml` workflow in favor of a
  single consolidated `docker-publish.yml` workflow (multi-arch build,
  metadata tags, manual dispatch). The repository now builds and pushes
  images using `.github/workflows/docker-publish.yml`.

## [0.1.0] - 2025-03-18

### Added

- **MCP server** with streamable-HTTP transport (SSE fallback for older `mcp` versions).
- **7 MCP tools** exposing Garmin training data from InfluxDB:
  - `get_last_activity` — most recent activity with full metrics.
  - `get_recent_activities` — activities over N days with summary aggregates.
  - `get_weekly_load_summary` — ISO-week training volume, resting HR, and HRV.
  - `get_daily_recovery` — sleep quality + daily health merged by date.
  - `get_activity_details` — HR zones, training effect, and per-lap splits.
  - `get_fitness_trend` — VO2max, race predictions, weight, resting HR over weeks.
  - `get_training_zones` — HR zone distribution and polarization analysis.
- **`/health` endpoint** returning InfluxDB status, last activity timestamp, and available measurements.
- **InfluxDB v1 and v2 support** — query layer auto-selects InfluxQL or Flux.
- **Fully configurable schema** — all measurement and field names overridable via environment variables.
- **Normalizer functions** handling garmin-grafana field-name variations across versions.
- **Docker deployment** with `docker-compose.yml` joining the existing `garmin-grafana_default` network.
- **DNS-rebinding protection** configurable via `ALLOWED_HOSTS`.
- **Startup banner** with InfluxDB connection status and endpoint URLs.

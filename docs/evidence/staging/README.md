# Staging evidence: SmokeSense running live

Captured from the public staging site on **2026-12-28, 05:32-05:36 UTC** (Dec 27, evening PST),
before shutting it down. Hosting was only planned through the capstone
([scope](../../scope.md), section 5). The address was `https://100-58-29-47.sslip.io`.

> Forecasts are experimental model estimates, not official warnings.

![Demo: switching forecast horizons, then looking up a Fresno ZIP code](demo.gif)

[Higher-quality video (MP4, 18 s)](demo.mp4)

## What was running

At capture time, `/api/v1/meta` reported `mock_mode: false` and `forecast_stale: false`
([saved response](api/meta.json)):

| | |
|---|---|
| Model | `baseline/v2`, status `production` |
| Latest forecast | issued 2026-12-28 04:00 UTC, for 1, 3, 6, 12 and 24 h ahead |
| Forecast coverage | 120 monitors, interpolated to a 2,950-cell, 12.5 km California grid |
| Live inputs on the map | 120 NASA FIRMS fire detections (72 h), 116 PM2.5 sensors, 97 NWS wind stations |

## Screenshots

| 24 h forecast | ZIP lookup |
|---|---|
| ![Statewide 24-hour forecast map](02-map-24h.jpg) | ![Forecast for ZIP 93721 at five horizons](03-zip-forecast.jpg) |

| 1 h forecast | API docs |
|---|---|
| ![Statewide 1-hour forecast map](01-map-1h.jpg) | ![OpenAPI documentation page](04-api-docs.jpg) |

<img src="05-mobile.jpg" alt="Mobile layout" width="280">

The numbers in the ZIP screenshot match the [saved API response](api/forecast-point-93721.json).

## How it ran

```
Browser ──HTTPS──> Caddy ─┬─> React + MapLibre frontend
                          └─> FastAPI backend ──> Neon (PostgreSQL + PostGIS)
Celery worker + beat ── hourly: check ingest → features → predict → interpolate → finish
Model registry: S3        CI/CD: GitHub Actions → GHCR → AWS Lightsail
```

One AWS Lightsail VM, defined in Terraform, at about $10-13/month (the earlier ECS/Fargate design
was estimated at about $90/month). Details: [staging runbook](../../ops/staging.md),
[pipeline](../../ops/forecast-pipeline.md).

## Reliability and deploys

- **563 consecutive hourly forecasts succeeded**, from 2026-12-04 18:00 to 2026-12-28 04:00 UTC, with no
  missed hour, all from `baseline/v2`. A run took 19 s (median). Source: the exported
  [run history](pipeline_runs.csv).
- Before that, the pipeline did not work on staging: all 598 runs from 2026-11-09 20:00 to
  2026-12-04 17:00 UTC failed. Vuong Nguyen fixed it on 2026-12-04, and every hour since has succeeded.
  The failed runs are included in the same file.
- The Phase 3 gate (at least 24 consecutive runs) was checked on 2026-12-08
  ([issue #61](https://github.com/victornguyen247/SmokeSense-wildfire-smoke-prediction/issues/61)).
- The alert path was tested end to end the same day with cut-offs temporarily lowered: subscribe,
  confirm, one alert email, unsubscribe. Mail was captured in Mailpit, not delivered
  ([issue #116](https://github.com/victornguyen247/SmokeSense-wildfire-smoke-prediction/issues/116)).
- Every run of the deploy workflow (times in UTC; GitHub deletes old logs, so they are listed here):

| Started | Commit | Trigger | Result |
|---|---|---|---|
| 2026-11-03 19:32 | `3a46e6a` | push | failed (dependency conflict, fixed in #98 and #99) |
| 2026-11-04 00:04 | `ce5c947` | push | success |
| 2026-11-09 20:01 | `575df16` | push | success |
| 2026-11-15 07:30 | `76a27ed` | push | success |
| 2026-12-01 21:11 | `e66a813` | push | success |
| 2026-12-01 22:06 | `3994b62` | push | success |
| 2026-12-04 16:43 | `3994b62` | manual | success |
| 2026-12-08 19:47 | `57db50c` | push | success |

## Model experiments (extended ML-01)

By Vuong Nguyen: [notebook with code, charts and results](../../../backend/ml/notebooks/ML01_Extended_Experiments.ipynb).
It is separate from the team's [ML-01 baseline notebook](../../../backend/ml/notebooks/ML01_Baselines.ipynb),
by Miaoqing Wang. The extended experiments compared 11 forecasters on 141,954 rows from 13 wildfire
event groups (2016-2024), split by time and event: linear, ridge, decision tree, XGBoost and LSTM, with
and without engineered fire, wind and time features. They are **separate from the live model**,
`baseline/v2` ([model card](../../models/baseline_v2.md)).

![Scoreboard of 11 models on the held-out test events](ml-model-scoreboard.png)

On the held-out 2024 events, XGBoost with the full feature set had the lowest error, pooled over all horizons:

| Check | Model MAE | Persistence MAE | Improvement |
|---|---:|---:|---:|
| As run in the notebook | 4.35 | 5.30 | 18.1% |
| Rerun without look-ahead in data cleaning, same settings | 4.54 | 5.52 | 17.8% |

MAE is in µg/m³. The notebook filled gaps before splitting the data, which could use later readings. The
rerun uses no such filling and keeps only rows with a real recent PM2.5 reading, so its row count differs
(30,922 against 34,484).

Lower average error did not mean better alerts: at 35.5 µg/m³ this model caught 14% of unhealthy hours, against 31%
for persistence. Validation was also small (1.9% of rows).

## Shutdown

- Alert subscriber data: 0 rows left, checked by Vuong Nguyen before shutdown (reported 2026-12-28).

## Limits

- This is a snapshot plus the records above, not a measured uptime figure.
- The capture was on a mostly clean-air day, so it does not show a major smoke event.
- Model accuracy, including where it loses to persistence: [model card](../../models/baseline_v2.md),
  [error analysis](../../ml/error-analysis.md).

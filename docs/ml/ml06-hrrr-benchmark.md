# ML-06: HRRR-Smoke benchmark (PE-004)

**Status:** Five-horizon, four-issue-times-per-day retrospective benchmark completed. Analysis only: no serving code or models are changed.

## Objective

Compare SmokeSense baseline_v2 out-of-fold (OOF) PM2.5 predictions, persistence, and HRRR-Smoke near-surface smoke mass density at common forecast points and target times. This is an exploratory, geographically limited comparison, **not** a like-for-like evaluation of two identical PM2.5 prediction targets.

## Data and evaluation design

- **Pilot event:** PE-004; forecast issue dates 2024-07-24 through 2024-10-24 (inclusive), UTC.
- **Forecast horizons:** 1, 3, 6, 12, and 24 hours; **issue hours:** 00, 06, 12, 18 UTC only.
- **Locations:** three matched AirNow forecast points near the event, matched to their own target monitors (`forecast_point_id == target_monitor_id`). Rows with missing targets or predictions were excluded.
- **SmokeSense data:** `backend/data/datasets/smokesense_v1/data.parquet`, joined 1:1 to `backend/data/models/baseline_v2/oof_predictions.parquet` on `forecast_point_id`, `issue_time`, and `horizon_hours`.
- **HRRR source:** University of Utah HRRR Zarr archive, `sfc/YYYYMMDD/YYYYMMDD_HHz_fcst.zarr/8m_above_ground/MASSDEN/8m_above_ground/MASSDEN`; closest spatial HRRR cell via its grid index.
- **Temporal matching:** For each SmokeSense issue time *t*, select an HRRR initialization at *t − 6 hours*. Extract forecast lead **F(6 + horizon)**, so HRRR and SmokeSense share a target time. HRRR archive forecast arrays begin at F01, making zero-based index `lead − 1`.
- **Forecast availability:** The six-hour lag is a conservative **selection assumption**, chosen to avoid using an HRRR initialization later than the SmokeSense issue. The archive documentation says recent files are *typically* available three hours after initialization; historical publish timestamps were **not verified**, so this is not a formal proof against availability leakage.
- **Units:** HRRR `MASSDEN` near-surface smoke mass density is kg/m³ for 2024 data; multiply by 10^9 to express µg/m³. The University of Utah documentation records the smoke-unit correction on 2021-12-21.
- **Metrics:** paired MAE and RMSE (µg/m³); exceedance precision, recall and F1 at measured/predicted values ≥35.5 µg/m³. A zero predicted-positive count yields undefined precision.

## Benchmark metrics

Each row compares the three models using the **same matched target observations** within that horizon. The number of rows varies slightly across horizons.

**Exceedance metrics in this table use a fixed 35.5 µg/m³ alarm cut-off for every model.** In service, baseline_v2 alarms at per-horizon cut-offs from `data/models/baseline_v2/release.json` (1/3/6/12/24 h: 35.5/29.5/25.5/21.5/20.0 µg/m³), which raises its recall; see [error-analysis.md](error-analysis.md) for the served-cut-off comparison across all 20 events. MAE and RMSE do not depend on the cut-off.

| Horizon | N | Observed ≥35.5 | Model | MAE ↓ | RMSE ↓ | Precision ↑ | Recall ↑ | F1 ↑ |
|---:|---:|---:|---|---:|---:|---:|---:|---:|
| 1h | 1,027 | 23 | SmokeSense v2 | 3.902 | 15.343 | 0.714 | 0.435 | 0.541 |
| 1h | 1,027 | 23 | Persistence | 4.125 | 14.372 | 0.478 | 0.478 | 0.478 |
| 1h | 1,027 | 23 | HRRR-Smoke | 7.514 | 20.516 | 0.444 | 0.174 | 0.250 |
| 3h | 1,016 | 21 | SmokeSense v2 | 4.278 | 16.022 | 0.556 | 0.238 | 0.333 |
| 3h | 1,016 | 21 | Persistence | 4.721 | 13.363 | 0.348 | 0.381 | 0.364 |
| 3h | 1,016 | 21 | HRRR-Smoke | 7.715 | 20.027 | 0.222 | 0.095 | 0.133 |
| 6h | 1,020 | 23 | SmokeSense v2 | 4.605 | 13.844 | 0.667 | 0.174 | 0.276 |
| 6h | 1,020 | 23 | Persistence | 5.256 | 14.182 | 0.261 | 0.261 | 0.261 |
| 6h | 1,020 | 23 | HRRR-Smoke | 6.943 | 14.780 | 0.429 | 0.130 | 0.200 |
| 12h | 1,016 | 23 | SmokeSense v2 | 4.741 | 14.328 | 0.500 | 0.043 | 0.080 |
| 12h | 1,016 | 23 | Persistence | 6.039 | 17.149 | 0.217 | 0.217 | 0.217 |
| 12h | 1,016 | 23 | HRRR-Smoke | 7.324 | 17.288 | 0.250 | 0.043 | 0.074 |
| 24h | 1,011 | 23 | SmokeSense v2 | 5.077 | 14.383 | 0.167 | 0.043 | 0.069 |
| 24h | 1,011 | 23 | Persistence | 5.930 | 16.690 | 0.174 | 0.174 | 0.174 |
| 24h | 1,011 | 23 | HRRR-Smoke | 7.319 | 16.096 | 0.667 | 0.087 | 0.154 |

## Interpretation

SmokeSense v2 has the lowest MAE at all five horizons in this PE-004 sampling design. It also has the lowest RMSE at 6, 12 and 24 hours, but persistence has lower RMSE at 1 and 3 hours. Concentration-error performance does **not** imply strong elevated-PM2.5 detection: at the fixed 35.5 cut-off, SmokeSense v2 recall drops from 10/23 (43.5%) at 1 hour to 1/23 (4.3%) at 12 and 24 hours. Persistence has higher recall than SmokeSense at each of 1, 3, 6, 12 and 24 hours in these samples. With just 21–23 positive observations per horizon, rare-event metrics are sensitive to small count changes.

## Scientific and methodological limitations

1. **Different physical targets.** HRRR-Smoke `MASSDEN` estimates smoke-associated near-surface mass density, while AirNow PM2.5 monitors observe particulate matter from smoke and non-smoke sources. Direct error comparison is informative but not an apples-to-apples benchmark; HRRR may underpredict total PM2.5 for reasons outside smoke model skill.
2. **Event/site scope.** The reported results cover one pilot event and three same-monitor locations, not every SmokeSense pilot event or a representative nationwide sample.
3. **Issue-hour selection.** Four UTC issue hours are evaluated per day; 1,020 matched six-hour observations are a subset of the previously identified 5,947 eligible same-monitor six-hour rows.
4. **Availability timing.** HRRR init = issue − 6h, with a nominal three-hour publication buffer. Exact historical product availability was not audited. Reproducibility of our alignment should not be described as proof that it was operationally available at each issue timestamp.
5. **Spatial/temporal representation.** Nearest-grid-cell smoke estimates are compared with point-based AirNow observations. Gridded smoke fields and local station PM2.5 have different spatial support.
6. **Uncertainty.** No confidence intervals, clustering adjustment, season-wide significance tests, or sensitivity analysis for alternative HRRR initialization delays have yet been performed.

## Reproduction

From the repository's `backend` directory, using the existing virtual environment:

```cmd
python -m scripts.run_ml06_benchmark --start 2024-07-24 --end 2024-10-24 --horizon 1
python -m scripts.run_ml06_benchmark --start 2024-07-24 --end 2024-10-24 --horizon 3
python -m scripts.run_ml06_benchmark --start 2024-07-24 --end 2024-10-24 --horizon 6
python -m scripts.run_ml06_benchmark --start 2024-07-24 --end 2024-10-24 --horizon 12
python -m scripts.run_ml06_benchmark --start 2024-07-24 --end 2024-10-24 --horizon 24
python -m scripts.run_ml06_report
python -m pytest tests/test_ml06_benchmark_outputs.py
```

All commands above run from `backend`. The test uses existing five-horizon matched and metric CSV files.

- Extraction: `backend/scripts/run_ml06_benchmark.py`.
- Output CSVs: `backend/data/release/ml06_analysis/metrics_PE-004_h{1,3,6,12,24}_2024-07-24_2024-10-24.csv` and corresponding `matched_*.csv` files.
- New report script: `backend/scripts/run_ml06_report.py`.
- Generated summary: `backend/data/release/ml06_analysis/figures/ml06_hrrr_benchmark_summary.csv`.
- Figures: `backend/data/release/ml06_analysis/figures/ml06_hrrr_mae_by_horizon.png` and `ml06_hrrr_recall_by_horizon.png`.
- HRRR compressed chunk cache: user home directory `~/.cache/smokesense_ml06_hrrr` (not intended for Git).

The report script recomputes all metrics from the matched CSV, checks unique forecast keys and time alignment, and raises errors if saved metrics disagree; it does not overwrite input data or retrain models.

## Sources

- University of Utah, HRRR Zarr variable list (smoke units and variable definition): https://mesowest.utah.edu/html/hrrr/zarr_documentation/html/zarr_variables.html
- University of Utah, Accessing and Reading Zarr (forecast files F01–F48): https://mesowest.utah.edu/html/hrrr/zarr_documentation/html/zarr_HowToDownload.html
- University of Utah HRRR archive (typical ~3h availability): https://mesowest.utah.edu/html/hrrr/
- NOAA/NWS Service Change Notice for smoke units: https://preview.weather.gov/media/notification/pdf2/scn21-86rap_and_hrr_smoke_units_change_aab.pdf


"""ML-06: Reproducible HRRR-Smoke benchmark for PE-004.

Run from backend:

    python -m scripts.run_ml06_benchmark

Expand dates:

    python -m scripts.run_ml06_benchmark --start 2024-07-30 --end 2024-07-31

This script does not modify the source Parquet files.
HRRR smoke units and availability delay remain provisional.
"""

import argparse
import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

import numcodecs
import numpy as np
import pandas as pd
import pyproj
import zarr
from fsspec.implementations.http import HTTPFileSystem


DATA = Path("data/datasets/smokesense_v1/data.parquet")
PRED = Path("data/models/baseline_v2/oof_predictions.parquet")

OUTPUT_DIR = Path("data/release/ml06_analysis")

# Keep raw HRRR data outside the Git repository.
CACHE_DIR = (
    Path.home() / ".cache" / "smokesense_ml06_hrrr"
)

BASE = "https://hrrrzarr.s3.amazonaws.com"
GRID_INDEX = f"{BASE}/grid/HRRR_chunk_index.zarr"

KEY = [
    "forecast_point_id",
    "issue_time",
    "horizon_hours",
]

THRESHOLD = 35.5
AVAILABILITY_DELAY_HOURS = 3
RUN_OFFSET_HOURS = 6


def parse_args():
    parser = argparse.ArgumentParser(
        description="ML-06 HRRR-Smoke benchmark"
    )

    parser.add_argument(
        "--start",
        default="2024-07-30",
    )
    parser.add_argument(
        "--end",
        default="2024-07-30",
    )
    parser.add_argument(
        "--event",
        default="PE-004",
    )
    parser.add_argument(
        "--horizon",
        type=int,
        default=6,
    )
    parser.add_argument(
        "--hours",
        nargs="+",
        type=int,
        default=[0, 6, 12, 18],
    )

    return parser.parse_args()


def read_json(url):
    with urlopen(url, timeout=40) as response:
        return json.load(response)


def download_bytes(url):
    with urlopen(url, timeout=90) as response:
        return response.read()


def load_rows(args):
    dataset = pd.read_parquet(DATA)
    predictions = pd.read_parquet(PRED)

    for frame in (dataset, predictions):
        frame["issue_time"] = pd.to_datetime(
            frame["issue_time"],
            utc=True,
        )

        if frame.duplicated(KEY).any():
            raise ValueError(
                "Duplicate forecast keys detected"
            )

    dataset["target_time"] = pd.to_datetime(
        dataset["target_time"],
        utc=True,
    )

    merged = dataset.merge(
        predictions[
            KEY + ["v2", "persistence"]
        ],
        on=KEY,
        validate="one_to_one",
    )

    start = pd.Timestamp(
        args.start,
        tz="UTC",
    )

    end = pd.Timestamp(
        args.end,
        tz="UTC",
    ) + pd.Timedelta(days=1)

    if end <= start:
        raise ValueError(
            "End date must not precede start date"
        )

    if any(hour < 0 or hour > 23 for hour in args.hours):
        raise ValueError(
            "Issue hours must be between 0 and 23"
        )

    mask = (
        (merged["pilot_event_id"] == args.event)
        & (merged["horizon_hours"] == args.horizon)
        & (merged["issue_time"] >= start)
        & (merged["issue_time"] < end)
        & (
            merged["issue_time"].dt.hour.isin(
                args.hours
            )
        )
        & (
            merged["forecast_point_id"]
            == merged["target_monitor_id"]
        )
    )

    rows = merged.loc[mask].dropna(
        subset=[
            "target_pm25",
            "v2",
            "persistence",
            "location_lat",
            "location_lon",
        ]
    ).copy()

    rows = rows.sort_values(
        ["issue_time", "forecast_point_id"]
    ).reset_index(drop=True)

    expected_target = (
        rows["issue_time"]
        + pd.to_timedelta(
            rows["horizon_hours"],
            unit="h",
        )
    )

    if not (
        rows["target_time"] == expected_target
    ).all():
        raise ValueError(
            "Forecast target timestamps do not match horizons"
        )

    return rows


def load_locations(rows):
    """Use the verified HRRR Zarr grid index."""

    crs = pyproj.CRS.from_proj4(
        "+proj=lcc "
        "+lat_1=38.5 "
        "+lat_2=38.5 "
        "+lat_0=38.5 "
        "+lon_0=-97.5 "
        "+a=6371229 "
        "+b=6371229 "
        "+units=m"
    )

    transformer = pyproj.Transformer.from_crs(
        "EPSG:4326",
        crs,
        always_xy=True,
    )

    fs = HTTPFileSystem()

    group = zarr.open_group(
        store=fs.get_mapper(GRID_INDEX),
        mode="r",
        zarr_format=2,
    )

    x_values = np.asarray(group["x"][:])
    y_values = np.asarray(group["y"][:])

    locations = {}

    unique_points = rows.drop_duplicates(
        subset=["forecast_point_id"]
    )

    for row in unique_points.itertuples():
        x, y = transformer.transform(
            row.location_lon,
            row.location_lat,
        )

        ix_global = int(
            np.abs(x_values - x).argmin()
        )

        iy_global = int(
            np.abs(y_values - y).argmin()
        )

        chunk_id = str(
            group["chunk_id"][
                ix_global,
                iy_global,
            ]
        )

        iy = int(
            group["in_chunk_y"][iy_global]
        )

        ix = int(
            group["in_chunk_x"][ix_global]
        )

        locations[row.forecast_point_id] = (
            chunk_id,
            iy,
            ix,
        )

        print(
            f"Grid {row.forecast_point_id}: "
            f"chunk={chunk_id}, y={iy}, x={ix}"
        )

    return locations


def get_hrrr_prefix(run):
    date = run.strftime("%Y%m%d")
    hour = run.strftime("%H")

    return (
        f"sfc/{date}/{date}_{hour}z_fcst.zarr/"
        "8m_above_ground/MASSDEN/"
        "8m_above_ground/MASSDEN"
    )


def get_metadata(prefix):
    return read_json(
        f"{BASE}/{prefix}/.zarray"
    )


def get_chunk(prefix, chunk_id, metadata):
    """Download once and cache the compressed chunk."""

    cache_name = (
        prefix.replace("/", "_")
        + "_0."
        + chunk_id
    )

    cache_file = CACHE_DIR / cache_name

    if cache_file.is_file():
        compressed = cache_file.read_bytes()
    else:
        url = (
            f"{BASE}/{prefix}/0.{chunk_id}"
        )

        compressed = download_bytes(url)

        CACHE_DIR.mkdir(
            parents=True,
            exist_ok=True,
        )

        cache_file.write_bytes(compressed)

    codec = numcodecs.get_codec(
        metadata["compressor"]
    )

    decoded = codec.decode(compressed)

    dtype = np.dtype(
        metadata["dtype"]
    )

    values = np.frombuffer(
        decoded,
        dtype=dtype,
    )

    chunks = tuple(metadata["chunks"])

    if values.size != int(np.prod(chunks)):
        raise ValueError(
            "HRRR chunk has unexpected size"
        )

    return values.reshape(
        chunks,
        order=metadata["order"],
    )


def get_smoke(
    values,
    metadata,
    lead,
    iy,
    ix,
):
    if not 1 <= lead <= metadata["shape"][0]:
        raise ValueError(
            f"Forecast lead {lead} unavailable"
        )

    raw = float(
        values[lead - 1, iy, ix]
    )

    fill = metadata["fill_value"]

    if (
        not np.isfinite(raw)
        or (fill is not None and raw == fill)
    ):
        return np.nan

    # PROVISIONAL: kg/m3 -> micrograms/m3.
    return raw * 1e9


def evaluate_model(frame, prediction_column):
    actual = frame["target_pm25"].to_numpy(
        dtype=float
    )

    predicted = frame[
        prediction_column
    ].to_numpy(dtype=float)

    n = len(actual)

    if n == 0:
        return None

    mae = float(
        np.mean(np.abs(actual - predicted))
    )

    rmse = float(
        np.sqrt(
            np.mean(
                (actual - predicted) ** 2
            )
        )
    )

    observed_positive = actual >= THRESHOLD
    predicted_positive = predicted >= THRESHOLD

    tp = int(
        np.sum(
            observed_positive & predicted_positive
        )
    )

    fp = int(
        np.sum(
            ~observed_positive & predicted_positive
        )
    )

    fn = int(
        np.sum(
            observed_positive & ~predicted_positive
        )
    )

    # Precision and recall are undefined if their
    # respective denominators are zero.
    precision = (
        tp / (tp + fp)
        if tp + fp > 0
        else None
    )

    recall = (
        tp / (tp + fn)
        if tp + fn > 0
        else None
    )

    f1 = (
        2 * tp / (2 * tp + fp + fn)
        if 2 * tp + fp + fn > 0
        else None
    )

    return {
        "model": prediction_column,
        "n": n,
        "observed_exceedances":
            int(observed_positive.sum()),
        "predicted_exceedances":
            int(predicted_positive.sum()),
        "mae": mae,
        "rmse": rmse,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tp": tp,
        "fp": fp,
        "fn": fn,
    }


def process(rows, locations):
    results = []

    # A fixed run offset is conservative for the
    # pilot, but actual archive publication timing
    # must be verified before final reporting.
    rows = rows.copy()

    rows["hrrr_run"] = (
        rows["issue_time"]
        - pd.Timedelta(
            hours=RUN_OFFSET_HOURS
        )
    )

    grouped = rows.groupby(
        "hrrr_run",
        sort=True,
    )

    total_runs = grouped.ngroups

    for run_number, (run, group) in enumerate(
        grouped,
        start=1,
    ):
        print(
            f"\nHRRR run {run_number}/{total_runs}: "
            f"{run}"
        )

        prefix = get_hrrr_prefix(run)

        metadata = None
        chunks = {}
        error_message = None

        try:
            metadata = get_metadata(prefix)

            print(
                "HRRR dtype:",
                metadata["dtype"],
            )

            # Read each chunk once per HRRR run.
            chunk_ids = {
                locations[point][0]
                for point in group[
                    "forecast_point_id"
                ]
            }

            for chunk_id in sorted(chunk_ids):
                print(
                    "Loading chunk:",
                    chunk_id,
                )

                chunks[chunk_id] = get_chunk(
                    prefix,
                    chunk_id,
                    metadata,
                )

        except (
            HTTPError,
            URLError,
            TimeoutError,
            OSError,
            ValueError,
            KeyError,
        ) as exc:
            error_message = (
                f"{type(exc).__name__}: {exc}"
            )

            print(
                "Archive error:",
                error_message,
            )

        for row in group.itertuples():
            target = pd.Timestamp(
                row.target_time
            )

            lead_hours = (
                target - run
            ).total_seconds() / 3600

            record = {
                "pilot_event_id":
                    row.pilot_event_id,
                "forecast_point_id":
                    row.forecast_point_id,
                "issue_time":
                    row.issue_time,
                "target_time":
                    target,
                "horizon_hours":
                    row.horizon_hours,
                "hrrr_run":
                    run,
                "hrrr_lead":
                    np.nan,
                "target_pm25":
                    row.target_pm25,
                "v2":
                    row.v2,
                "persistence":
                    row.persistence,
                "hrrr_smoke":
                    np.nan,
                "status":
                    "missing",
            }

            if error_message is not None:
                record["status"] = (
                    "archive_error"
                )

            elif (
                run
                + pd.Timedelta(
                    hours=AVAILABILITY_DELAY_HOURS
                )
                > row.issue_time
            ):
                record["status"] = (
                    "timing_violation"
                )

            elif not lead_hours.is_integer():
                record["status"] = (
                    "invalid_lead"
                )

            else:
                lead = int(lead_hours)
                record["hrrr_lead"] = lead

                chunk_id, iy, ix = locations[
                    row.forecast_point_id
                ]

                try:
                    smoke = get_smoke(
                        chunks[chunk_id],
                        metadata,
                        lead,
                        iy,
                        ix,
                    )

                    record["hrrr_smoke"] = smoke

                    record["status"] = (
                        "matched"
                        if np.isfinite(smoke)
                        else "missing_value"
                    )

                except (
                    ValueError,
                    IndexError,
                    KeyError,
                ) as exc:
                    record["status"] = (
                        "extraction_error"
                    )

                    print(
                        "Extraction error:",
                        exc,
                    )

            results.append(record)

    return pd.DataFrame(results)


def main():
    args = parse_args()

    print("ML-06 HRRR-Smoke benchmark")
    print("Event:", args.event)
    print("Start:", args.start)
    print("End:", args.end)
    print("Horizon:", args.horizon)
    print("Issue hours:", args.hours)

    rows = load_rows(args)

    print("\nEligible input rows:", len(rows))

    if rows.empty:
        raise ValueError(
            "No eligible forecast rows found"
        )

    locations = load_locations(rows)

    result = process(rows, locations)

    # Verify the known July 30 pilot anchor.
    anchor_id = (
        "airnow:805d0d7ed28ba75fa6006060"
    )

    anchor = result.loc[
        (
            result["forecast_point_id"]
            == anchor_id
        )
        & (
            result["issue_time"]
            == pd.Timestamp(
                "2024-07-30T00:00:00Z"
            )
        )
        & (
            result["horizon_hours"] == 6
        )
    ]

    if not anchor.empty:
        anchor_value = anchor.iloc[0][
            "hrrr_smoke"
        ]

        if not np.isclose(
            anchor_value,
            2.56,
            atol=0.01,
            rtol=0,
        ):
            raise ValueError(
                "Known pilot validation failed: "
                f"{anchor_value} != 2.56"
            )

        print(
            "\nKnown pilot anchor: PASSED"
        )

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    suffix = (
        f"{args.event}_h{args.horizon}_"
        f"{args.start}_{args.end}"
    )

    matched_path = (
        OUTPUT_DIR
        / f"matched_{suffix}.csv"
    )

    metrics_path = (
        OUTPUT_DIR
        / f"metrics_{suffix}.csv"
    )

    result.to_csv(
        matched_path,
        index=False,
    )

    paired = result.loc[
        (result["status"] == "matched")
        & result[
            [
                "target_pm25",
                "v2",
                "persistence",
                "hrrr_smoke",
            ]
        ].notna().all(axis=1)
    ].copy()

    print("\nExtraction status:")
    print(
        result["status"].value_counts().to_string()
    )

    print(
        "\nPaired evaluation rows:",
        len(paired),
    )

    print(
        "Observed exceedances in paired rows:",
        int(
            (
                paired["target_pm25"]
                >= THRESHOLD
            ).sum()
        ),
    )

    metrics = []

    for column in [
        "v2",
        "persistence",
        "hrrr_smoke",
    ]:
        metric = evaluate_model(
            paired,
            column,
        )

        if metric is not None:
            metrics.append(metric)

    if metrics:
        metric_frame = pd.DataFrame(metrics)

        metric_frame.to_csv(
            metrics_path,
            index=False,
        )

        print("\nBenchmark metrics:")
        print(
            metric_frame.to_string(
                index=False
            )
        )

        print(
            "\nSaved metrics:",
            metrics_path,
        )

    else:
        print(
            "\nNo paired rows available "
            "for evaluation."
        )

    print(
        "\nSaved matched forecasts:",
        matched_path,
    )

    print("\nBenchmark run completed.")


if __name__ == "__main__":
    main()

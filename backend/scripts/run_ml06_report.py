"""Generate/validate ML-06 benchmark tables and poster figures.

From the repository's backend directory:
    python -m scripts.run_ml06_report

Reads existing ML-06 CSV outputs. Does not download HRRR data, train models,
or modify baseline datasets or forecast extraction scripts.
"""

import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

HORIZONS = (1, 3, 6, 12, 24)
MODELS = ("v2", "persistence", "hrrr_smoke")

MODEL_LABELS = {
    "v2": "SmokeSense v2",
    "persistence": "Persistence",
    "hrrr_smoke": "HRRR-Smoke",
}

KEYS = (
    "forecast_point_id",
    "issue_time",
    "target_time",
    "horizon_hours",
)

THRESHOLD = 35.5


def calculate_metrics(frame, model):
    observed = frame["target_pm25"].to_numpy(dtype=float)
    forecast = frame[model].to_numpy(dtype=float)

    positive = observed >= THRESHOLD
    predicted = forecast >= THRESHOLD

    tp = int(np.count_nonzero(positive & predicted))
    fp = int(np.count_nonzero(~positive & predicted))
    fn = int(np.count_nonzero(positive & ~predicted))

    return {
        "n": len(frame),
        "observed_exceedances": int(np.count_nonzero(positive)),
        "predicted_exceedances": int(np.count_nonzero(predicted)),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "mae": float(np.mean(np.abs(observed - forecast))),
        "rmse": float(np.sqrt(np.mean(np.square(observed - forecast)))),
        "precision": tp / (tp + fp) if tp + fp else np.nan,
        "recall": tp / (tp + fn) if tp + fn else np.nan,
        "f1": 2 * tp / (2 * tp + fp + fn)
        if 2 * tp + fp + fn
        else np.nan,
    }


def close_enough(a, b):
    if pd.isna(a) and pd.isna(b):
        return True

    return math.isclose(
        float(a),
        float(b),
        rel_tol=1e-6,
        abs_tol=1e-6,
    )


def validate_horizon(matched_path, metrics_path, horizon):
    matched = pd.read_csv(matched_path)
    reported = pd.read_csv(metrics_path)

    required = set(KEYS) | {
        "target_pm25",
        "status",
        *MODELS,
    }

    missing = required.difference(matched.columns)

    if missing:
        raise ValueError(
            f"h{horizon}: missing columns {sorted(missing)}"
        )

    if matched.empty or (matched["status"] != "matched").any():
        raise ValueError(
            f"h{horizon}: no rows, or some HRRR extractions are unmatched"
        )

    if (
        matched[list(KEYS)].isna().any().any()
        or matched.duplicated(list(KEYS)).any()
    ):
        raise ValueError(
            f"h{horizon}: missing or duplicate forecast keys"
        )

    if not (matched["horizon_hours"] == horizon).all():
        raise ValueError(
            f"h{horizon}: invalid horizon in matched rows"
        )

    numeric = ["target_pm25", *MODELS]

    if not np.isfinite(
        matched[numeric].to_numpy(dtype=float)
    ).all():
        raise ValueError(
            f"h{horizon}: nonfinite paired values"
        )

    issued = pd.to_datetime(
        matched["issue_time"],
        utc=True,
    )

    targets = pd.to_datetime(
        matched["target_time"],
        utc=True,
    )

    if not (
        targets == issued + pd.Timedelta(hours=horizon)
    ).all():
        raise ValueError(
            f"h{horizon}: target time and horizon disagree"
        )

    if "hrrr_run" in matched.columns:
        runs = pd.to_datetime(
            matched["hrrr_run"],
            utc=True,
        )

        if not (runs <= issued).all():
            raise ValueError(
                f"h{horizon}: HRRR initialization is after issue time"
            )

        # Validate the extractor's documented selection rule.
        # This does not independently establish publication timing.
        if not (
            runs == issued - pd.Timedelta(hours=6)
        ).all():
            raise ValueError(
                f"h{horizon}: HRRR run differs from documented "
                "issue-minus-6h rule"
            )

        if "hrrr_lead" in matched.columns:
            leads = pd.to_numeric(
                matched["hrrr_lead"]
            )

            if not (leads == horizon + 6).all():
                raise ValueError(
                    f"h{horizon}: unexpected HRRR lead"
                )

    if (
        set(reported["model"]) != set(MODELS)
        or len(reported) != len(MODELS)
    ):
        raise ValueError(
            f"h{horizon}: expected exactly three model metrics"
        )

    lines = []

    for model in MODELS:
        computed = calculate_metrics(
            matched,
            model,
        )

        saved = reported.set_index("model").loc[model]

        for metric, value in computed.items():
            if not close_enough(
                value,
                saved[metric],
            ):
                raise ValueError(
                    f"h{horizon}/{model}: {metric} differs "
                    f"(calculated {value}, CSV {saved[metric]})"
                )

        lines.append(
            {
                "horizon_hours": horizon,
                "model": model,
                **computed,
            }
        )

    return lines


def draw_line(data, column, ylabel, title, destination):
    # Optional plotting dependency.
    # Import only when creating figures, not during pytest collection.
    import matplotlib

    matplotlib.use("Agg")

    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(
        figsize=(9.2, 5.4)
    )

    for model in MODELS:
        series = data[
            data["model"] == model
        ].sort_values("horizon_hours")

        ax.plot(
            series["horizon_hours"],
            series[column],
            marker="o",
            linewidth=2.2,
            markersize=6,
            label=MODEL_LABELS[model],
        )

    ax.set_xticks(HORIZONS)
    ax.set_xlabel("Forecast horizon (hours)")
    ax.set_ylabel(ylabel)

    ax.set_title(
        title,
        loc="left",
        fontsize=14,
        fontweight="bold",
    )

    ax.grid(
        axis="y",
        alpha=0.25,
    )

    ax.legend(
        frameon=False
    )

    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)

    if column == "recall":
        ax.set_ylim(
            0,
            max(
                0.55,
                float(data[column].max()) * 1.1,
            ),
        )

    fig.text(
        0.10,
        0.01,
        "PE-004 | 2024-07-24 to 2024-10-24 | "
        "issue times 00/06/12/18 UTC | "
        "paired N varies by horizon",
        fontsize=8,
        color="dimgray",
    )

    fig.tight_layout(
        rect=(0, 0.045, 1, 1)
    )

    fig.savefig(
        destination,
        dpi=220,
        bbox_inches="tight",
    )

    plt.close(fig)


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("data/release/ml06_analysis"),
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/release/ml06_analysis/figures"),
    )

    parser.add_argument(
        "--event",
        default="PE-004",
    )

    parser.add_argument(
        "--start",
        default="2024-07-24",
    )

    parser.add_argument(
        "--end",
        default="2024-10-24",
    )

    args = parser.parse_args()

    records = []

    for horizon in HORIZONS:
        suffix = (
            f"{args.event}_h{horizon}_"
            f"{args.start}_{args.end}.csv"
        )

        matched = (
            args.input_dir / f"matched_{suffix}"
        )

        metrics = (
            args.input_dir / f"metrics_{suffix}"
        )

        for path in (matched, metrics):
            if not path.is_file():
                raise FileNotFoundError(
                    f"Required benchmark file not found: {path}"
                )

        records.extend(
            validate_horizon(
                matched,
                metrics,
                horizon,
            )
        )

        print(
            f"h{horizon}: matched CSV and saved metrics verified"
        )

    summary = pd.DataFrame(records)

    args.output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    summary_path = (
        args.output_dir
        / "ml06_hrrr_benchmark_summary.csv"
    )

    summary.to_csv(
        summary_path,
        index=False,
    )

    draw_line(
        summary,
        "mae",
        "MAE (µg/m³)",
        "PM2.5 prediction error across forecast horizons",
        args.output_dir / "ml06_hrrr_mae_by_horizon.png",
    )

    draw_line(
        summary,
        "recall",
        "Exceedance recall (PM2.5 ≥ 35.5 µg/m³)",
        "Detection of elevated PM2.5 across forecast horizons",
        args.output_dir / "ml06_hrrr_recall_by_horizon.png",
    )

    print("\nValidated summary:")

    columns = [
        "horizon_hours",
        "model",
        "n",
        "mae",
        "rmse",
        "precision",
        "recall",
        "f1",
    ]

    print(
        summary[columns].to_string(index=False)
    )

    print(f"\nCreated: {summary_path}")

    print(
        f"Created: "
        f"{args.output_dir / 'ml06_hrrr_mae_by_horizon.png'}"
    )

    print(
        f"Created: "
        f"{args.output_dir / 'ml06_hrrr_recall_by_horizon.png'}"
    )

    print(
        "Validation passed. Original input files were not modified."
    )


if __name__ == "__main__":
    main()

"""ML-06 regression checks against locally produced five-horizon benchmark CSVs.

From backend: python -m pytest tests/test_ml06_benchmark_outputs.py -q
"""
from pathlib import Path
import pytest

from scripts.run_ml06_report import HORIZONS, validate_horizon


RESULTS = Path("data/release/ml06_analysis")


@pytest.mark.parametrize("horizon", HORIZONS)
def test_benchmark_alignment_and_metric_recalculation(horizon):
    suffix = f"PE-004_h{horizon}_2024-07-24_2024-10-24.csv"
    matched = RESULTS / f"matched_{suffix}"
    metrics = RESULTS / f"metrics_{suffix}"
    
    if not matched.is_file() or not metrics.is_file():
        pytest.skip("ML-06 benchmark artifacts are not available")
        
    assert matched.is_file(), f"Missing result: {matched}"
    assert metrics.is_file(), f"Missing result: {metrics}"
    computed = validate_horizon(matched, metrics, horizon)
    assert len(computed) == 3
    assert all(item["n"] > 0 for item in computed)

import json
from pathlib import Path

import kingdee_slide.validation.density as density
from kingdee_slide.validation.density import load_density_policy, split_items_by_density


ROOT = Path(__file__).resolve().parents[1]


def test_density_api_does_not_suggest_font_sizes():
    assert not hasattr(density, "calculate_density_budget")
    assert not hasattr(density, "DensityBudget")


def test_dense_slide_splits_without_shrinking_type():
    values = [f"第 {index} 项" * 80 for index in range(9)]
    chunks = split_items_by_density(values, str)

    assert len(chunks) > 1
    assert sum(len(chunk) for chunk in chunks) == len(values)


def test_density_policy_is_frozen_from_labeled_browser_calibration():
    policy = load_density_policy(ROOT / "kingdee_slide/validation/density-policy.json")
    fixture_root = ROOT / "tests/fixtures/density-calibration"
    cases = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(fixture_root.glob("*.json"))
    ]
    threshold = policy["occupancy_threshold"]
    viewports = {"1280x720", "1440x900", "1920x1080"}

    assert policy["calibration_status"] == "frozen"
    assert policy["brand_profile"] == "group-standard-2024"
    assert policy["sample_version"]
    assert policy["measured_at"]
    assert threshold == 0.6
    assert {case["case"] for case in cases} == {
        "standard-sample",
        "meeting-sample",
        "valid-one-statement-wide",
        "valid-sparse-two-item",
        "valid-dense-split",
        "intentional-underuse",
    }
    assert all(set(case["measurements"]) == viewports for case in cases)
    for case in cases:
        values = [value for measured in case["measurements"].values() for value in measured]
        if case["expected_valid"]:
            assert min(values) >= threshold
        else:
            assert max(values) < threshold
            assert threshold in case["candidate_thresholds"]
            assert case["first_rejecting_threshold"] <= threshold

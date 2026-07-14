import json
from pathlib import Path

from kingdee_slide.validation.density import calculate_density_budget, load_density_policy


ROOT = Path(__file__).resolve().parents[1]


def test_dense_slide_splits_before_body_font_falls_below_floor():
    budget = calculate_density_budget(item_count=9, text_chars=720)
    assert budget.requires_split
    assert budget.body_font_px >= 18


def test_sparse_two_item_slide_uses_two_columns_without_empty_slots():
    budget = calculate_density_budget(item_count=2, text_chars=80)
    assert budget.columns == 2
    assert budget.empty_slots == 0
    assert budget.body_font_px >= 24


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

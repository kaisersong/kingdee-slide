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


def test_density_policy_is_explicitly_pending_before_browser_calibration():
    policy = load_density_policy(ROOT / "kingdee_slide/validation/density-policy.json")
    assert policy["calibration_status"] == "pending"
    assert policy["occupancy_threshold"] is None

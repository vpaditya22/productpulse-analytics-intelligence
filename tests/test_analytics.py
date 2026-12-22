import math

import pandas as pd
import pytest

from productpulse.analytics import (
    activation_channel_summary,
    activation_time_summary,
    experiment_segment_summary,
    monthly_stickiness_summary,
    plan_conversion_summary,
    required_sample_size,
    revenue_channel_summary,
    revenue_concentration_summary,
    sample_ratio_test,
    sample_size_progress,
    subscription_movement_summary,
    two_proportion_test,
)


def test_two_proportion_test_detects_strong_lift():
    result = two_proportion_test(120, 1000, 180, 1000)
    assert result["treatment_rate"] > result["control_rate"]
    assert result["significant_95"] is True
    assert result["p_value"] < 0.01
    lower, upper = result["absolute_lift_ci_95"]
    assert 0 < lower < upper


def test_zero_baseline_lift_is_defined_without_division_error():
    result = two_proportion_test(0, 100, 10, 100)
    assert result["absolute_lift"] == 0.1
    assert math.isnan(result["relative_lift"])


def test_absolute_lift_interval_covers_zero_when_rates_match():
    result = two_proportion_test(10, 100, 10, 100)

    lower, upper = result["absolute_lift_ci_95"]
    assert lower < 0 < upper


def test_two_proportion_test_confidence_level_changes_interval_width():
    standard = two_proportion_test(120, 1000, 180, 1000, confidence_level=0.95)
    conservative = two_proportion_test(120, 1000, 180, 1000, confidence_level=0.99)

    standard_width = standard["absolute_lift_ci"][1] - standard["absolute_lift_ci"][0]
    conservative_width = conservative["absolute_lift_ci"][1] - conservative["absolute_lift_ci"][0]
    assert conservative_width > standard_width
    assert conservative["confidence_level"] == 0.99
    assert conservative["significant"] is (conservative["p_value"] < 0.01)


@pytest.mark.parametrize("confidence", [0, 1, float("nan"), float("inf")])
def test_two_proportion_test_rejects_invalid_confidence_level(confidence):
    with pytest.raises(ValueError, match="Confidence level"):
        two_proportion_test(10, 100, 12, 100, confidence_level=confidence)


def test_sample_ratio_test_accepts_balanced_assignment():
    result = sample_ratio_test(500, 500)

    assert result["control_share"] == 0.5
    assert result["p_value"] == 1.0
    assert result["sample_ratio_mismatch"] is False


def test_sample_ratio_test_flags_a_large_assignment_imbalance():
    result = sample_ratio_test(900, 100)

    assert result["sample_ratio_mismatch"] is True
    assert result["p_value"] < 0.001


def test_sample_ratio_test_supports_non_even_experiment_allocation():
    result = sample_ratio_test(700, 300, expected_control_share=0.70)

    assert result["control_share"] == 0.7
    assert result["expected_control_share"] == 0.7
    assert result["sample_ratio_mismatch"] is False


def test_required_sample_size_returns_equal_arm_counts():
    result = required_sample_size(0.12, 0.03, significance_level=0.05, power=0.80)

    assert result["sample_size_per_arm"] > 0
    assert result["total_sample_size"] == 2 * result["sample_size_per_arm"]
    assert result["control_sample_size"] == result["treatment_sample_size"]
    assert result["treatment_conversion"] == 0.15


def test_required_sample_size_grows_with_stricter_confidence_and_power():
    baseline = required_sample_size(0.12, 0.03)
    stricter = required_sample_size(0.12, 0.03, significance_level=0.01, power=0.90)

    assert stricter["sample_size_per_arm"] > baseline["sample_size_per_arm"]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"baseline_conversion": 0, "minimum_detectable_lift": 0.1},
        {"baseline_conversion": 0.9, "minimum_detectable_lift": 0.1},
        {"baseline_conversion": 0.1, "minimum_detectable_lift": 0},
        {"baseline_conversion": 0.1, "minimum_detectable_lift": 0.9},
        {"baseline_conversion": 0.1, "minimum_detectable_lift": 0.1, "significance_level": 0.5},
        {"baseline_conversion": 0.1, "minimum_detectable_lift": 0.1, "power": 0.5},
        {"baseline_conversion": 0.1, "minimum_detectable_lift": 0.1, "expected_control_share": 0},
        {"baseline_conversion": 0.1, "minimum_detectable_lift": 0.1, "expected_control_share": 1},
    ],
)
def test_required_sample_size_rejects_invalid_design(kwargs):
    with pytest.raises(ValueError):
        required_sample_size(**kwargs)


def test_required_sample_size_returns_asymmetric_targets_for_uneven_allocation():
    result = required_sample_size(
        0.12,
        0.03,
        expected_control_share=0.70,
    )

    assert result["control_sample_size"] > result["treatment_sample_size"]
    assert result["expected_control_share"] == 0.70
    assert result["total_sample_size"] == (
        result["control_sample_size"] + result["treatment_sample_size"]
    )


def test_sample_size_progress_reports_remaining_users_per_arm():
    progress = sample_size_progress(500, 500, 650, 320)

    assert progress["control_remaining"] == 0
    assert progress["treatment_remaining"] == 180
    assert progress["total_remaining"] == 180
    assert progress["complete"] is False
    assert progress["completion_fraction"] == 0.64


def test_sample_size_progress_caps_completion_at_target():
    progress = sample_size_progress(100, 100, 120, 110)

    assert progress["complete"] is True
    assert progress["completion_fraction"] == 1.0


@pytest.mark.parametrize("counts", [(0, 10, 1, 1), (10, 10, -1, 1)])
def test_sample_size_progress_rejects_invalid_counts(counts):
    with pytest.raises(ValueError):
        sample_size_progress(*counts)


def test_sample_size_progress_handles_unequal_arm_targets():
    progress = sample_size_progress(700, 300, 650, 320)

    assert progress["control_remaining"] == 50
    assert progress["treatment_remaining"] == 0
    assert progress["total_remaining"] == 50
    assert progress["completion_fraction"] == pytest.approx(650 / 700)


def test_activation_channel_summary_calculates_and_sorts_rates():
    source = pd.DataFrame({
        "acquisition_channel": ["organic", "referral"],
        "signups": [100, 40],
        "activated": [50, 28],
    })

    result = activation_channel_summary(source)

    assert result.acquisition_channel.tolist() == ["referral", "organic"]
    assert result.activation_rate.tolist() == pytest.approx([0.7, 0.5])


@pytest.mark.parametrize(
    "source",
    [
        pd.DataFrame({"acquisition_channel": ["organic"], "signups": [0], "activated": [0]}),
        pd.DataFrame({"acquisition_channel": ["organic"], "signups": [10], "activated": [11]}),
        pd.DataFrame({"acquisition_channel": ["organic", "organic"], "signups": [10, 8], "activated": [5, 4]}),
    ],
)
def test_activation_channel_summary_rejects_invalid_aggregates(source):
    with pytest.raises(ValueError):
        activation_channel_summary(source)


def test_activation_time_summary_adds_days_and_sorts_channels():
    source = pd.DataFrame({
        "acquisition_channel": ["organic", "referral"],
        "activated_users": [20, 10],
        "median_hours_to_activate": [48.0, 12.0],
    })

    result = activation_time_summary(source)

    assert result.acquisition_channel.tolist() == ["referral", "organic"]
    assert result.median_days_to_activate.tolist() == pytest.approx([0.5, 2.0])


def test_activation_time_summary_allows_channels_without_activations():
    source = pd.DataFrame({
        "acquisition_channel": ["organic"],
        "activated_users": [0],
        "median_hours_to_activate": [None],
    })

    result = activation_time_summary(source)

    assert pd.isna(result.loc[0, "median_days_to_activate"])


@pytest.mark.parametrize(
    ("activated_users", "median_hours"),
    [(-1, 2), (1, -2), (1, float("inf")), (1, None)],
)
def test_activation_time_summary_rejects_invalid_time_aggregates(activated_users, median_hours):
    source = pd.DataFrame({
        "acquisition_channel": ["organic"],
        "activated_users": [activated_users],
        "median_hours_to_activate": [median_hours],
    })

    with pytest.raises(ValueError):
        activation_time_summary(source)


def test_revenue_channel_summary_calculates_mrr_per_active_customer():
    source = pd.DataFrame({
        "acquisition_channel": ["organic", "referral"],
        "active_customers": [10, 4],
        "mrr": [500.0, 320.0],
    })

    result = revenue_channel_summary(source)

    assert result.acquisition_channel.tolist() == ["organic", "referral"]
    assert result.mrr_per_active_customer.tolist() == pytest.approx([50.0, 80.0])


def test_revenue_channel_summary_handles_no_active_customers():
    source = pd.DataFrame({
        "acquisition_channel": ["organic"],
        "active_customers": [0],
        "mrr": [0.0],
    })

    result = revenue_channel_summary(source)

    assert result.loc[0, "mrr_per_active_customer"] == 0.0


@pytest.mark.parametrize(
    ("customers", "mrr"),
    [(-1, 10), (1.5, 10), (1, -1), (1, float("inf"))],
)
def test_revenue_channel_summary_rejects_invalid_aggregates(customers, mrr):
    source = pd.DataFrame({
        "acquisition_channel": ["organic"],
        "active_customers": [customers],
        "mrr": [mrr],
    })

    with pytest.raises(ValueError):
        revenue_channel_summary(source)


def test_monthly_stickiness_summary_calculates_and_sorts_engagement_rate():
    source = pd.DataFrame({
        "month": ["2026-02-01", "2026-01-01"],
        "average_dau": [20.0, 15.0],
        "mau": [100, 50],
    })

    result = monthly_stickiness_summary(source)

    assert result.month.tolist() == list(pd.to_datetime(["2026-01-01", "2026-02-01"]))
    assert result.stickiness_rate.tolist() == pytest.approx([0.30, 0.20])


def test_monthly_stickiness_summary_defines_zero_mau_rate_as_zero():
    result = monthly_stickiness_summary(pd.DataFrame({
        "month": ["2026-01-01"],
        "average_dau": [0],
        "mau": [0],
    }))

    assert result.loc[0, "stickiness_rate"] == 0.0


@pytest.mark.parametrize(
    ("average_dau", "mau"),
    [(-1, 10), (11, 10), (1, -1), (1, 1.5), (float("inf"), 10)],
)
def test_monthly_stickiness_summary_rejects_invalid_counts(average_dau, mau):
    source = pd.DataFrame({
        "month": ["2026-01-01"],
        "average_dau": [average_dau],
        "mau": [mau],
    })

    with pytest.raises(ValueError):
        monthly_stickiness_summary(source)


def test_plan_conversion_summary_calculates_and_orders_conversion_rates():
    source = pd.DataFrame({
        "plan": ["free", "starter", "growth"],
        "customers": [100, 20, 10],
        "paid_customers": [0, 8, 7],
    })

    result = plan_conversion_summary(source)

    assert result.plan.tolist() == ["growth", "starter", "free"]
    assert result.conversion_rate.tolist() == pytest.approx([0.7, 0.4, 0.0])


def test_plan_conversion_summary_handles_empty_plan():
    result = plan_conversion_summary(pd.DataFrame({
        "plan": ["scale"],
        "customers": [0],
        "paid_customers": [0],
    }))

    assert result.loc[0, "conversion_rate"] == 0.0


@pytest.mark.parametrize(
    ("customers", "paid"),
    [(-1, 0), (2, 3), (1.5, 1), (1, float("inf"))],
)
def test_plan_conversion_summary_rejects_invalid_counts(customers, paid):
    source = pd.DataFrame({"plan": ["starter"], "customers": [customers], "paid_customers": [paid]})

    with pytest.raises(ValueError):
        plan_conversion_summary(source)


def test_subscription_movement_summary_calculates_net_adds_and_churn_rate():
    source = pd.DataFrame({
        "month": ["2026-02-01", "2026-01-01"],
        "active_at_start": [20, 10],
        "new_subscriptions": [5, 4],
        "churned_subscriptions": [2, 1],
    })

    result = subscription_movement_summary(source)

    assert result.month.tolist() == list(pd.to_datetime(["2026-01-01", "2026-02-01"]))
    assert result.net_adds.tolist() == [3, 3]
    assert result.churn_rate.tolist() == pytest.approx([0.1, 0.1])


def test_subscription_movement_summary_handles_no_opening_subscribers():
    result = subscription_movement_summary(pd.DataFrame({
        "month": ["2026-01-01"],
        "active_at_start": [0],
        "new_subscriptions": [2],
        "churned_subscriptions": [0],
    }))

    assert result.loc[0, "churn_rate"] == 0.0


@pytest.mark.parametrize("count", [-1, 1.5, float("inf"), "bad"])
def test_subscription_movement_summary_rejects_invalid_counts(count):
    source = pd.DataFrame({
        "month": ["2026-01-01"],
        "active_at_start": [count],
        "new_subscriptions": [1],
        "churned_subscriptions": [0],
    })

    with pytest.raises(ValueError):
        subscription_movement_summary(source)


def test_revenue_concentration_summary_calculates_ordered_mrr_shares():
    source = pd.DataFrame({
        "acquisition_channel": ["organic", "paid", "referral"],
        "mrr": [500, 300, 200],
    })

    result = revenue_concentration_summary(source)

    assert result.acquisition_channel.tolist() == ["organic", "paid", "referral"]
    assert result.mrr_share.tolist() == pytest.approx([0.5, 0.3, 0.2])
    assert result.cumulative_mrr_share.tolist() == pytest.approx([0.5, 0.8, 1.0])


def test_revenue_concentration_summary_handles_zero_revenue():
    result = revenue_concentration_summary(pd.DataFrame({
        "acquisition_channel": ["organic"], "mrr": [0]
    }))

    assert result.loc[0, "mrr_share"] == 0
    assert result.loc[0, "cumulative_mrr_share"] == 0


@pytest.mark.parametrize("mrr", [-1, float("inf"), "bad"])
def test_revenue_concentration_summary_rejects_invalid_mrr(mrr):
    with pytest.raises(ValueError):
        revenue_concentration_summary(pd.DataFrame({
            "acquisition_channel": ["organic"], "mrr": [mrr]
        }))


def test_experiment_segment_summary_compares_conversion_within_each_segment():
    source = pd.DataFrame({
        "segment": ["free", "free", "starter", "starter"],
        "variant": ["control", "treatment", "control", "treatment"],
        "assigned": [100, 100, 50, 50],
        "converted": [10, 15, 8, 10],
    })

    result = experiment_segment_summary(source)

    assert result.segment.tolist() == ["free", "starter"]
    assert result.absolute_lift.tolist() == pytest.approx([0.05, 0.04])
    assert result.control_rate.tolist() == pytest.approx([0.1, 0.16])
    assert result.treatment_rate.tolist() == pytest.approx([0.15, 0.2])


def test_experiment_segment_summary_marks_missing_arm_as_incomplete():
    source = pd.DataFrame({
        "segment": ["free"], "variant": ["control"], "assigned": [10], "converted": [1]
    })

    result = experiment_segment_summary(source)

    assert pd.isna(result.loc[0, "absolute_lift"])
    assert not result.loc[0, "significant"]


@pytest.mark.parametrize("converted", [-1, 11])
def test_experiment_segment_summary_rejects_invalid_conversion_counts(converted):
    source = pd.DataFrame({
        "segment": ["free"], "variant": ["control"], "assigned": [10], "converted": [converted]
    })

    with pytest.raises(ValueError):
        experiment_segment_summary(source)


@pytest.mark.parametrize("counts", [(0, 100), (100, 0), (1.5, 100), (True, 100)])
def test_sample_ratio_test_rejects_invalid_sample_sizes(counts):
    with pytest.raises((TypeError, ValueError)):
        sample_ratio_test(*counts)


@pytest.mark.parametrize("counts", [(-1, 10, 1, 10), (11, 10, 1, 10), (1, 0, 1, 10)])
def test_two_proportion_test_rejects_invalid_counts(counts):
    with pytest.raises(ValueError):
        two_proportion_test(*counts)


@pytest.mark.parametrize("counts", [(1.5, 10, 1, 10), (True, 10, 1, 10), ("1", 10, 1, 10)])
def test_two_proportion_test_requires_integer_counts(counts):
    with pytest.raises(TypeError, match="counts must be integers"):
        two_proportion_test(*counts)

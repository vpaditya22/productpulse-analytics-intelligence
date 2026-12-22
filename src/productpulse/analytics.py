"""Reusable PostgreSQL analytics and experiment calculations."""

from __future__ import annotations

import math
from numbers import Integral
from statistics import NormalDist

import pandas as pd


def query_df(query: str, params: tuple = (), url: str | None = None) -> pd.DataFrame:
    """Run a read-only analytics query and return a dataframe."""
    import psycopg

    from productpulse.config import database_url

    try:
        with psycopg.connect(url or database_url(), options="-c default_transaction_read_only=on") as conn, conn.cursor() as cur:
            cur.execute(query, params)
            columns = [field.name for field in cur.description]
            return pd.DataFrame(cur.fetchall(), columns=columns)
    except psycopg.Error as exc:
        raise RuntimeError("PostgreSQL query failed; check the database and schema.") from exc


def _wilson_interval(successes: int, total: int, z_value: float) -> tuple[float, float]:
    proportion = successes / total
    z_squared = z_value**2
    denominator = 1 + z_squared / total
    center = (proportion + z_squared / (2 * total)) / denominator
    margin = z_value * math.sqrt(
        proportion * (1 - proportion) / total + z_squared / (4 * total**2)
    ) / denominator
    return center - margin, center + margin


def two_proportion_test(control_converted: int, control_total: int,
                        treatment_converted: int, treatment_total: int,
                        confidence_level: float = 0.95) -> dict[str, float | bool | tuple[float, float]]:
    """Two-sided pooled z-test for independent conversion proportions."""
    counts = {
        "control_converted": control_converted,
        "control_total": control_total,
        "treatment_converted": treatment_converted,
        "treatment_total": treatment_total,
    }
    if any(isinstance(value, bool) or not isinstance(value, Integral) for value in counts.values()):
        raise TypeError("Experiment counts must be integers.")
    if min(control_converted, treatment_converted) < 0 or min(control_total, treatment_total) <= 0:
        raise ValueError("Counts must be non-negative and sample sizes must be positive.")
    if control_converted > control_total or treatment_converted > treatment_total:
        raise ValueError("Conversions cannot exceed assigned users.")
    if isinstance(confidence_level, bool):
        raise TypeError("Confidence level must be numeric.")
    try:
        confidence = float(confidence_level)
    except (TypeError, ValueError) as exc:
        raise ValueError("Confidence level must be finite and between 0 and 1.") from exc
    if not math.isfinite(confidence) or not 0 < confidence < 1:
        raise ValueError("Confidence level must be finite and between 0 and 1.")
    p0 = control_converted / control_total
    p1 = treatment_converted / treatment_total
    pooled = (control_converted + treatment_converted) / (control_total + treatment_total)
    se = math.sqrt(pooled * (1 - pooled) * (1 / control_total + 1 / treatment_total))
    z = 0.0 if se == 0 else (p1 - p0) / se
    p_value = math.erfc(abs(z) / math.sqrt(2))
    alpha = 1 - confidence
    critical_value = NormalDist().inv_cdf(1 - alpha / 2)
    control_low, control_high = _wilson_interval(control_converted, control_total, critical_value)
    treatment_low, treatment_high = _wilson_interval(treatment_converted, treatment_total, critical_value)
    lift = p1 - p0
    lift_low = lift - math.sqrt((p1 - treatment_low) ** 2 + (control_high - p0) ** 2)
    lift_high = lift + math.sqrt((treatment_high - p1) ** 2 + (p0 - control_low) ** 2)
    return {"control_rate": p0, "treatment_rate": p1, "absolute_lift": p1 - p0,
            "relative_lift": ((p1 / p0) - 1) if p0 else math.nan,
            "absolute_lift_ci": (lift_low, lift_high),
            "absolute_lift_ci_95": (lift_low, lift_high),
            "confidence_level": confidence,
            "z_score": z, "p_value": p_value, "significant": p_value < alpha,
            "significant_95": p_value < 0.05}


def sample_ratio_test(
    control_total: int,
    treatment_total: int,
    expected_control_share: float = 0.5,
) -> dict[str, float | bool]:
    """Run a two-sided chi-square sample-ratio check for a two-arm experiment."""
    counts = (control_total, treatment_total)
    if any(isinstance(value, bool) or not isinstance(value, Integral) for value in counts):
        raise TypeError("Experiment sample sizes must be integers.")
    if control_total <= 0 or treatment_total <= 0:
        raise ValueError("Experiment sample sizes must be positive.")
    if isinstance(expected_control_share, bool):
        raise TypeError("Expected control share must be numeric.")
    try:
        expected_share = float(expected_control_share)
    except (TypeError, ValueError) as exc:
        raise ValueError("Expected control share must be finite and between 0 and 1.") from exc
    if not math.isfinite(expected_share) or not 0 < expected_share < 1:
        raise ValueError("Expected control share must be finite and between 0 and 1.")

    total = control_total + treatment_total
    expected_control = total * expected_share
    expected_treatment = total * (1 - expected_share)
    chi_square = (
        (control_total - expected_control) ** 2 / expected_control
        + (treatment_total - expected_treatment) ** 2 / expected_treatment
    )
    p_value = math.erfc(math.sqrt(chi_square / 2))
    return {
        "control_share": control_total / total,
        "expected_control_share": expected_share,
        "chi_square": chi_square,
        "p_value": p_value,
        "sample_ratio_mismatch": p_value < 0.001,
    }


def required_sample_size(
    baseline_conversion: float,
    minimum_detectable_lift: float,
    significance_level: float = 0.05,
    power: float = 0.80,
    expected_control_share: float = 0.5,
) -> dict[str, float | int]:
    """Estimate two-sided test sample sizes for a planned two-arm allocation."""
    values = {
        "baseline conversion": baseline_conversion,
        "minimum detectable lift": minimum_detectable_lift,
        "significance level": significance_level,
        "power": power,
        "expected control share": expected_control_share,
    }
    normalized = {}
    for name, value in values.items():
        if isinstance(value, bool):
            raise TypeError(f"{name.capitalize()} must be numeric.")
        try:
            normalized[name] = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name.capitalize()} must be a finite proportion.") from exc
        if not math.isfinite(normalized[name]):
            raise ValueError(f"{name.capitalize()} must be a finite proportion.")

    baseline = normalized["baseline conversion"]
    lift = normalized["minimum detectable lift"]
    alpha = normalized["significance level"]
    target_power = normalized["power"]
    control_share = normalized["expected control share"]
    treatment = baseline + lift
    if not 0 < baseline < 1:
        raise ValueError("Baseline conversion must be between 0 and 1.")
    if lift <= 0 or treatment >= 1:
        raise ValueError("Minimum detectable lift must be positive and keep treatment conversion below 1.")
    if not 0 < alpha < 0.5:
        raise ValueError("Significance level must be between 0 and 0.5.")
    if not 0.5 < target_power < 1:
        raise ValueError("Power must be between 0.5 and 1.")
    if not 0 < control_share < 1:
        raise ValueError("Expected control share must be between 0 and 1.")

    pooled = (baseline + treatment) / 2
    z_alpha = NormalDist().inv_cdf(1 - alpha / 2)
    z_power = NormalDist().inv_cdf(target_power)
    control_fraction = control_share
    treatment_fraction = 1 - control_fraction
    numerator = (
        z_alpha * math.sqrt(
            2 * pooled * (1 - pooled) * (1 / control_fraction + 1 / treatment_fraction)
        )
        + z_power * math.sqrt(
            baseline * (1 - baseline) / control_fraction
            + treatment * (1 - treatment) / treatment_fraction
        )
    ) ** 2
    total = numerator / (lift**2)
    control_n = math.ceil(total * control_fraction)
    treatment_n = math.ceil(total * treatment_fraction)
    return {
        "sample_size_per_arm": max(control_n, treatment_n),
        "control_sample_size": control_n,
        "treatment_sample_size": treatment_n,
        "total_sample_size": control_n + treatment_n,
        "expected_control_share": control_share,
        "baseline_conversion": baseline,
        "treatment_conversion": treatment,
        "minimum_detectable_lift": lift,
        "significance_level": alpha,
        "power": target_power,
    }


def sample_size_progress(
    required_control: int,
    required_treatment: int,
    control_assigned: int,
    treatment_assigned: int,
) -> dict[str, int | bool | float]:
    """Compare current experiment enrollment with a per-arm sample-size target."""
    values = (required_control, required_treatment, control_assigned, treatment_assigned)
    if any(isinstance(value, bool) or not isinstance(value, Integral) for value in values):
        raise TypeError("Experiment enrollment counts must be integers.")
    if required_control <= 0 or required_treatment <= 0 or control_assigned < 0 or treatment_assigned < 0:
        raise ValueError("Required sample size must be positive and assigned counts non-negative.")
    control_remaining = max(0, required_control - control_assigned)
    treatment_remaining = max(0, required_treatment - treatment_assigned)
    progress = min(control_assigned / required_control, treatment_assigned / required_treatment, 1.0)
    return {
        "control_remaining": control_remaining,
        "treatment_remaining": treatment_remaining,
        "total_remaining": control_remaining + treatment_remaining,
        "complete": control_remaining == 0 and treatment_remaining == 0,
        "completion_fraction": progress,
    }


def activation_channel_summary(channel_counts: pd.DataFrame) -> pd.DataFrame:
    """Validate channel aggregates and calculate their onboarding activation rates."""
    if not isinstance(channel_counts, pd.DataFrame):
        raise TypeError("Channel counts must be provided as a pandas DataFrame.")
    required = {"acquisition_channel", "signups", "activated"}
    missing = required - set(channel_counts.columns)
    if missing:
        raise ValueError(f"Channel counts are missing fields: {', '.join(sorted(missing))}")
    summary = channel_counts[["acquisition_channel", "signups", "activated"]].copy()
    summary["acquisition_channel"] = summary["acquisition_channel"].astype("string").str.strip()
    if summary["acquisition_channel"].isna().any() or summary["acquisition_channel"].eq("").any():
        raise ValueError("Acquisition channel names must be non-empty.")
    if summary["acquisition_channel"].duplicated().any():
        raise ValueError("Acquisition channel aggregates must contain one row per channel.")
    for field in ("signups", "activated"):
        numeric = pd.to_numeric(summary[field], errors="coerce")
        if numeric.isna().any() or numeric.mod(1).ne(0).any():
            raise ValueError(f"{field.capitalize()} counts must be whole numbers.")
        summary[field] = numeric.astype(int)
    if (summary["signups"] <= 0).any() or (summary["activated"] < 0).any():
        raise ValueError("Signup counts must be positive and activated counts non-negative.")
    if (summary["activated"] > summary["signups"]).any():
        raise ValueError("Activated users cannot exceed signups.")
    summary["activation_rate"] = summary["activated"] / summary["signups"]
    return summary.sort_values(["activation_rate", "acquisition_channel"], ascending=[False, True]).reset_index(drop=True)


def activation_time_summary(channel_times: pd.DataFrame) -> pd.DataFrame:
    """Validate channel activation-time aggregates and add a day-scale view."""
    if not isinstance(channel_times, pd.DataFrame):
        raise TypeError("Channel activation times must be provided as a pandas DataFrame.")
    required = {"acquisition_channel", "activated_users", "median_hours_to_activate"}
    missing = required - set(channel_times.columns)
    if missing:
        raise ValueError(f"Channel activation times are missing fields: {', '.join(sorted(missing))}")
    summary = channel_times[["acquisition_channel", "activated_users", "median_hours_to_activate"]].copy()
    summary["acquisition_channel"] = summary["acquisition_channel"].astype("string").str.strip()
    if summary["acquisition_channel"].isna().any() or summary["acquisition_channel"].eq("").any():
        raise ValueError("Acquisition channel names must be non-empty.")
    if summary["acquisition_channel"].duplicated().any():
        raise ValueError("Activation-time aggregates must contain one row per channel.")
    activated = pd.to_numeric(summary["activated_users"], errors="coerce")
    if activated.isna().any() or activated.mod(1).ne(0).any() or activated.lt(0).any():
        raise ValueError("Activated-user counts must be non-negative whole numbers.")
    summary["activated_users"] = activated.astype(int)
    median_hours = pd.to_numeric(summary["median_hours_to_activate"], errors="coerce")
    has_activations = summary["activated_users"].gt(0)
    if median_hours.loc[has_activations].isna().any() or not median_hours.loc[has_activations].map(math.isfinite).all():
        raise ValueError("Median activation times must be finite when activations are present.")
    if median_hours.loc[has_activations].lt(0).any():
        raise ValueError("Median activation times cannot be negative.")
    summary["median_hours_to_activate"] = median_hours
    summary["median_days_to_activate"] = median_hours / 24
    return summary.sort_values(
        ["median_hours_to_activate", "acquisition_channel"],
        na_position="last",
    ).reset_index(drop=True)


def revenue_channel_summary(channel_revenue: pd.DataFrame) -> pd.DataFrame:
    """Validate active subscription aggregates and calculate MRR per customer."""
    if not isinstance(channel_revenue, pd.DataFrame):
        raise TypeError("Channel revenue must be provided as a pandas DataFrame.")
    required = {"acquisition_channel", "active_customers", "mrr"}
    missing = required - set(channel_revenue.columns)
    if missing:
        raise ValueError(f"Channel revenue is missing fields: {', '.join(sorted(missing))}")
    summary = channel_revenue[["acquisition_channel", "active_customers", "mrr"]].copy()
    summary["acquisition_channel"] = summary["acquisition_channel"].astype("string").str.strip()
    if summary["acquisition_channel"].isna().any() or summary["acquisition_channel"].eq("").any():
        raise ValueError("Acquisition channel names must be non-empty.")
    if summary["acquisition_channel"].duplicated().any():
        raise ValueError("Revenue aggregates must contain one row per acquisition channel.")
    customers = pd.to_numeric(summary["active_customers"], errors="coerce")
    revenue = pd.to_numeric(summary["mrr"], errors="coerce")
    if customers.isna().any() or customers.mod(1).ne(0).any() or customers.lt(0).any():
        raise ValueError("Active customer counts must be non-negative whole numbers.")
    if revenue.isna().any() or not revenue.map(math.isfinite).all() or revenue.lt(0).any():
        raise ValueError("Monthly recurring revenue must be finite and non-negative.")
    summary["active_customers"] = customers.astype(int)
    summary["mrr"] = revenue.astype(float)
    summary["mrr_per_active_customer"] = summary["mrr"].div(
        summary["active_customers"].replace(0, math.nan)
    ).fillna(0.0)
    return summary.sort_values(
        ["mrr", "acquisition_channel"],
        ascending=[False, True],
    ).reset_index(drop=True)


def monthly_stickiness_summary(monthly_activity: pd.DataFrame) -> pd.DataFrame:
    """Validate monthly DAU/MAU aggregates and calculate average engagement stickiness."""
    if not isinstance(monthly_activity, pd.DataFrame):
        raise TypeError("Monthly activity must be provided as a pandas DataFrame.")
    required = {"month", "average_dau", "mau"}
    missing = required - set(monthly_activity.columns)
    if missing:
        raise ValueError(f"Monthly activity is missing fields: {', '.join(sorted(missing))}")

    summary = monthly_activity[["month", "average_dau", "mau"]].copy()
    summary["month"] = pd.to_datetime(summary["month"], errors="coerce")
    if summary["month"].isna().any():
        raise ValueError("Monthly activity dates must be valid.")
    summary["month"] = summary["month"].dt.to_period("M").dt.to_timestamp()
    if summary["month"].duplicated().any():
        raise ValueError("Monthly activity must contain one row per month.")

    average_dau = pd.to_numeric(summary["average_dau"], errors="coerce")
    mau = pd.to_numeric(summary["mau"], errors="coerce")
    if average_dau.isna().any() or not average_dau.map(math.isfinite).all() or average_dau.lt(0).any():
        raise ValueError("Average daily active users must be finite and non-negative.")
    if mau.isna().any() or not mau.map(math.isfinite).all() or mau.mod(1).ne(0).any() or mau.lt(0).any():
        raise ValueError("Monthly active users must be non-negative whole numbers.")
    if average_dau.gt(mau).any():
        raise ValueError("Average daily active users cannot exceed monthly active users.")

    summary["average_dau"] = average_dau
    summary["mau"] = mau.astype(int)
    summary["stickiness_rate"] = average_dau.div(mau.replace(0, math.nan)).fillna(0.0)
    return summary.sort_values("month").reset_index(drop=True)


def plan_conversion_summary(plan_counts: pd.DataFrame) -> pd.DataFrame:
    """Validate customer and active subscriber counts and calculate conversion by plan."""
    if not isinstance(plan_counts, pd.DataFrame):
        raise TypeError("Plan counts must be provided as a pandas DataFrame.")
    required = {"plan", "customers", "paid_customers"}
    missing = required - set(plan_counts.columns)
    if missing:
        raise ValueError(f"Plan counts are missing fields: {', '.join(sorted(missing))}")
    summary = plan_counts[["plan", "customers", "paid_customers"]].copy()
    summary["plan"] = summary["plan"].astype("string").str.strip()
    if summary["plan"].isna().any() or summary["plan"].eq("").any():
        raise ValueError("Plan names must be non-empty.")
    if summary["plan"].duplicated().any():
        raise ValueError("Plan counts must contain one row per plan.")

    for field in ("customers", "paid_customers"):
        numeric = pd.to_numeric(summary[field], errors="coerce")
        if numeric.isna().any() or not numeric.map(math.isfinite).all() or numeric.mod(1).ne(0).any():
            raise ValueError("Customer counts must be finite whole numbers.")
        if numeric.lt(0).any():
            raise ValueError("Customer counts cannot be negative.")
        summary[field] = numeric.astype(int)
    if summary["paid_customers"].gt(summary["customers"]).any():
        raise ValueError("Paid customers cannot exceed customers in a plan.")
    summary["conversion_rate"] = summary["paid_customers"].div(
        summary["customers"].replace(0, math.nan)
    ).fillna(0.0)
    return summary.sort_values(
        ["conversion_rate", "customers", "plan"],
        ascending=[False, False, True],
    ).reset_index(drop=True)


def subscription_movement_summary(monthly_movement: pd.DataFrame) -> pd.DataFrame:
    """Validate monthly subscription movements and calculate net adds and churn rate."""
    if not isinstance(monthly_movement, pd.DataFrame):
        raise TypeError("Monthly subscription movement must be a pandas DataFrame.")
    required = {"month", "active_at_start", "new_subscriptions", "churned_subscriptions"}
    missing = required - set(monthly_movement.columns)
    if missing:
        raise ValueError(f"Subscription movement is missing fields: {', '.join(sorted(missing))}")
    summary = monthly_movement[["month", "active_at_start", "new_subscriptions", "churned_subscriptions"]].copy()
    summary["month"] = pd.to_datetime(summary["month"], errors="coerce")
    if summary["month"].isna().any():
        raise ValueError("Subscription movement months must be valid dates.")
    summary["month"] = summary["month"].dt.to_period("M").dt.to_timestamp()
    if summary["month"].duplicated().any():
        raise ValueError("Subscription movement must contain one row per month.")
    for field in ("active_at_start", "new_subscriptions", "churned_subscriptions"):
        numeric = pd.to_numeric(summary[field], errors="coerce")
        if numeric.isna().any() or not numeric.map(math.isfinite).all() or numeric.mod(1).ne(0).any():
            raise ValueError("Subscription movement counts must be finite whole numbers.")
        if numeric.lt(0).any():
            raise ValueError("Subscription movement counts cannot be negative.")
        summary[field] = numeric.astype(int)
    summary["net_adds"] = summary["new_subscriptions"] - summary["churned_subscriptions"]
    summary["churn_rate"] = summary["churned_subscriptions"].div(
        summary["active_at_start"].replace(0, math.nan)
    ).fillna(0.0)
    return summary.sort_values("month").reset_index(drop=True)


def experiment_segment_summary(segment_counts: pd.DataFrame) -> pd.DataFrame:
    """Compare control and treatment conversion within each customer segment."""
    if not isinstance(segment_counts, pd.DataFrame):
        raise TypeError("Experiment segment counts must be provided as a pandas DataFrame.")
    required = {"segment", "variant", "assigned", "converted"}
    missing = required - set(segment_counts.columns)
    if missing:
        raise ValueError(f"Experiment segment counts are missing fields: {', '.join(sorted(missing))}")
    frame = segment_counts[["segment", "variant", "assigned", "converted"]].copy()
    frame["segment"] = frame["segment"].astype("string").str.strip()
    frame["variant"] = frame["variant"].astype("string").str.strip().str.casefold()
    if frame["segment"].isna().any() or frame["segment"].eq("").any():
        raise ValueError("Experiment segment names must be non-empty.")
    if not frame["variant"].isin(["control", "treatment"]).all():
        raise ValueError("Experiment variants must be control or treatment.")
    if frame.duplicated(["segment", "variant"]).any():
        raise ValueError("Experiment counts must contain one row per segment and variant.")
    for field in ("assigned", "converted"):
        values = pd.to_numeric(frame[field], errors="coerce")
        if values.isna().any() or not values.map(math.isfinite).all() or values.mod(1).ne(0).any() or values.lt(0).any():
            raise ValueError("Experiment counts must be finite non-negative whole numbers.")
        frame[field] = values.astype(int)
    if frame["assigned"].eq(0).any():
        raise ValueError("Each experiment variant must have at least one assigned user.")
    if frame["converted"].gt(frame["assigned"]).any():
        raise ValueError("Conversions cannot exceed assigned users.")

    rows = []
    for segment, group in frame.groupby("segment", sort=True):
        arms = group.set_index("variant")
        row = {"segment": str(segment)}
        for variant in ("control", "treatment"):
            if variant in arms.index:
                arm = arms.loc[variant]
                row[f"{variant}_assigned"] = int(arm["assigned"])
                row[f"{variant}_converted"] = int(arm["converted"])
                row[f"{variant}_rate"] = float(arm["converted"] / arm["assigned"])
            else:
                row[f"{variant}_assigned"] = 0
                row[f"{variant}_converted"] = 0
                row[f"{variant}_rate"] = math.nan
        if row["control_assigned"] and row["treatment_assigned"]:
            result = two_proportion_test(
                row["control_converted"], row["control_assigned"],
                row["treatment_converted"], row["treatment_assigned"],
            )
            row["absolute_lift"] = float(result["absolute_lift"])
            row["p_value"] = float(result["p_value"])
            row["significant"] = bool(result["significant"])
        else:
            row["absolute_lift"] = math.nan
            row["p_value"] = math.nan
            row["significant"] = False
        rows.append(row)
    return pd.DataFrame(rows)


def revenue_concentration_summary(channel_revenue: pd.DataFrame) -> pd.DataFrame:
    """Calculate each channel's MRR share and its cumulative Pareto contribution."""
    if not isinstance(channel_revenue, pd.DataFrame):
        raise TypeError("Channel revenue must be provided as a pandas DataFrame.")
    required = {"acquisition_channel", "mrr"}
    missing = required - set(channel_revenue.columns)
    if missing:
        raise ValueError(f"Channel revenue is missing fields: {', '.join(sorted(missing))}")
    summary = channel_revenue[["acquisition_channel", "mrr"]].copy()
    summary["acquisition_channel"] = summary["acquisition_channel"].astype("string").str.strip()
    if summary["acquisition_channel"].isna().any() or summary["acquisition_channel"].eq("").any():
        raise ValueError("Acquisition channel names must be non-empty.")
    if summary["acquisition_channel"].duplicated().any():
        raise ValueError("Revenue concentration input must contain one row per channel.")
    mrr = pd.to_numeric(summary["mrr"], errors="coerce")
    if mrr.isna().any() or not mrr.map(math.isfinite).all() or mrr.lt(0).any():
        raise ValueError("Monthly recurring revenue must be finite and non-negative.")
    summary["mrr"] = mrr.astype(float)
    total = float(summary["mrr"].sum())
    summary = summary.sort_values(["mrr", "acquisition_channel"], ascending=[False, True]).reset_index(drop=True)
    summary["mrr_share"] = summary["mrr"].div(total) if total > 0 else 0.0
    summary["cumulative_mrr_share"] = summary["mrr_share"].cumsum()
    return summary

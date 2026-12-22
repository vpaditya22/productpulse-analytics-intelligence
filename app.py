"""ProductPulse Streamlit dashboard."""

from __future__ import annotations

import plotly.express as px
import streamlit as st

from productpulse.analytics import (
    activation_channel_summary,
    activation_time_summary,
    experiment_segment_summary,
    monthly_stickiness_summary,
    plan_conversion_summary,
    query_df,
    required_sample_size,
    revenue_channel_summary,
    revenue_concentration_summary,
    sample_ratio_test,
    sample_size_progress,
    subscription_movement_summary,
    two_proportion_test,
)

st.set_page_config(page_title="ProductPulse | Product Analytics", page_icon="📈", layout="wide")
st.title("📈 ProductPulse")
st.caption("Product analytics & growth intelligence · PostgreSQL-backed portfolio demo")

try:
    kpis = query_df("""
        SELECT (SELECT COUNT(*) FROM customers) customers,
               (SELECT COUNT(DISTINCT customer_id) FROM events
                WHERE occurred_at >= (SELECT MAX(occurred_at) FROM events) - INTERVAL '30 days') mau_30d,
               (SELECT COUNT(*) FROM subscriptions WHERE status='active') paid_customers,
               (SELECT COALESCE(SUM(monthly_price),0) FROM subscriptions WHERE status='active') mrr
    """)
    a, b, c, d = st.columns(4)
    a.metric("Synthetic customers", f"{int(kpis.customers.iloc[0]):,}")
    b.metric("Active in last 30 days", f"{int(kpis.mau_30d.iloc[0]):,}")
    c.metric("Active subscriptions", f"{int(kpis.paid_customers.iloc[0]):,}")
    d.metric("Monthly recurring revenue", f"${float(kpis.mrr.iloc[0]):,.0f}")

    left, right = st.columns(2)
    with left:
        st.subheader("Activation funnel")
        funnel = query_df("""
            WITH customer_steps AS (
              SELECT customer_id,BOOL_OR(event_name='signup') signed_up,
                BOOL_OR(event_name='onboarding_complete') onboarded,
                BOOL_OR(event_name='project_created') created_project
              FROM events GROUP BY customer_id
            )
            SELECT step,users FROM (
              SELECT 1 sort,'Signed up' step,COUNT(*) FILTER(WHERE signed_up) users FROM customer_steps
              UNION ALL SELECT 2,'Completed onboarding',COUNT(*) FILTER(WHERE signed_up AND onboarded) FROM customer_steps
              UNION ALL SELECT 3,'Created a project',COUNT(*) FILTER(WHERE signed_up AND onboarded AND created_project) FROM customer_steps
            ) x ORDER BY sort
        """)
        st.plotly_chart(px.funnel(funnel, x="users", y="step", title="Signup → activation"), use_container_width=True)
    with right:
        st.subheader("Monthly acquisition")
        signups = query_df("SELECT date_trunc('month',created_at)::date month,acquisition_channel,COUNT(*) signups FROM customers GROUP BY 1,2 ORDER BY 1")
        st.plotly_chart(px.bar(signups, x="month", y="signups", color="acquisition_channel", title="New customers by channel"), use_container_width=True)

    left, right = st.columns(2)
    with left:
        st.subheader("Monthly active users")
        mau = query_df("SELECT date_trunc('month',occurred_at)::date month,COUNT(DISTINCT customer_id) mau FROM events GROUP BY 1 ORDER BY 1")
        st.plotly_chart(px.line(mau, x="month", y="mau", markers=True), use_container_width=True)
    with right:
        st.subheader("Feature adoption")
        features = query_df("SELECT feature_name,COUNT(DISTINCT customer_id) users FROM events WHERE event_name='feature_used' GROUP BY 1 ORDER BY 2 DESC")
        st.plotly_chart(px.bar(features, x="users", y="feature_name", orientation="h"), use_container_width=True)

    st.subheader("Monthly engagement stickiness")
    monthly_activity = query_df("""
        WITH event_days AS (
          SELECT (occurred_at AT TIME ZONE 'UTC')::date AS day, customer_id
          FROM events
        ), calendar AS (
          SELECT generate_series(
            date_trunc('month', MIN(day)::timestamp),
            MAX(day)::timestamp,
            INTERVAL '1 day'
          )::date AS day
          FROM event_days
        ), daily_activity AS (
          SELECT day, COUNT(DISTINCT customer_id) AS dau
          FROM event_days GROUP BY day
        ), monthly_active AS (
          SELECT date_trunc('month', day::timestamp)::date AS month,
                 COUNT(DISTINCT customer_id) AS mau
          FROM event_days GROUP BY 1
        ), monthly_average_daily AS (
          SELECT date_trunc('month', calendar.day::timestamp)::date AS month,
                 AVG(COALESCE(daily_activity.dau, 0)) AS average_dau
          FROM calendar
          LEFT JOIN daily_activity USING (day)
          GROUP BY 1
        )
        SELECT monthly_average_daily.month,
               monthly_average_daily.average_dau,
               monthly_active.mau
        FROM monthly_average_daily
        JOIN monthly_active USING (month)
        ORDER BY month
    """)
    stickiness = monthly_stickiness_summary(monthly_activity)
    if stickiness.empty:
        st.info("No event activity is available to calculate monthly stickiness.")
    else:
        stickiness_chart = px.line(
            stickiness,
            x="month",
            y="stickiness_rate",
            markers=True,
            hover_data=["average_dau", "mau"],
            title="Average daily active users as a share of monthly active users",
            labels={"month": "Month", "stickiness_rate": "DAU / MAU"},
        )
        stickiness_chart.update_yaxes(tickformat=".0%", range=[0, 1])
        st.plotly_chart(stickiness_chart, use_container_width=True)

    st.subheader("Retention by signup cohort")
    retention = query_df("""
        WITH activity AS (
          SELECT DISTINCT date_trunc('month',c.created_at)::date cohort,
            ((EXTRACT(YEAR FROM e.occurred_at)-EXTRACT(YEAR FROM c.created_at))*12 +
             EXTRACT(MONTH FROM e.occurred_at)-EXTRACT(MONTH FROM c.created_at))::int age,
            c.customer_id FROM customers c JOIN events e USING(customer_id)
        ), sizes AS (SELECT date_trunc('month',created_at)::date cohort,COUNT(*) n FROM customers GROUP BY 1)
        SELECT a.cohort,a.age,ROUND(COUNT(*)::numeric/s.n,3) retention
        FROM activity a JOIN sizes s USING(cohort) GROUP BY 1,2,s.n ORDER BY 1,2
    """)
    if not retention.empty:
        heat = retention.pivot(index="cohort", columns="age", values="retention")
        st.dataframe(heat.style.format("{:.0%}").background_gradient(cmap="Blues", axis=None), use_container_width=True)

    st.subheader("Activation by acquisition channel")
    channel_counts = query_df("""
        SELECT c.acquisition_channel,
               COUNT(*) AS signups,
               COUNT(*) FILTER (
                 WHERE EXISTS (
                   SELECT 1 FROM events e
                   WHERE e.customer_id = c.customer_id
                     AND e.event_name = 'onboarding_complete'
                 )
               ) AS activated
        FROM customers c
        GROUP BY c.acquisition_channel
        ORDER BY c.acquisition_channel
    """)
    channel_summary = activation_channel_summary(channel_counts)
    channel_chart = px.bar(
        channel_summary,
        x="acquisition_channel",
        y="activation_rate",
        hover_data=["signups", "activated"],
        title="Onboarding completion rate by acquisition channel",
        labels={
            "acquisition_channel": "Acquisition channel",
            "activation_rate": "Activation rate",
        },
    )
    channel_chart.update_yaxes(tickformat=".0%", range=[0, 1])
    st.plotly_chart(channel_chart, use_container_width=True)

    st.subheader("Time to activation by channel")
    activation_times = query_df("""
        WITH customer_activation AS (
          SELECT c.customer_id,
                 c.acquisition_channel,
                 c.created_at::timestamp AT TIME ZONE 'UTC' AS signup_at,
                 MIN(e.occurred_at) FILTER (
                   WHERE e.event_name = 'onboarding_complete'
                 ) AS activated_at
          FROM customers c
          LEFT JOIN events e ON e.customer_id = c.customer_id
          GROUP BY c.customer_id, c.acquisition_channel, c.created_at
        )
        SELECT acquisition_channel,
               COUNT(*) FILTER (WHERE activated_at IS NOT NULL) AS activated_users,
               percentile_cont(0.5) WITHIN GROUP (
                 ORDER BY EXTRACT(EPOCH FROM (activated_at - signup_at)) / 3600
               ) FILTER (WHERE activated_at IS NOT NULL) AS median_hours_to_activate
        FROM customer_activation
        GROUP BY acquisition_channel
        ORDER BY acquisition_channel
    """)
    activation_time_data = activation_time_summary(activation_times)
    st.caption("Median time is measured from signup to the first onboarding-complete event, among activated customers.")
    time_chart = px.bar(
        activation_time_data,
        x="acquisition_channel",
        y="median_days_to_activate",
        hover_data=["activated_users", "median_hours_to_activate"],
        title="Median days to onboarding completion",
        labels={
            "acquisition_channel": "Acquisition channel",
            "median_days_to_activate": "Median days",
        },
    )
    st.plotly_chart(time_chart, use_container_width=True)

    st.subheader("Monthly recurring revenue by acquisition channel")
    channel_revenue = query_df("""
        SELECT c.acquisition_channel,
               COUNT(DISTINCT s.customer_id) FILTER (
                 WHERE s.status = 'active'
               ) AS active_customers,
               COALESCE(SUM(s.monthly_price) FILTER (
                 WHERE s.status = 'active'
               ), 0) AS mrr
        FROM customers c
        LEFT JOIN subscriptions s ON s.customer_id = c.customer_id
        GROUP BY c.acquisition_channel
        ORDER BY c.acquisition_channel
    """)
    revenue_summary = revenue_channel_summary(channel_revenue)
    revenue_chart = px.bar(
        revenue_summary,
        x="acquisition_channel",
        y="mrr",
        hover_data=["active_customers", "mrr_per_active_customer"],
        title="Active subscription revenue by acquisition channel",
        labels={
            "acquisition_channel": "Acquisition channel",
            "mrr": "Monthly recurring revenue ($)",
        },
    )
    revenue_chart.update_yaxes(tickprefix="$")
    st.plotly_chart(revenue_chart, use_container_width=True)

    st.subheader("Recurring revenue concentration by channel")
    concentration = revenue_concentration_summary(
        revenue_summary[["acquisition_channel", "mrr"]]
    )
    concentration_chart = px.bar(
        concentration,
        x="acquisition_channel",
        y="mrr_share",
        hover_data=["mrr", "cumulative_mrr_share"],
        title="Each channel's share of current monthly recurring revenue",
        labels={
            "acquisition_channel": "Acquisition channel",
            "mrr_share": "Share of MRR",
            "mrr": "Monthly recurring revenue ($)",
            "cumulative_mrr_share": "Cumulative MRR share",
        },
    )
    concentration_chart.update_yaxes(tickformat=".0%", range=[0, 1])
    st.plotly_chart(concentration_chart, use_container_width=True)
    st.dataframe(
        concentration[["acquisition_channel", "mrr", "mrr_share", "cumulative_mrr_share"]].style.format({
            "mrr": "${:,.2f}",
            "mrr_share": "{:.1%}",
            "cumulative_mrr_share": "{:.1%}",
        }),
        hide_index=True,
        use_container_width=True,
    )

    st.subheader("Active subscription rate by customer plan")
    plan_counts = query_df("""
        SELECT c.plan,
               COUNT(DISTINCT c.customer_id) AS customers,
               COUNT(DISTINCT s.customer_id) FILTER (
                 WHERE s.status = 'active'
               ) AS paid_customers
        FROM customers c
        LEFT JOIN subscriptions s ON s.customer_id = c.customer_id
        GROUP BY c.plan
        ORDER BY c.plan
    """)
    plan_summary = plan_conversion_summary(plan_counts)
    plan_chart = px.bar(
        plan_summary,
        x="plan",
        y="conversion_rate",
        hover_data=["customers", "paid_customers"],
        title="Customers with an active subscription by customer plan",
        labels={"plan": "Customer plan", "conversion_rate": "Active subscription rate"},
    )
    plan_chart.update_yaxes(tickformat=".0%", range=[0, 1])
    st.plotly_chart(plan_chart, use_container_width=True)

    st.subheader("Monthly subscription movement")
    subscription_movement = query_df("""
        WITH bounds AS (
          SELECT date_trunc('month', MIN(started_at)) AS first_month,
                 date_trunc('month', GREATEST(MAX(started_at), COALESCE(MAX(ended_at), MAX(started_at)))) AS last_month
          FROM subscriptions
        ), months AS (
          SELECT generate_series(first_month, last_month, INTERVAL '1 month')::date AS month
          FROM bounds
          WHERE first_month IS NOT NULL
        )
        SELECT months.month,
               COUNT(s.subscription_id) FILTER (
                 WHERE s.started_at >= months.month
                   AND s.started_at < months.month + INTERVAL '1 month'
               ) AS new_subscriptions,
               COUNT(s.subscription_id) FILTER (
                 WHERE s.ended_at >= months.month
                   AND s.ended_at < months.month + INTERVAL '1 month'
               ) AS churned_subscriptions,
               COUNT(s.subscription_id) FILTER (
                 WHERE s.started_at < months.month
                   AND (s.ended_at IS NULL OR s.ended_at >= months.month)
               ) AS active_at_start
        FROM months
        LEFT JOIN subscriptions s
          ON s.started_at < months.month + INTERVAL '1 month'
         AND (s.ended_at IS NULL OR s.ended_at >= months.month)
        GROUP BY months.month
        ORDER BY months.month
    """)
    movement_summary = subscription_movement_summary(subscription_movement)
    if movement_summary.empty:
        st.info("No subscriptions are available for monthly movement analysis.")
    else:
        st.plotly_chart(
            px.bar(
                movement_summary,
                x="month",
                y="net_adds",
                title="Net subscription adds by month",
                labels={"month": "Month", "net_adds": "Net adds"},
            ),
            use_container_width=True,
        )
        st.plotly_chart(
            px.line(
                movement_summary,
                x="month",
                y="churn_rate",
                markers=True,
                hover_data=["active_at_start", "churned_subscriptions"],
                title="Monthly subscription churn rate",
                labels={"month": "Month", "churn_rate": "Churn rate"},
            ).update_yaxes(tickformat=".0%"),
            use_container_width=True,
        )

    st.subheader("A/B experiment: onboarding conversion")
    confidence_level = st.select_slider(
        "Confidence interval",
        options=[0.90, 0.95, 0.99],
        value=0.95,
        format_func=lambda value: f"{value:.0%}",
    )
    expected_control_share = st.slider(
        "Expected control allocation",
        min_value=0.10,
        max_value=0.90,
        value=0.50,
        step=0.05,
        format="%.0f%%",
    )
    plan_baseline = st.number_input(
        "Planning baseline conversion",
        min_value=1.0,
        max_value=95.0,
        value=12.0,
        step=1.0,
        format="%.1f%%",
    ) / 100
    plan_lift = st.number_input(
        "Minimum detectable lift (percentage points)",
        min_value=0.1,
        max_value=20.0,
        value=3.0,
        step=0.5,
        format="%.1f%%",
    ) / 100
    plan_power = st.slider("Planning statistical power", 0.60, 0.95, 0.80, step=0.05)
    plan = required_sample_size(
        plan_baseline,
        plan_lift,
        significance_level=1 - confidence_level,
        power=plan_power,
        expected_control_share=expected_control_share,
    )
    st.caption(
        f"Planning estimate: {plan['control_sample_size']:,} control and "
        f"{plan['treatment_sample_size']:,} treatment users "
        f"({plan['total_sample_size']:,} total) to detect a {plan_lift:.1%} lift "
        f"at {confidence_level:.0%} confidence and {plan_power:.0%} power."
    )
    experiment = query_df("SELECT variant,COUNT(*) assigned,COUNT(*) FILTER(WHERE converted) converted FROM experiment_assignments WHERE experiment_id='EXP_ONBOARDING_01' GROUP BY 1 ORDER BY 1")
    st.subheader("Onboarding experiment by customer plan")
    segment_counts = query_df("""
        SELECT c.plan AS segment,
               ea.variant,
               COUNT(*) AS assigned,
               COUNT(*) FILTER (WHERE ea.converted) AS converted
        FROM experiment_assignments ea
        JOIN customers c USING (customer_id)
        WHERE ea.experiment_id = 'EXP_ONBOARDING_01'
        GROUP BY c.plan, ea.variant
        ORDER BY c.plan, ea.variant
    """)
    segment_summary = experiment_segment_summary(segment_counts)
    complete_segments = segment_summary.loc[segment_summary["absolute_lift"].notna()]
    if complete_segments.empty:
        st.info("No plan segment has both experiment variants assigned yet.")
    else:
        segment_rates = complete_segments.melt(
            id_vars="segment",
            value_vars=["control_rate", "treatment_rate"],
            var_name="variant",
            value_name="conversion_rate",
        )
        segment_rates["variant"] = segment_rates["variant"].map({
            "control_rate": "Control",
            "treatment_rate": "Treatment",
        })
        segment_chart = px.bar(
            segment_rates,
            x="segment",
            y="conversion_rate",
            color="variant",
            barmode="group",
            title="Onboarding conversion by plan and experiment variant",
            labels={"segment": "Customer plan", "conversion_rate": "Conversion rate"},
        )
        segment_chart.update_yaxes(tickformat=".0%", range=[0, 1])
        st.plotly_chart(segment_chart, use_container_width=True)
        st.dataframe(
            complete_segments[[
                "segment", "control_assigned", "control_rate", "treatment_assigned",
                "treatment_rate", "absolute_lift", "p_value", "significant",
            ]].style.format({
                "control_rate": "{:.1%}",
                "treatment_rate": "{:.1%}",
                "absolute_lift": "{:+.1%}",
                "p_value": "{:.3f}",
            }),
            hide_index=True,
            use_container_width=True,
        )
    if set(experiment.variant) == {"control", "treatment"}:
        counts = experiment.set_index("variant")
        result = two_proportion_test(int(counts.loc["control", "converted"]), int(counts.loc["control", "assigned"]),
                                     int(counts.loc["treatment", "converted"]), int(counts.loc["treatment", "assigned"]),
                                     confidence_level=confidence_level)
        ratio = sample_ratio_test(
            int(counts.loc["control", "assigned"]),
            int(counts.loc["treatment", "assigned"]),
            expected_control_share=expected_control_share,
        )
        enrollment = sample_size_progress(
            plan["control_sample_size"],
            plan["treatment_sample_size"],
            int(counts.loc["control", "assigned"]),
            int(counts.loc["treatment", "assigned"]),
        )
        st.progress(enrollment["completion_fraction"], text="Experiment enrollment against planned sample size")
        if enrollment["complete"]:
            st.success("Both experiment arms have reached the planned sample size.")
        else:
            st.caption(
                f"Additional enrollment target: {enrollment['control_remaining']:,} control "
                f"and {enrollment['treatment_remaining']:,} treatment users."
            )
        x, y, z = st.columns(3)
        x.metric("Control conversion", f"{result['control_rate']:.1%}")
        y.metric("Treatment conversion", f"{result['treatment_rate']:.1%}", f"{result['absolute_lift']:+.1%}")
        significance_percent = (1 - confidence_level) * 100
        z.metric("Two-sided p-value", f"{result['p_value']:.3f}", f"Significant at {significance_percent:g}%" if result["significant"] else f"Not significant at {significance_percent:g}%")
        lift_low, lift_high = result["absolute_lift_ci"]
        st.caption(f"{confidence_level:.0%} score interval for absolute lift: {lift_low:+.1%} to {lift_high:+.1%}.")
        st.caption("Two-sided pooled two-proportion z-test; interpret as an educational demo, not a launch decision.")
        if ratio["sample_ratio_mismatch"]:
            st.warning(f"Assignment counts differ from the expected {expected_control_share:.0%}/{1 - expected_control_share:.0%} control/treatment split (sample-ratio p={ratio['p_value']:.4f}). Check experiment allocation and exposure logging.")
        else:
            st.caption(f"Sample-ratio check: {ratio['control_share']:.1%} control observed vs {expected_control_share:.0%} expected; p={ratio['p_value']:.3f} (0.001 review threshold).")
        st.dataframe(experiment, hide_index=True, use_container_width=True)
except (ImportError, RuntimeError, ValueError):  # Show setup guidance for unavailable database dependencies.
    st.warning("Connect the PostgreSQL database to explore the dashboard.")
    st.code("docker compose up -d postgres\npython -m productpulse.etl --generate --load\nstreamlit run app.py")
    st.caption("Check DATABASE_URL and confirm that PostgreSQL is running.")

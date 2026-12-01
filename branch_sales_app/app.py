import os
import re
import joblib
import pandas as pd
import streamlit as st
import plotly.express as px

from databricks import sql
from databricks.sdk.core import Config


st.set_page_config(
    page_title="The Majlis | Restaurant Analytics",
    page_icon="🍽️",
    layout="wide",
)

st.markdown(
    """
    <style>
    [data-testid="stMetric"] {
        background: #171c24;
        border: 1px solid #343b49;
        border-radius: 12px;
        padding: 16px 18px;
        min-height: 112px;
    }
    [data-testid="stMetricValue"] {
        font-size: clamp(1.15rem, 1.8vw, 1.8rem);
        white-space: normal;
        overflow-wrap: anywhere;
    }
    [data-testid="stMetricLabel"] {
        font-size: 0.9rem;
        white-space: normal;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# ---------- Databricks connection and data ----------

def get_connection():
    config = Config()
    hostname = config.host.replace("https://", "").replace("http://", "").rstrip("/")
    warehouse_id = os.environ["DATABRICKS_WAREHOUSE_ID"]

    return sql.connect(
        server_hostname=hostname,
        http_path=f"/sql/1.0/warehouses/{warehouse_id}",
        credentials_provider=lambda: config.authenticate,
    )


@st.cache_data(ttl=900)
def load_table(table_name):
    if not re.fullmatch(
        r"[A-Za-z0-9_]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+",
        table_name,
    ):
        raise ValueError(f"Unexpected table name: {table_name}")

    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT * FROM {table_name}")
            return cursor.fetchall_arrow().to_pandas()


@st.cache_resource
def load_forecast_bundle():
    return joblib.load("branch_sales_forecast.joblib")


def get_table(env_name):
    table_name = os.getenv(env_name)
    if not table_name:
        raise RuntimeError(f"Missing app.yaml resource setting: {env_name}")
    return load_table(table_name)


def add_branch_details(data, branch_table):
    """Add concept and emirate where those columns aren't already present."""
    if "branch_id" not in data.columns or "branch_id" not in branch_table.columns:
        return data

    possible_details = [
        "concept",
        "emirate",
        "seats",
        "has_drive_thru",
        "offers_delivery",
        "monthly_rent_aed",
    ]
    details = [
        col for col in possible_details
        if col in branch_table.columns and col not in data.columns
    ]

    if not details:
        return data

    branch_info = branch_table[["branch_id"] + details].drop_duplicates("branch_id")
    return data.merge(branch_info, on="branch_id", how="left")


def to_number(data, columns):
    for column in columns:
        if column in data.columns:
            data[column] = pd.to_numeric(data[column], errors="coerce")
    return data


def sum_column(data, column):
    if column not in data.columns:
        return 0
    return pd.to_numeric(data[column], errors="coerce").sum()


def compact_money(value):
    value = float(value or 0)
    if abs(value) >= 1_000_000:
        return f"AED {value / 1_000_000:,.2f}M"
    if abs(value) >= 1_000:
        return f"AED {value / 1_000:,.1f}K"
    return f"AED {value:,.0f}"


def show_kpis(values):
    """Show up to three KPI cards per row, with wrapping labels and values."""
    for start in range(0, len(values), 3):
        row = values[start:start + 3]
        columns = st.columns(len(row))
        for column, (label, value) in zip(columns, row):
            column.metric(label, value)


def label_bars(fig):
    fig.update_traces(textposition="outside", cliponaxis=False)
    fig.update_layout(
        margin=dict(l=20, r=65, t=60, b=35),
        legend_title_text="",
    )
    return fig


def add_common_filters(data, branch, concept, date_column):
    result = data.copy()

    if branch != "All" and "branch_id" in result.columns:
        result = result[result["branch_id"].astype(str) == branch]

    if concept != "All" and "concept" in result.columns:
        result = result[result["concept"].astype(str) == concept]

    if date_column in result.columns and start_date and end_date:
        dates = pd.to_datetime(result[date_column], errors="coerce")
        result = result[
            (dates.dt.date >= start_date) &
            (dates.dt.date <= end_date)
        ]

    return result


# Load the five tables configured as app resources.
try:
    daily = get_table("DAILY_OPERATIONS_TABLE")
    channels = get_table("CHANNEL_DAILY_TABLE")
    item_sales = get_table("ITEM_MONTHLY_SALES_TABLE")
    branches = get_table("BRANCHES_TABLE")
    menu_items = get_table("MENU_ITEMS_TABLE")
except Exception as error:
    st.error("The app could not load its Databricks tables.")
    st.code(str(error))
    st.stop()


# Normalize common types.
for frame in (daily, channels, item_sales):
    for date_column in ("business_date", "business_month"):
        if date_column in frame.columns:
            frame[date_column] = pd.to_datetime(
                frame[date_column],
                errors="coerce",
            )

for frame in (daily, channels, item_sales, branches):
    if "branch_id" in frame.columns:
        frame["branch_id"] = frame["branch_id"].astype(str)

daily = to_number(
    daily,
    [
        "net_sales_aed", "orders_count", "covers", "discounts_aed",
        "aggregator_commission_aed", "net_revenue_aed", "food_cost_aed",
        "waste_cost_aed", "labour_hours", "labour_cost_aed",
        "prime_cost_pct", "avg_review_score",
    ],
)
channels = to_number(
    channels,
    [
        "net_sales_aed", "orders_count", "discounts_aed",
        "aggregator_commission_aed",
    ],
)
item_sales = to_number(
    item_sales,
    ["quantity_sold", "gross_sales_aed", "gross_margin_aed", "food_cost_aed"],
)

daily = add_branch_details(daily, branches)
channels = add_branch_details(channels, branches)

# Add item names and categories to item-level sales.
if "item_id" in item_sales.columns and "item_id" in menu_items.columns:
    item_details = [
        col for col in
        ["item_id", "item_name", "name", "menu_category", "category"]
        if col in menu_items.columns and col not in item_sales.columns
    ]
    if item_details:
        item_sales = item_sales.merge(
            menu_items[["item_id"] + item_details].drop_duplicates("item_id"),
            on="item_id",
            how="left",
        )

item_sales = add_branch_details(item_sales, branches)


# ---------- Navigation and filters ----------

st.sidebar.title("THE MAJLIS")
page = st.sidebar.radio(
    "Go to",
    ["Executive", "Branch & Channel", "Menu Performance", "Sales Forecast"],
)
st.sidebar.caption("App access is protected by Databricks sign-in.")

branch_values = (
    sorted(branches["branch_id"].dropna().astype(str).unique())
    if "branch_id" in branches.columns else []
)
concept_values = (
    sorted(branches["concept"].dropna().astype(str).unique())
    if "concept" in branches.columns else []
)
emirate_values = (
    sorted(branches["emirate"].dropna().astype(str).unique())
    if "emirate" in branches.columns else []
)

selected_branch = st.sidebar.selectbox("Branch", ["All"] + branch_values)
selected_concept = st.sidebar.selectbox("Concept", ["All"] + concept_values)
selected_emirate = st.sidebar.selectbox("Emirate", ["All"] + emirate_values)

# Date filter uses the daily data's date range.
if "business_date" in daily.columns and daily["business_date"].notna().any():
    min_date = daily["business_date"].min().date()
    max_date = daily["business_date"].max().date()
    date_range = st.sidebar.date_input(
        "Date range",
        value=(min_date, max_date),
        min_value=min_date,
        max_value=max_date,
    )
    if isinstance(date_range, tuple) and len(date_range) == 2:
        start_date, end_date = date_range
    else:
        start_date, end_date = min_date, max_date
else:
    start_date, end_date = None, None

selected_channel = "All"
if "order_channel" in channels.columns:
    channel_values = sorted(channels["order_channel"].dropna().astype(str).unique())
    selected_channel = st.sidebar.selectbox(
        "Order Channel",
        ["All"] + channel_values,
    )


# Apply filters to each data grain.
daily_filtered = add_common_filters(
    daily, selected_branch, selected_concept, "business_date"
)
channel_filtered = add_common_filters(
    channels, selected_branch, selected_concept, "business_date"
)
items_filtered = add_common_filters(
    item_sales, selected_branch, selected_concept, "business_month"
)

if selected_emirate != "All":
    for name, frame in (
        ("daily", daily_filtered),
        ("channel", channel_filtered),
        ("items", items_filtered),
    ):
        if "emirate" in frame.columns:
            filtered = frame[frame["emirate"].astype(str) == selected_emirate]
            if name == "daily":
                daily_filtered = filtered
            elif name == "channel":
                channel_filtered = filtered
            else:
                items_filtered = filtered

if selected_channel != "All" and "order_channel" in channel_filtered.columns:
    channel_filtered = channel_filtered[
        channel_filtered["order_channel"].astype(str) == selected_channel
    ]


# ---------- Executive page ----------

if page == "Executive":
    st.title("Executive Dashboard")

    # Channel-specific sales/orders come from channel_daily.
    sales_data = channel_filtered if selected_channel != "All" else daily_filtered
    net_sales = sum_column(sales_data, "net_sales_aed")
    orders = sum_column(sales_data, "orders_count")
    aov = net_sales / orders if orders else 0

    review = (
        daily_filtered["avg_review_score"].mean()
        if "avg_review_score" in daily_filtered.columns else None
    )
    prime = (
        daily_filtered["prime_cost_pct"].mean()
        if "prime_cost_pct" in daily_filtered.columns else None
    )

    show_kpis([
        ("Total Net Sales", compact_money(net_sales)),
        ("Total Orders", f"{orders:,.0f}"),
        ("Average Order Value", compact_money(aov)),
        ("Average Review Score", f"{review:.2f} / 5" if pd.notna(review) else "—"),
        ("Average Prime Cost", f"{prime:.2f}%" if pd.notna(prime) else "—"),
    ])

    left, right = st.columns(2)

    if {"business_month", "net_sales_aed"}.issubset(daily_filtered.columns):
        monthly = (
            daily_filtered.groupby("business_month", as_index=False)["net_sales_aed"]
            .sum()
            .sort_values("business_month")
        )
        monthly["sales_millions"] = monthly["net_sales_aed"] / 1_000_000
        fig = px.line(
            monthly,
            x="business_month",
            y="sales_millions",
            markers=True,
            title="Net Sales Over Time",
            labels={
                "business_month": "Month",
                "sales_millions": "Net Sales (AED millions)",
            },
        )
        fig.update_traces(
            mode="lines+markers+text",
            text=monthly["sales_millions"].map(lambda value: f"{value:.1f}M"),
            textposition="top center",
        )
        left.plotly_chart(fig, use_container_width=True)

    if {"branch_id", "net_sales_aed"}.issubset(daily_filtered.columns):
        branch_sales = (
            daily_filtered.groupby("branch_id", as_index=False)["net_sales_aed"]
            .sum()
            .sort_values("net_sales_aed")
        )
        fig = px.bar(
            branch_sales,
            x="net_sales_aed",
            y="branch_id",
            orientation="h",
            text_auto=".2s",
            title="Total Net Sales by Branch",
            labels={"branch_id": "Branch", "net_sales_aed": "Net Sales (AED)"},
        )
        right.plotly_chart(label_bars(fig), use_container_width=True)

    left, right = st.columns(2)

    if {"order_channel", "net_sales_aed", "orders_count"}.issubset(channel_filtered.columns):
        channel_mix = channel_filtered.groupby("order_channel", as_index=False).agg(
            sales=("net_sales_aed", "sum"),
            orders=("orders_count", "sum"),
        )
        if channel_mix["sales"].sum():
            channel_mix["Sales Share %"] = channel_mix["sales"] / channel_mix["sales"].sum() * 100
        else:
            channel_mix["Sales Share %"] = 0
        if channel_mix["orders"].sum():
            channel_mix["Order Share %"] = channel_mix["orders"] / channel_mix["orders"].sum() * 100
        else:
            channel_mix["Order Share %"] = 0

        mix_long = channel_mix.melt(
            id_vars="order_channel",
            value_vars=["Sales Share %", "Order Share %"],
            var_name="Measure",
            value_name="Share",
        )
        fig = px.bar(
            mix_long,
            x="order_channel",
            y="Share",
            color="Measure",
            barmode="group",
            text_auto=".1f",
            title="Share of Net Sales vs. Orders by Channel",
            labels={"order_channel": "Order Channel", "Share": "Share (%)"},
        )
        fig.update_traces(texttemplate="%{y:.1f}%", textposition="outside", cliponaxis=False)
        left.plotly_chart(fig, use_container_width=True)

    if {"branch_id", "prime_cost_pct"}.issubset(daily_filtered.columns):
        prime_branch = (
            daily_filtered.groupby("branch_id", as_index=False)["prime_cost_pct"]
            .mean()
            .sort_values("prime_cost_pct")
        )
        fig = px.bar(
            prime_branch,
            x="prime_cost_pct",
            y="branch_id",
            orientation="h",
            text_auto=".2f",
            title="Prime Cost % by Branch",
            labels={
                "branch_id": "Branch",
                "prime_cost_pct": "Prime Cost (%)",
            },
        )
        fig.update_traces(texttemplate="%{x:.2f}%", textposition="outside", cliponaxis=False)
        right.plotly_chart(fig, use_container_width=True)

    if {"day_of_week", "net_sales_aed"}.issubset(daily_filtered.columns):
        weekday = daily_filtered.groupby("day_of_week", as_index=False).agg(
            average_sales=("net_sales_aed", "mean"),
        )
        weekday_order = [
            "Monday", "Tuesday", "Wednesday", "Thursday",
            "Friday", "Saturday", "Sunday",
        ]
        weekday["day_of_week"] = pd.Categorical(
            weekday["day_of_week"],
            categories=weekday_order,
            ordered=True,
        )
        weekday = weekday.sort_values("day_of_week")
        fig = px.bar(
            weekday,
            x="day_of_week",
            y="average_sales",
            text_auto=".2s",
            title="Average Daily Net Sales by Weekday",
            labels={"day_of_week": "Day", "average_sales": "Average Net Sales (AED)"},
        )
        st.plotly_chart(label_bars(fig), use_container_width=True)


# ---------- Branch & Channel page ----------

elif page == "Branch & Channel":
    st.title("Branch & Channel")

    total_sales = sum_column(daily_filtered, "net_sales_aed")

    if {"branch_id", "business_date", "net_sales_aed"}.issubset(daily_filtered.columns):
        per_branch_day = daily_filtered.groupby(
            ["branch_id", "business_date"], as_index=False
        )["net_sales_aed"].sum()
        average_daily_branch_sales = per_branch_day["net_sales_aed"].mean()
    else:
        average_daily_branch_sales = 0

    if "order_channel" in channel_filtered.columns:
        aggregator = channel_filtered[
            channel_filtered["order_channel"].astype(str)
            .str.contains("Aggregator", case=False, na=False)
        ].copy()
    else:
        aggregator = channel_filtered.iloc[0:0].copy()

    aggregator_sales = sum_column(aggregator, "net_sales_aed")
    aggregator_commission = sum_column(aggregator, "aggregator_commission_aed")
    discount_total = sum_column(channel_filtered, "discounts_aed")
    discount_pct = discount_total / total_sales * 100 if total_sales else 0
    commission_pct = (
        aggregator_commission / aggregator_sales * 100 if aggregator_sales else 0
    )

    show_kpis([
        ("Avg Daily Sales per Branch-Day", compact_money(average_daily_branch_sales)),
        ("Total Net Sales", compact_money(total_sales)),
        ("Aggregator Sales", compact_money(aggregator_sales)),
        ("Discounts / Net Sales", f"{discount_pct:.2f}%"),
        ("Aggregator Commission Rate", f"{commission_pct:.2f}%"),
    ])

    left, right = st.columns(2)

    if {"order_channel", "net_sales_aed"}.issubset(channel_filtered.columns):
        by_channel = channel_filtered.groupby("order_channel", as_index=False)["net_sales_aed"].sum()
        by_channel = by_channel.sort_values("net_sales_aed")
        fig = px.bar(
            by_channel,
            x="net_sales_aed",
            y="order_channel",
            orientation="h",
            text_auto=".2s",
            title="Net Sales by Channel",
            labels={"order_channel": "Order Channel", "net_sales_aed": "Net Sales (AED)"},
        )
        left.plotly_chart(label_bars(fig), use_container_width=True)

    if {"branch_id", "order_channel", "net_sales_aed"}.issubset(channel_filtered.columns):
        branch_channel = channel_filtered.groupby(
            ["branch_id", "order_channel"], as_index=False
        )["net_sales_aed"].sum()
        fig = px.bar(
            branch_channel,
            x="net_sales_aed",
            y="branch_id",
            color="order_channel",
            orientation="h",
            barmode="stack",
            text_auto=".2s",
            title="Channel Sales by Branch",
            labels={
                "branch_id": "Branch",
                "order_channel": "Order Channel",
                "net_sales_aed": "Net Sales (AED)",
            },
        )
        right.plotly_chart(fig, use_container_width=True)

    if not aggregator.empty and "concept" in aggregator.columns:
        if "aggregator_commission_aed" not in aggregator.columns:
            aggregator["aggregator_commission_aed"] = 0
        aggregator["revenue_after_commission"] = (
            aggregator["net_sales_aed"] - aggregator["aggregator_commission_aed"]
        )
        concept_summary = aggregator.groupby("concept", as_index=False).agg(
            aggregator_sales=("net_sales_aed", "sum"),
            commission=("aggregator_commission_aed", "sum"),
            revenue_after_commission=("revenue_after_commission", "sum"),
        )
        fig = px.bar(
            concept_summary,
            x="concept",
            y=["aggregator_sales", "commission", "revenue_after_commission"],
            barmode="group",
            text_auto=".2s",
            title="Aggregator Sales, Commission and Revenue by Concept",
            labels={
                "concept": "Restaurant Concept",
                "value": "Amount (AED)",
                "variable": "Measure",
            },
        )
        st.plotly_chart(fig, use_container_width=True)


# ---------- Menu Performance page ----------

elif page == "Menu Performance":
    st.title("Menu Performance")

    category_column = next(
        (col for col in ["menu_category", "category"] if col in items_filtered.columns),
        None,
    )
    item_name_column = next(
        (col for col in ["item_name", "name", "menu_item_name"] if col in items_filtered.columns),
        None,
    )

    if category_column:
        categories = sorted(items_filtered[category_column].dropna().astype(str).unique())
        selected_category = st.selectbox("Menu Category", ["All"] + categories)
        if selected_category != "All":
            items_filtered = items_filtered[
                items_filtered[category_column].astype(str) == selected_category
            ]
    else:
        st.info("No menu category column was found in the item sales data.")

    units = sum_column(items_filtered, "quantity_sold")
    gross_sales = sum_column(items_filtered, "gross_sales_aed")
    gross_margin = sum_column(items_filtered, "gross_margin_aed")
    margin_pct = gross_margin / gross_sales * 100 if gross_sales else 0

    top_item = "—"
    if item_name_column and "quantity_sold" in items_filtered.columns:
        top_items_ranked = (
            items_filtered.groupby(item_name_column)["quantity_sold"]
            .sum()
            .sort_values(ascending=False)
        )
        if not top_items_ranked.empty:
            top_item = str(top_items_ranked.index[0])

    show_kpis([
        ("Total Units Sold", f"{units / 1_000_000:.2f}M"),
        ("Menu Gross Sales", compact_money(gross_sales)),
        ("Menu Gross Margin", compact_money(gross_margin)),
        ("Menu Gross Margin %", f"{margin_pct:.2f}%"),
        ("Top Selling Item", top_item),
    ])

    if selected_channel != "All":
        st.caption(
            "Item sales are recorded by branch and month, not by order channel, "
            "so the Order Channel filter does not change these menu figures."
        )

    left, right = st.columns(2)

    if category_column:
        category_summary = items_filtered.groupby(category_column, as_index=False).agg(
            gross_sales_aed=("gross_sales_aed", "sum"),
            gross_margin_aed=("gross_margin_aed", "sum"),
        )

        category_long = category_summary.melt(
            id_vars=category_column,
            value_vars=["gross_sales_aed", "gross_margin_aed"],
            var_name="Measure",
            value_name="AED",
        )
        category_long["Measure"] = category_long["Measure"].map({
            "gross_sales_aed": "Gross Sales",
            "gross_margin_aed": "Gross Margin",
        })

        fig = px.bar(
            category_long,
            x="AED",
            y=category_column,
            color="Measure",
            orientation="h",
            barmode="group",
            text_auto=".2s",
            title="Gross Sales and Gross Margin by Category",
            labels={category_column: "Menu Category", "AED": "Amount (AED)"},
        )
        left.plotly_chart(fig, use_container_width=True)

        category_summary["margin_pct"] = (
            category_summary["gross_margin_aed"]
            / category_summary["gross_sales_aed"].replace(0, pd.NA)
            * 100
        )
        category_summary["margin_pct"] = category_summary["margin_pct"].fillna(0)

        fig = px.bar(
            category_summary.sort_values("margin_pct"),
            x="margin_pct",
            y=category_column,
            orientation="h",
            text_auto=".2f",
            title="Gross Margin % by Menu Category",
            labels={
                category_column: "Menu Category",
                "margin_pct": "Gross Margin (%)",
            },
        )
        fig.update_traces(
            texttemplate="%{x:.2f}%",
            textposition="outside",
            cliponaxis=False,
        )
        right.plotly_chart(fig, use_container_width=True)

    if item_name_column and "quantity_sold" in items_filtered.columns:
        top_items = (
            items_filtered.groupby(item_name_column, as_index=False)["quantity_sold"]
            .sum()
            .nlargest(10, "quantity_sold")
            .sort_values("quantity_sold")
        )
        fig = px.bar(
            top_items,
            x="quantity_sold",
            y=item_name_column,
            orientation="h",
            text_auto=".2s",
            title="Top 10 Most Sold Items",
            labels={
                item_name_column: "Menu Item",
                "quantity_sold": "Units Sold",
            },
        )
        st.plotly_chart(label_bars(fig), use_container_width=True)

        if "gross_margin_aed" in items_filtered.columns:
            top_margin_items = (
                items_filtered.groupby(item_name_column, as_index=False)["gross_margin_aed"]
                .sum()
                .nlargest(10, "gross_margin_aed")
                .sort_values("gross_margin_aed")
            )
            fig = px.bar(
                top_margin_items,
                x="gross_margin_aed",
                y=item_name_column,
                orientation="h",
                text_auto=".2s",
                title="Top 10 Items by Gross Margin",
                labels={
                    item_name_column: "Menu Item",
                    "gross_margin_aed": "Gross Margin (AED)",
                },
            )
            st.plotly_chart(label_bars(fig), use_container_width=True)

    if (
        category_column
        and "branch_id" in items_filtered.columns
        and "quantity_sold" in items_filtered.columns
        and "business_month" in items_filtered.columns
    ):
        monthly_units = items_filtered.groupby(
            ["branch_id", "business_month"], as_index=False
        )["quantity_sold"].sum()

        branch_average = monthly_units.groupby(
            "branch_id", as_index=False
        )["quantity_sold"].mean().rename(
            columns={"quantity_sold": "Average Monthly Units"}
        )

        branch_concepts = (
            items_filtered[["branch_id", "concept"]]
            .drop_duplicates("branch_id")
            if "concept" in items_filtered.columns
            else pd.DataFrame(columns=["branch_id", "concept"])
        )
        branch_average = branch_average.merge(
            branch_concepts, on="branch_id", how="left"
        )

        if "concept" in branch_average.columns and branch_average["concept"].notna().any():
            concept_average = branch_average.groupby("concept")[
                "Average Monthly Units"
            ].mean()
            branch_average["Concept Average"] = branch_average["concept"].map(concept_average)

            comparison = branch_average.melt(
                id_vars=["branch_id"],
                value_vars=["Average Monthly Units", "Concept Average"],
                var_name="Measure",
                value_name="Units",
            )
            fig = px.bar(
                comparison.sort_values("Units"),
                x="Units",
                y="branch_id",
                color="Measure",
                orientation="h",
                barmode="group",
                text_auto=".2s",
                title="Branch vs. Concept Average Monthly Units",
                labels={"branch_id": "Branch", "Units": "Average Units per Month"},
            )
            st.plotly_chart(fig, use_container_width=True)


# ---------- Sales Forecast page ----------

else:
    st.title("Branch Monthly Sales Forecast")

    try:
        bundle = load_forecast_bundle()
        model = bundle["model"]
        history = bundle["history"].copy()
        history["business_month"] = pd.to_datetime(history["business_month"])

        feature_columns = bundle["feature_columns"]
        categorical_cols = bundle["categorical_cols"]
        numeric_cols = bundle["numeric_cols"]

        forecast_branches = sorted(history["branch_id"].unique())
        forecast_branch = st.selectbox("Select a branch", forecast_branches)

        branch_history = (
            history[history["branch_id"] == forecast_branch]
            .sort_values("business_month")
            .copy()
        )

        last_row = branch_history.iloc[-1]
        previous_sales = last_row["net_sales_aed"]
        sales_lookup = branch_history.set_index("business_month")["net_sales_aed"]

        future_months = pd.date_range(
            start=history["business_month"].max() + pd.offsets.MonthBegin(1),
            periods=6,
            freq="MS",
        )

        forecast_rows = []

        for future_month in future_months:
            last_year_month = future_month - pd.DateOffset(months=12)

            if last_year_month not in sales_lookup.index:
                raise ValueError(
                    f"Missing historical sales for the lag-12 month "
                    f"{last_year_month:%Y-%m} for {forecast_branch}."
                )

            row = pd.DataFrame([{
                col: last_row[col]
                for col in categorical_cols + numeric_cols
            }])
            row["month_number"] = future_month.month
            row["sales_lag_1"] = previous_sales
            row["sales_lag_12"] = sales_lookup.loc[last_year_month]

            X_future = pd.get_dummies(
                row,
                columns=categorical_cols,
                dtype=int,
            ).reindex(columns=feature_columns, fill_value=0)

            prediction = float(model.predict(X_future)[0])
            forecast_rows.append({
                "Month": future_month,
                "Predicted Net Sales (AED)": prediction,
            })
            previous_sales = prediction

        forecast = pd.DataFrame(forecast_rows)

        show_kpis([
            ("Next Month Forecast", compact_money(forecast.iloc[0, 1])),
            ("Six-Month Total Forecast", compact_money(forecast.iloc[:, 1].sum())),
            ("Selected Branch", forecast_branch),
        ])

        display_forecast = forecast.copy()
        display_forecast["Month"] = display_forecast["Month"].dt.strftime("%b %Y")
        display_forecast["Predicted Net Sales (AED)"] = display_forecast[
            "Predicted Net Sales (AED)"
        ].map(compact_money)

        st.subheader(f"Next 6 Months — {forecast_branch}")
        st.dataframe(
            display_forecast,
            use_container_width=True,
            hide_index=True,
        )

        fig = px.line(
            forecast,
            x="Month",
            y="Predicted Net Sales (AED)",
            markers=True,
            title="Six-Month Net Sales Forecast",
            labels={
                "Month": "Month",
                "Predicted Net Sales (AED)": "Predicted Net Sales (AED)",
            },
        )
        fig.update_traces(
            mode="lines+markers+text",
            text=forecast["Predicted Net Sales (AED)"].map(compact_money),
            textposition="top center",
        )
        st.plotly_chart(fig, use_container_width=True)

    except Exception as error:
        st.error("The forecast could not be loaded.")
        st.code(str(error))
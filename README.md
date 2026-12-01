
# UAE Restaurant Chain Analytics and Sales Forecasting

An analytics and forecasting project for a synthetic UAE restaurant chain. It explores branch operations, sales channels, menu performance, and monthly net sales forecasts for individual branches.

## Project features

The Databricks Streamlit app is organized into four pages:

1. **Executive** — overall sales, orders, average order value, reviews, prime cost, and sales trends.
2. **Branch & Channel** — branch sales and channel performance, including aggregator sales and commissions.
3. **Menu Performance** — item sales, menu-category performance, and branch comparisons against concept averages.
4. **Sales Forecast** — six-month monthly net-sales forecast for a selected branch.

## Dataset

- **Name:** UAE Restaurant Chain Operations Dataset — 5 Related Tables, 2024–2026
- **Source:** Synthetic data generated for analytics practice
- **Region:** United Arab Emirates
- **Currency:** AED
- **Dataset page:** [prime-levels.com/data-hub/uae-restaurant-chain-operations-2024-2026](https://prime-levels.com/data-hub/uae-restaurant-chain-operations-2024-2026)

| Table | Rows | Grain |
|---|---:|---|
| `branches.csv` | 18 | One row per branch |
| `menu_items.csv` | 98 | One row per menu item |
| `daily_operations.csv` | 16,416 | Branch × day |
| `channel_daily.csv` | 67,488 | Branch × day × order channel |
| `item_monthly_sales.csv` | 46,980 | Branch × month × item |

### Table relationships

The dataset uses two dimensions and three fact tables:

```text
branches   (1) ──< daily_operations   (many)  via branch_id
branches   (1) ──< channel_daily      (many)  via branch_id
branches   (1) ──< item_monthly_sales (many)  via branch_id
menu_items (1) ──< item_monthly_sales (many)  via item_id
```

**Important:** Do not add sales from `daily_operations` and `channel_daily` together. `daily_operations` already summarizes the channel rows. `item_monthly_sales` presents sales by item and month, so it is another view of the sales—not additional sales to add.

## Forecasting approach

The target is **monthly net sales per branch**. The selected model is a **Random Forest Regressor** using prior sales (one-month and same-month-last-year lags), month, and branch/context features. Forecasts for future months are generated recursively.

The data was split chronologically:

- **Training period:** January–December 2025
- **Testing period:** January–June 2026
- **Test set:** 108 branch-month observations across 18 branches

### Test results

| Method | Six-month MAE | Six-month WAPE |
|---|---:|---:|
| Random Forest | AED 39,075 | 4.16% |
| Same-month-last-year baseline | AED 49,383 | 5.26% |

On this test period, the Random Forest MAE was about **21% lower** than the baseline.

One SARIMA configuration was also explored. It reported MAE of AED 58,129 and WAPE of 6.19%, with convergence warnings. It was not selected. This was an exploratory comparison, not a fully tuned SARIMA evaluation.

## Data checks and business rules

The source dataset specifies these consistency rules:

- Branch-day totals for orders, covers, net sales, discounts, aggregator commission, and food cost match the sums of their channel rows.
- Item-month sales and food cost reconcile to the corresponding branch-month totals.
- `net_sales_aed = gross_sales_aed - discounts_aed`.
- Aggregator commission is 25% of net sales on Aggregator Delivery; it is zero on other channels.
- Net revenue equals net sales minus aggregator commission.
- Dine-in service charge is 10% of net sales; VAT is 5% of net sales plus service charge.
- Prime cost percentage is `(food_cost_aed + labour_cost_aed) / net_sales_aed × 100`.
- Item gross margin is `gross_sales_aed - food_cost_aed`.

## Repository structure

```text
restaurant-sales-project/
├── README.md
├── branch_sales_app/
│   ├── app.py
│   ├── app.yaml
│   ├── requirements.txt
│   └── branch_sales_forecast.joblib
└── notebooks/
    └── Restaurant EDA and Modelling.ipynb
```

## Running the app

The app was built for **Databricks Apps**. Its `app.yaml` references the SQL warehouse and Unity Catalog table resources configured in the Databricks workspace. To run it in another workspace, configure those resources and table permissions there before deploying.

The app uses Databricks access controls. **Do not commit passwords, secret values, access tokens, or private credentials** to this repository.

## Limitations

- The dataset contains 30 monthly observations per branch, which is a short history for learning long-term seasonality.
- Final forecast evaluation covers six test months, January–June 2026.
- Recursive forecasts can accumulate error as predictions feed into later months.
- SARIMA was only explored with one configuration and produced convergence warnings; it was not comprehensively tuned.

The dataset is synthetic and represents no real people or organizations.


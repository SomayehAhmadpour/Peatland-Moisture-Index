"""Train the monthly NDWI forecast model (Linear Model 6) and save it as JSON.

Model 6 predicts next month's NDWI of a point from:
this month's NDWI, the month, this month's weather, the same month last year,
the weather of the last 3 months, and the point's average NDWI.
It has no site columns (unlike Model 4), so it also works for points it was not trained on.

Run from the repository root:
    uv run --group ui --with scikit-learn python scripts/train_forecast.py
"""

import json
from pathlib import Path

import pandas as pd
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_absolute_error, r2_score

DATA_DIR = Path("data/forecast")
MODEL_FILE = Path("models/ndwi_forecast_any_point.json")

BASE_FEATURES = ["ndwi_this_month", "month_of_year", "rain_mm", "et0_mm", "temp_mean_c",
                 "ndwi_next_month_last_year", "rain_3m", "et0_3m"]
TARGET = "ndwi_next_month"
SITE_MEAN = "site_mean_ndwi"  # replaces the site one-hot columns of Model 4


def which_split(year):
    if year <= 2022:
        return "train"
    if year <= 2024:
        return "validation"
    return "test"


def build_monthly_table():
    # 1. real NDWI: accepted images only, one value per site and day, April-October
    ndwi = pd.read_csv(DATA_DIR / "ndwi_all_sites.csv")
    ndwi = ndwi[ndwi["status"] == "accepted"]
    ndwi["date"] = pd.to_datetime(ndwi["date"])
    ndwi = ndwi.groupby(["site_id", "date"], as_index=False)["ndwi_median"].mean()
    ndwi = ndwi[ndwi["date"].dt.month.between(4, 10)]
    ndwi["month"] = ndwi["date"].dt.to_period("M")
    ndwi_m = (ndwi.groupby(["site_id", "month"], as_index=False)["ndwi_median"].median()
                  .rename(columns={"ndwi_median": "ndwi_this_month"}))

    # 2. monthly weather (all months, so April can look back to February and March)
    w = pd.read_csv(DATA_DIR / "weather_monthly_all_sites.csv")
    w["month"] = pd.to_datetime(w["month"]).dt.to_period("M")
    w = w.sort_values(["site_id", "month"])
    w["rain_3m"] = w.groupby("site_id")["rain_mm"].transform(lambda s: s.rolling(3).sum())
    w["et0_3m"] = w.groupby("site_id")["et0_mm"].transform(lambda s: s.rolling(3).sum())
    w = w[["site_id", "month", "rain_mm", "et0_mm", "temp_mean_c", "rain_3m", "et0_3m"]]

    m = ndwi_m.merge(w, on=["site_id", "month"], how="left")
    m["month_of_year"] = m["month"].dt.month
    m["year"] = m["month"].dt.year

    # 3. target: next month's NDWI; history: NDWI of the target month one year earlier
    nxt = ndwi_m.assign(month=ndwi_m["month"] - 1).rename(columns={"ndwi_this_month": TARGET})
    ly = ndwi_m.assign(month=ndwi_m["month"] + 11).rename(columns={"ndwi_this_month": "ndwi_next_month_last_year"})
    m = m.merge(nxt, on=["site_id", "month"], how="left").merge(ly, on=["site_id", "month"], how="left")

    m = m.dropna(subset=BASE_FEATURES + [TARGET]).reset_index(drop=True)
    m["split"] = m["year"].apply(which_split)
    return m


def add_site_mean(m, years):
    """site_mean_ndwi: each site's average monthly NDWI in the given splits (no later data)."""
    mean = m[m["split"].isin(years)].groupby("site_id")["ndwi_this_month"].mean().rename(SITE_MEAN)
    return m.drop(columns=SITE_MEAN, errors="ignore").merge(mean, on="site_id", how="left"), mean


def main():
    m = build_monthly_table()
    features = BASE_FEATURES + [SITE_MEAN]
    print("rows:", m["split"].value_counts().to_dict())

    # validation: train only on the training years; the site average also from the training years
    m, _ = add_site_mean(m, ["train"])
    train, val = m[m["split"] == "train"], m[m["split"] == "validation"]
    model = LinearRegression().fit(train[features], train[TARGET])
    val_pred = model.predict(val[features])
    val_mae = mean_absolute_error(val[TARGET], val_pred)
    print(f"validation MAE {val_mae:.4f} | R² {r2_score(val[TARGET], val_pred):.3f}")

    # final model: train + validation years (and their site averages), checked once on the test years
    m, site_means = add_site_mean(m, ["train", "validation"])
    trval, test = m[m["split"] != "test"], m[m["split"] == "test"]
    final = LinearRegression().fit(trval[features], trval[TARGET])
    test_pred = final.predict(test[features])
    test_mae = mean_absolute_error(test[TARGET], test_pred)
    test_r2 = r2_score(test[TARGET], test_pred)
    print(f"test MAE       {test_mae:.4f} | R² {test_r2:.3f}")

    # a site the model has never seen: train on 12 sites, test on the 13th
    unseen = []
    for s in sorted(m["site_id"].unique()):
        tr, te = trval[trval["site_id"] != s], test[test["site_id"] == s]
        fit = LinearRegression().fit(tr[features], tr[TARGET])
        unseen.append(mean_absolute_error(te[TARGET], fit.predict(te[features])))
    unseen_mae = sum(unseen) / len(unseen)
    print(f"test MAE, site never seen (mean of {len(unseen)} sites) {unseen_mae:.4f}")

    out = {
        "model": "Linear regression, Model 6 (monthly, any point)",
        "target": "median NDWI of the next month",
        "trained_on_years": "2018-2024",
        "features": features,
        "coefficients": dict(zip(features, final.coef_.round(8).tolist())),
        "intercept": round(float(final.intercept_), 8),
        "site_mean_ndwi": "average monthly NDWI (April-September) of the point, from the months before",
        "trained_sites": {s: round(v, 6) for s, v in site_means.items()},
        "metrics": {"validation_MAE": round(val_mae, 4), "test_MAE": round(test_mae, 4),
                    "test_R2": round(test_r2, 3), "test_MAE_unseen_site": round(unseen_mae, 4)},
    }
    MODEL_FILE.parent.mkdir(parents=True, exist_ok=True)
    MODEL_FILE.write_text(json.dumps(out, indent=2))
    print("saved", MODEL_FILE)


if __name__ == "__main__":
    main()
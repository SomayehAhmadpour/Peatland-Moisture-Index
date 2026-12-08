"""Next-month NDWI forecast for any point (Linear Model 6).

The model is trained by scripts/train_forecast.py and stored as JSON
(coefficients + intercept), so a prediction is a plain weighted sum and
needs no scikit-learn:

    prediction = intercept + sum(coefficient * input)

Model 6 has no site columns. Instead it uses the point's average NDWI, so it
also works for points it was not trained on. For the 13 trained sites the
average of the training years is stored in the model file; any other point
uses the average of its own months up to the forecast month.

Only real, accepted NDWI values are used (no interpolated values), and every
input comes from the month of the forecast or earlier (no look-ahead).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import mean, median

DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "ndwi_forecast_any_point.json"
SEASON_MONTHS = range(4, 11)  # April to October, as in training
FROM_MONTHS = range(4, 10)  # a forecast starts from April to September (target May to October)
MIN_MONTHS_FOR_AVERAGE = 3  # months with a clear image needed for a point's average NDWI


class ForecastError(ValueError):
    """An input needed for the forecast is missing."""


@dataclass(frozen=True)
class Forecast:
    from_month: str  # the last month with data, e.g. "2024-06"
    target_month: str  # the predicted month, e.g. "2024-07"
    ndwi: float  # predicted median NDWI of the target month
    typical_error: float  # the model's test MAE (larger for a point the model has not seen)
    trained_site: bool  # True when the site average came from the training data
    inputs: dict[str, float]


def load_model(path: Path | str = DEFAULT_MODEL_PATH) -> dict:
    return json.loads(Path(path).read_text())


def shift_month(month: str, n: int) -> str:
    """shift_month("2024-01", -1) -> "2023-12"."""
    year, mon = int(month[:4]), int(month[5:7])
    index = year * 12 + (mon - 1) + n
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def monthly_ndwi(observations: Iterable[tuple[date, float]]) -> dict[str, float]:
    """Monthly NDWI from real observations, the same way as in training.

    observations: (date, ndwi) pairs of accepted images only.
    Several images on one day are averaged first; the month value is the median
    of the days. Months outside April-October are ignored.
    """
    per_day: dict[date, list[float]] = defaultdict(list)
    for day, value in observations:
        if value is not None and day.month in SEASON_MONTHS:
            per_day[day].append(value)

    per_month: dict[str, list[float]] = defaultdict(list)
    for day, values in per_day.items():
        per_month[f"{day.year:04d}-{day.month:02d}"].append(mean(values))

    return {month: median(values) for month, values in per_month.items()}


def site_average(ndwi_by_month: dict[str, float], up_to: str) -> float:
    """A point's average NDWI: the mean of its April-September months up to `up_to`.

    In training this was the site's average over the training years; for a new
    point only the months up to the forecast month are known.
    """
    months = [m for m in ndwi_by_month if m <= up_to and int(m[5:7]) in FROM_MONTHS]
    if len(months) < MIN_MONTHS_FOR_AVERAGE:
        raise ForecastError(
            f"only {len(months)} month(s) with a clear image up to {up_to}; "
            f"the point's average NDWI needs at least {MIN_MONTHS_FOR_AVERAGE}"
        )
    return mean(ndwi_by_month[m] for m in months)


def build_inputs(
    month: str,
    ndwi_by_month: dict[str, float],
    weather_by_month: dict[str, dict[str, float]],
    site_mean: float | None = None,
) -> dict[str, float]:
    """The model inputs for predicting the month after `month`.

    weather_by_month: {"YYYY-MM": {"rain_mm": .., "et0_mm": .., "temp_mean_c": ..}},
    including the two months before `month` (for the 3-month sums).
    site_mean: the stored average of a trained site; None computes it from ndwi_by_month.
    """
    month_of_year = int(month[5:7])
    if month_of_year not in FROM_MONTHS:
        raise ForecastError("the model forecasts May to October, so the last month must be April to September")

    if month not in ndwi_by_month:
        raise ForecastError(f"no clear satellite image in {month}")
    last_year = shift_month(month, -11)  # the target month, one year earlier
    if last_year not in ndwi_by_month:
        raise ForecastError(f"no clear satellite image in {last_year} (same month last year)")

    months_3 = [shift_month(month, -k) for k in range(3)]
    missing = [m for m in months_3 if m not in weather_by_month]
    if missing:
        raise ForecastError(f"weather missing for {', '.join(missing)}")
    this_weather = weather_by_month[month]

    return {
        "ndwi_this_month": ndwi_by_month[month],
        "month_of_year": month_of_year,
        "rain_mm": this_weather["rain_mm"],
        "et0_mm": this_weather["et0_mm"],
        "temp_mean_c": this_weather["temp_mean_c"],
        "ndwi_next_month_last_year": ndwi_by_month[last_year],
        "rain_3m": sum(weather_by_month[m]["rain_mm"] for m in months_3),
        "et0_3m": sum(weather_by_month[m]["et0_mm"] for m in months_3),
        "site_mean_ndwi": site_mean if site_mean is not None else site_average(ndwi_by_month, month),
    }


def predict(model: dict, inputs: dict[str, float]) -> float:
    return model["intercept"] + sum(model["coefficients"][f] * inputs[f] for f in model["features"])


def possible_months(
    ndwi_by_month: dict[str, float],
    weather_by_month: dict[str, dict[str, float]],
    site_mean: float | None = None,
) -> list[str]:
    """Months (April-September) for which all inputs exist, newest first."""
    months = []
    for month in sorted(ndwi_by_month, reverse=True):
        try:
            build_inputs(month, ndwi_by_month, weather_by_month, site_mean)
            months.append(month)
        except ForecastError:
            pass
    return months


def forecast_next_month(
    model: dict,
    month: str,
    observations: Iterable[tuple[date, float]],
    weather_by_month: dict[str, dict[str, float]],
    site_mean: float | None = None,
) -> Forecast:
    """Predict the median NDWI of the month after `month`.

    site_mean: the stored average of a trained site (model["trained_sites"]);
    leave it out for any other point.
    """
    inputs = build_inputs(month, monthly_ndwi(observations), weather_by_month, site_mean)
    metrics = model["metrics"]
    trained = site_mean is not None
    return Forecast(
        from_month=month,
        target_month=shift_month(month, 1),
        ndwi=predict(model, inputs),
        typical_error=metrics["test_MAE"] if trained else metrics["test_MAE_unseen_site"],
        trained_site=trained,
        inputs=inputs,
    )

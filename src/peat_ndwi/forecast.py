"""Next-month NDWI forecast for the trained peatland sites (Linear Model 4).

The model is trained by scripts/train_forecast.py and stored as JSON
(coefficients + intercept), so a prediction is a plain weighted sum and
needs no scikit-learn:

    prediction = intercept + sum(coefficient * input)

Only real, accepted NDWI values are used (no interpolated values), and every
input comes from the month of the forecast or earlier (no look-ahead).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import mean, median
from typing import Iterable

DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "ndwi_forecast_monthly.json"
SEASON_MONTHS = range(4, 11)  # April to October, as in training


class ForecastError(ValueError):
    """An input needed for the forecast is missing."""


@dataclass(frozen=True)
class Forecast:
    site_id: str
    from_month: str        # the last month with data, e.g. "2024-06"
    target_month: str      # the predicted month, e.g. "2024-07"
    ndwi: float            # predicted median NDWI of the target month
    typical_error: float   # the model's test MAE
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


def build_inputs(model: dict, site_id: str, month: str,
                 ndwi_by_month: dict[str, float],
                 weather_by_month: dict[str, dict[str, float]]) -> dict[str, float]:
    """The model inputs for predicting the month after `month`.

    weather_by_month: {"YYYY-MM": {"rain_mm": .., "et0_mm": .., "temp_mean_c": ..}},
    including the two months before `month` (for the 3-month sums).
    """
    if site_id not in model["sites"]:
        raise ForecastError(f"{site_id!r} is not one of the trained sites")

    month_of_year = int(month[5:7])
    if month_of_year not in SEASON_MONTHS or month_of_year == 10:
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

    inputs = {
        "ndwi_this_month": ndwi_by_month[month],
        "month_of_year": month_of_year,
        "rain_mm": this_weather["rain_mm"],
        "et0_mm": this_weather["et0_mm"],
        "temp_mean_c": this_weather["temp_mean_c"],
        "ndwi_next_month_last_year": ndwi_by_month[last_year],
        "rain_3m": sum(weather_by_month[m]["rain_mm"] for m in months_3),
        "et0_3m": sum(weather_by_month[m]["et0_mm"] for m in months_3),
    }
    for s in model["sites"]:
        if s != model["reference_site"]:
            inputs[f"site_{s}"] = 1 if s == site_id else 0
    return inputs


def predict(model: dict, inputs: dict[str, float]) -> float:
    return model["intercept"] + sum(model["coefficients"][f] * inputs[f] for f in model["features"])


def forecast_next_month(model: dict, site_id: str, month: str,
                        observations: Iterable[tuple[date, float]],
                        weather_by_month: dict[str, dict[str, float]]) -> Forecast:
    """Predict the median NDWI of the month after `month` for a trained site."""
    inputs = build_inputs(model, site_id, month, monthly_ndwi(observations), weather_by_month)
    return Forecast(site_id=site_id, from_month=month, target_month=shift_month(month, 1),
                    ndwi=predict(model, inputs), typical_error=model["metrics"]["test_MAE"],
                    inputs=inputs)
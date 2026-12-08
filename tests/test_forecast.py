from datetime import date

import pytest

from peat_ndwi.forecast import (
    DEFAULT_MODEL_PATH, ForecastError, build_inputs, forecast_next_month,
    load_model, monthly_ndwi, predict, shift_month,
)

# A tiny hand-made model: two sites, so one site column ("site_bog_b").
MODEL = {
    "features": ["ndwi_this_month", "month_of_year", "rain_mm", "et0_mm", "temp_mean_c",
                 "ndwi_next_month_last_year", "rain_3m", "et0_3m", "site_bog_b"],
    "coefficients": {"ndwi_this_month": 0.5, "month_of_year": 0.0, "rain_mm": 0.001,
                     "et0_mm": -0.001, "temp_mean_c": 0.0, "ndwi_next_month_last_year": 0.3,
                     "rain_3m": 0.0, "et0_3m": 0.0, "site_bog_b": 0.02},
    "intercept": -0.1,
    "sites": ["bog_a", "bog_b"],
    "reference_site": "bog_a",
    "metrics": {"test_MAE": 0.03},
}

WEATHER = {
    "2024-04": {"rain_mm": 50.0, "et0_mm": 40.0, "temp_mean_c": 9.0},
    "2024-05": {"rain_mm": 60.0, "et0_mm": 70.0, "temp_mean_c": 13.0},
    "2024-06": {"rain_mm": 80.0, "et0_mm": 90.0, "temp_mean_c": 17.0},
}

OBS = [
    (date(2023, 7, 10), -0.70),          # July last year = the target month one year earlier
    (date(2024, 6, 3), -0.60),
    (date(2024, 6, 3), -0.62),           # same day, second image -> averaged to -0.61
    (date(2024, 6, 20), -0.65),
    (date(2024, 6, 28), -0.55),
]


def test_shift_month_crosses_years():
    assert shift_month("2024-01", -1) == "2023-12"
    assert shift_month("2023-12", 1) == "2024-01"
    assert shift_month("2024-06", -11) == "2023-07"


def test_monthly_ndwi_averages_days_then_takes_median():
    months = monthly_ndwi(OBS)
    # days in June: -0.61 (mean of two images), -0.65, -0.55 -> median -0.61
    assert months["2024-06"] == pytest.approx(-0.61)
    assert months["2023-07"] == pytest.approx(-0.70)


def test_monthly_ndwi_ignores_winter_and_missing_values():
    months = monthly_ndwi([(date(2024, 1, 5), -0.5), (date(2024, 11, 2), -0.5), (date(2024, 5, 1), None)])
    assert months == {}


def test_build_inputs_uses_this_month_last_year_and_three_month_weather():
    inputs = build_inputs(MODEL, "bog_b", "2024-06", monthly_ndwi(OBS), WEATHER)
    assert inputs["ndwi_this_month"] == pytest.approx(-0.61)
    assert inputs["ndwi_next_month_last_year"] == pytest.approx(-0.70)
    assert inputs["month_of_year"] == 6
    assert inputs["rain_mm"] == 80.0
    assert inputs["rain_3m"] == pytest.approx(190.0)   # April + May + June
    assert inputs["et0_3m"] == pytest.approx(200.0)
    assert inputs["site_bog_b"] == 1


def test_reference_site_has_all_site_columns_zero():
    inputs = build_inputs(MODEL, "bog_a", "2024-06", monthly_ndwi(OBS), WEATHER)
    assert inputs["site_bog_b"] == 0


def test_predict_is_intercept_plus_weighted_sum():
    f = forecast_next_month(MODEL, "bog_b", "2024-06", OBS, WEATHER)
    expected = -0.1 + 0.5 * -0.61 + 0.001 * 80 - 0.001 * 90 + 0.3 * -0.70 + 0.02
    assert f.ndwi == pytest.approx(expected)
    assert f.target_month == "2024-07"
    assert f.typical_error == 0.03


@pytest.mark.parametrize("site, month, obs, weather, message", [
    ("unknown", "2024-06", OBS, WEATHER, "not one of the trained sites"),
    ("bog_a", "2024-10", OBS, WEATHER, "April to September"),
    ("bog_a", "2024-05", OBS, WEATHER, "no clear satellite image in 2024-05"),
    ("bog_a", "2024-06", OBS[1:], WEATHER, "same month last year"),
    ("bog_a", "2024-06", OBS, {"2024-06": WEATHER["2024-06"]}, "weather missing for 2024-05, 2024-04"),
])
def test_missing_inputs_give_a_clear_error(site, month, obs, weather, message):
    with pytest.raises(ForecastError, match=message):
        forecast_next_month(MODEL, site, month, obs, weather)


def test_trained_model_file_is_complete():
    model = load_model(DEFAULT_MODEL_PATH)
    assert len(model["sites"]) == 13
    assert set(model["coefficients"]) == set(model["features"])
    site_columns = [f for f in model["features"] if f.startswith("site_")]
    assert len(site_columns) == 12          # one site is the reference
    inputs = {f: 0.0 for f in model["features"]}
    assert predict(model, inputs) == pytest.approx(model["intercept"])

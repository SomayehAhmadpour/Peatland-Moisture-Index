from datetime import date

import pytest

from peat_ndwi.forecast import (
    DEFAULT_MODEL_PATH,
    ForecastError,
    build_inputs,
    forecast_next_month,
    load_model,
    monthly_ndwi,
    possible_months,
    predict,
    shift_month,
    site_average,
)

# A tiny hand-made Model 6: no site columns, the point's average NDWI instead.
MODEL = {
    "features": ["ndwi_this_month", "month_of_year", "rain_mm", "et0_mm", "temp_mean_c",
                 "ndwi_next_month_last_year", "rain_3m", "et0_3m", "site_mean_ndwi"],
    "coefficients": {"ndwi_this_month": 0.5, "month_of_year": 0.0, "rain_mm": 0.001,
                     "et0_mm": -0.001, "temp_mean_c": 0.0, "ndwi_next_month_last_year": 0.3,
                     "rain_3m": 0.0, "et0_3m": 0.0, "site_mean_ndwi": 0.2},
    "intercept": -0.1,
    "metrics": {"test_MAE": 0.03, "test_MAE_unseen_site": 0.033},
}  # fmt: skip

WEATHER = {
    "2024-04": {"rain_mm": 50.0, "et0_mm": 40.0, "temp_mean_c": 9.0},
    "2024-05": {"rain_mm": 60.0, "et0_mm": 70.0, "temp_mean_c": 13.0},
    "2024-06": {"rain_mm": 80.0, "et0_mm": 90.0, "temp_mean_c": 17.0},
}

OBS = [
    (date(2023, 7, 10), -0.70),  # July last year = the target month one year earlier
    (date(2023, 8, 15), -0.72),
    (date(2024, 6, 3), -0.60),
    (date(2024, 6, 3), -0.62),  # same day, second image -> averaged to -0.61
    (date(2024, 6, 20), -0.65),
    (date(2024, 6, 28), -0.55),
]
# months: 2023-07 -0.70, 2023-08 -0.72, 2024-06 -0.61 -> average (-0.70 - 0.72 - 0.61) / 3
POINT_MEAN = (-0.70 - 0.72 - 0.61) / 3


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


def test_site_average_uses_april_to_september_up_to_the_month():
    months = {"2023-07": -0.70, "2023-08": -0.72, "2023-10": -0.40, "2024-06": -0.61, "2024-07": -0.30}
    # October (not a forecast month) and July 2024 (after the forecast month) are left out
    assert site_average(months, "2024-06") == pytest.approx(POINT_MEAN)
    with pytest.raises(ForecastError, match="needs at least 3"):
        site_average(months, "2023-08")


def test_build_inputs_uses_this_month_last_year_and_three_month_weather():
    inputs = build_inputs("2024-06", monthly_ndwi(OBS), WEATHER)
    assert inputs["ndwi_this_month"] == pytest.approx(-0.61)
    assert inputs["ndwi_next_month_last_year"] == pytest.approx(-0.70)
    assert inputs["month_of_year"] == 6
    assert inputs["rain_mm"] == 80.0
    assert inputs["rain_3m"] == pytest.approx(190.0)  # April + May + June
    assert inputs["et0_3m"] == pytest.approx(200.0)
    assert inputs["site_mean_ndwi"] == pytest.approx(POINT_MEAN)


def test_a_trained_site_uses_its_stored_average():
    inputs = build_inputs("2024-06", monthly_ndwi(OBS), WEATHER, site_mean=-0.66)
    assert inputs["site_mean_ndwi"] == -0.66


def test_predict_is_intercept_plus_weighted_sum():
    f = forecast_next_month(MODEL, "2024-06", OBS, WEATHER)
    expected = -0.1 + 0.5 * -0.61 + 0.001 * 80 - 0.001 * 90 + 0.3 * -0.70 + 0.2 * POINT_MEAN
    assert f.ndwi == pytest.approx(expected)
    assert f.target_month == "2024-07"


def test_typical_error_is_larger_for_a_point_the_model_has_not_seen():
    new_point = forecast_next_month(MODEL, "2024-06", OBS, WEATHER)
    trained = forecast_next_month(MODEL, "2024-06", OBS, WEATHER, site_mean=-0.66)
    assert (new_point.typical_error, new_point.trained_site) == (0.033, False)
    assert (trained.typical_error, trained.trained_site) == (0.03, True)


@pytest.mark.parametrize("month, obs, weather, message", [
    ("2024-10", OBS, WEATHER, "April to September"),
    ("2024-05", OBS, WEATHER, "no clear satellite image in 2024-05"),
    ("2024-06", OBS[1:], WEATHER, "same month last year"),
    ("2024-06", OBS, {"2024-06": WEATHER["2024-06"]}, "weather missing for 2024-05, 2024-04"),
    ("2024-06", [OBS[0]] + OBS[2:], WEATHER, "needs at least 3"),
])  # fmt: skip
def test_missing_inputs_give_a_clear_error(month, obs, weather, message):
    with pytest.raises(ForecastError, match=message):
        forecast_next_month(MODEL, month, obs, weather)


def test_possible_months_lists_only_complete_months_newest_first():
    months = monthly_ndwi(OBS)
    assert possible_months(months, WEATHER) == ["2024-06"]
    assert possible_months(months, {}) == []


def test_trained_model_file_is_complete():
    model = load_model(DEFAULT_MODEL_PATH)
    assert set(model["coefficients"]) == set(model["features"])
    assert "site_mean_ndwi" in model["features"]
    assert not any(f.startswith("site_") and f != "site_mean_ndwi" for f in model["features"])
    assert len(model["trained_sites"]) == 13
    assert model["metrics"]["test_MAE_unseen_site"] > model["metrics"]["test_MAE"]
    inputs = {f: 0.0 for f in model["features"]}
    assert predict(model, inputs) == pytest.approx(model["intercept"])

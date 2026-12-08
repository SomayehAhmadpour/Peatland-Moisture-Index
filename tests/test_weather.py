import io
import json
from datetime import date, timedelta

import pytest

from peat_ndwi import weather
from peat_ndwi.weather import WeatherError, monthly_from_daily, monthly_weather


def daily_answer(start: date, days: int, rain=2.0, et0=3.0, temp=10.0) -> dict:
    time = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    return {"time": time, "precipitation_sum": [rain] * days,
            "et0_fao_evapotranspiration": [et0] * days, "temperature_2m_mean": [temp] * days}  # fmt: skip


def test_sums_rain_and_et0_and_averages_temperature():
    daily = daily_answer(date(2024, 6, 1), 30)
    daily["temperature_2m_mean"] = [float(i) for i in range(30)]  # 0..29 -> mean 14.5
    assert monthly_from_daily(daily) == {"2024-06": {"rain_mm": 60.0, "et0_mm": 90.0, "temp_mean_c": 14.5}}


def test_incomplete_months_are_left_out():
    daily = daily_answer(date(2024, 5, 20), 30)  # 20-31 May (12 days) and 1-18 June
    assert monthly_from_daily(daily) == {}
    daily = daily_answer(date(2024, 6, 1), 30)
    daily["precipitation_sum"][5] = None  # one missing day
    assert monthly_from_daily(daily) == {}


def test_february_of_a_leap_year_has_29_days():
    assert list(monthly_from_daily(daily_answer(date(2024, 2, 1), 29))) == ["2024-02"]
    assert list(monthly_from_daily(daily_answer(date(2023, 2, 1), 28))) == ["2023-02"]


def test_monthly_weather_asks_open_meteo_for_the_point(monkeypatch):
    asked = []

    def fake_urlopen(url, timeout):
        asked.append(url)
        return io.StringIO(json.dumps({"daily": daily_answer(date(2024, 6, 1), 30)}))

    monkeypatch.setattr(weather.urllib.request, "urlopen", fake_urlopen)
    result = monthly_weather(47.926242, 9.877493, date(2024, 6, 1), date(2024, 6, 30))
    assert list(result) == ["2024-06"]
    assert "latitude=47.92624" in asked[0] and "longitude=9.87749" in asked[0]
    assert "start_date=2024-06-01" in asked[0] and "et0_fao_evapotranspiration" in asked[0]


BUSY = weather.urllib.error.HTTPError("url", 429, "Too Many Requests", {}, None)


@pytest.mark.parametrize("answer", [OSError("no network"), BUSY, {"error": True, "reason": "end_date is out of range"}])
def test_errors_are_reported_clearly(monkeypatch, answer):
    def fake_urlopen(url, timeout):
        if isinstance(answer, Exception):
            raise answer
        return io.StringIO(json.dumps(answer))

    monkeypatch.setattr(weather.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(WeatherError, match="Open-Meteo"):
        monthly_weather(47.9, 9.9, date(2024, 6, 1), date(2024, 6, 30))

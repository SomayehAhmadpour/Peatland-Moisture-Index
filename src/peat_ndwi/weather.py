"""Monthly weather for any point from the Open-Meteo archive (no account or key needed).

The same source and variables as the forecast's training data (data/forecast/):
daily rain, reference evapotranspiration (FAO-56) and mean temperature, summed or
averaged per month. Only complete months are returned: the archive is a few days
behind, so the current month is left out until all of its days are there.
"""

from __future__ import annotations

import calendar
import json
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date

API_URL = "https://archive-api.open-meteo.com/v1/archive"
# name in the API -> name in the forecast model
VARIABLES = {
    "precipitation_sum": "rain_mm",  # rain + snow as water, mm per day
    "et0_fao_evapotranspiration": "et0_mm",  # reference evapotranspiration, mm per day
    "temperature_2m_mean": "temp_mean_c",  # mean air temperature at 2 m, °C
}


class WeatherError(RuntimeError):
    pass


def fetch_daily(lat: float, lon: float, start: date, end: date, timeout: float = 60) -> dict:
    """The raw daily answer of Open-Meteo for one point."""
    params = {
        "latitude": round(lat, 5),
        "longitude": round(lon, 5),
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "daily": ",".join(VARIABLES),
        "timezone": "auto",  # local days, like the training data (Europe/Berlin for Germany)
    }
    url = f"{API_URL}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise WeatherError("Open-Meteo is busy (too many requests); try again in a minute") from exc
        raise WeatherError(f"Open-Meteo did not answer: {exc}") from exc
    except (OSError, ValueError) as exc:
        raise WeatherError(f"Open-Meteo did not answer: {exc}") from exc
    if "daily" not in data:
        raise WeatherError(f"Open-Meteo: {data.get('reason', 'no daily data in the answer')}")
    return data


def monthly_from_daily(daily: dict) -> dict[str, dict[str, float]]:
    """{"2024-06": {"rain_mm": ..., "et0_mm": ..., "temp_mean_c": ...}} for every complete month.

    Sums for rain and evapotranspiration, mean for temperature, rounded like the training data.
    A month counts only when every day has all three values.
    """
    days_by_month: dict[str, list[int]] = defaultdict(list)
    for i, day in enumerate(daily["time"]):
        if all(daily[api][i] is not None for api in VARIABLES):
            days_by_month[day[:7]].append(i)

    months = {}
    for month, idx in sorted(days_by_month.items()):
        year, mon = int(month[:4]), int(month[5:])
        if len(idx) != calendar.monthrange(year, mon)[1]:
            continue  # incomplete month
        rain = sum(daily["precipitation_sum"][i] for i in idx)
        et0 = sum(daily["et0_fao_evapotranspiration"][i] for i in idx)
        temp = sum(daily["temperature_2m_mean"][i] for i in idx) / len(idx)
        months[month] = {"rain_mm": round(rain, 1), "et0_mm": round(et0, 1), "temp_mean_c": round(temp, 2)}
    return months


def monthly_weather(lat: float, lon: float, start: date, end: date) -> dict[str, dict[str, float]]:
    """Monthly weather of a point for the complete months between start and end."""
    return monthly_from_daily(fetch_daily(lat, lon, start, end)["daily"])

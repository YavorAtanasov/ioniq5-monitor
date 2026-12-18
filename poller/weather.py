"""Outside temperature and daily weather from Open-Meteo (free, no API key)."""

from collections.abc import Mapping
from datetime import date, datetime, timedelta

import requests

URL = "https://api.open-meteo.com/v1/forecast"

_DAILY_FIELDS = {
    "temp_min_c": "temperature_2m_min",
    "temp_max_c": "temperature_2m_max",
    "temp_mean_c": "temperature_2m_mean",
    "precip_mm": "precipitation_sum",
    "wind_max_kmh": "wind_speed_10m_max",
}

# hour (naive local time) -> temperature; replaced on every weather poll
_hourly: dict[datetime, float] = {}

# future days (ascending) -> mean temperature; replaced on every weather poll
_forecast: list[tuple[date, float | None]] = []


def resolve_location(vehicle_lat, vehicle_lon, env: Mapping[str, str]):
    """Configured WEATHER_LATITUDE/LONGITUDE win, else the car's position.

    Rounded to 2 decimals (~1 km), which is all that leaves this machine.
    """
    lat, lon = env.get("WEATHER_LATITUDE"), env.get("WEATHER_LONGITUDE")
    if lat and lon:
        return round(float(lat), 2), round(float(lon), 2)
    if lat or lon:
        print(
            "[weather] both WEATHER_LATITUDE and WEATHER_LONGITUDE are needed; "
            "using the car's position instead"
        )
    if vehicle_lat is None or vehicle_lon is None:
        return None
    if not vehicle_lat and not vehicle_lon:
        return None
    return round(float(vehicle_lat), 2), round(float(vehicle_lon), 2)


def weather_timezone(env: Mapping[str, str]) -> str:
    """Time zone for Open-Meteo's hourly keys: the same one temp_at converts to.

    With TZ unset the process runs in UTC, so GMT matches (not "auto", which
    would use the location's zone).
    """
    return env.get("TZ") or "GMT"


def fetch(lat: float, lon: float, tz: str, forecast_days: int = 8) -> dict:
    response = requests.get(
        URL,
        params={
            "latitude": lat,
            "longitude": lon,
            "daily": ",".join(_DAILY_FIELDS.values()),
            "hourly": "temperature_2m",
            "past_days": 31,
            "forecast_days": forecast_days,
            "timezone": tz,
        },
        timeout=20,
    )
    response.raise_for_status()
    return response.json()


def parse_daily(resp: dict) -> list[tuple[str, dict]]:
    daily = resp.get("daily") or {}
    days = []
    for i, day in enumerate(daily.get("time") or []):
        fields = {}
        for name, key in _DAILY_FIELDS.items():
            values = daily.get(key) or []
            fields[name] = values[i] if i < len(values) else None
        days.append((day.replace("-", ""), fields))
    return days


def split_days(
    days: list[tuple[str, dict]], today: date
) -> tuple[list[tuple[str, dict]], list[tuple[date, float | None]]]:
    """Days up to today (history, unchanged) and later days as (date, mean temp)."""
    past = []
    future = []
    for yyyymmdd, fields in days:
        day = datetime.strptime(yyyymmdd, "%Y%m%d").date()
        if day <= today:
            past.append((yyyymmdd, fields))
        else:
            future.append((day, fields.get("temp_mean_c")))
    return past, future


def parse_hourly(resp: dict) -> dict[datetime, float]:
    hourly = resp.get("hourly") or {}
    temps = hourly.get("temperature_2m") or []
    result = {}
    for when, temp in zip(hourly.get("time") or [], temps):
        if temp is not None:
            result[datetime.fromisoformat(when)] = temp
    return result


def set_hourly(hourly: dict[datetime, float]) -> None:
    global _hourly
    _hourly = hourly


def temp_at(dt: datetime | None) -> float | None:
    """Outside temperature at the nearest hour to an aware datetime."""
    if dt is None:
        return None
    local = dt.astimezone().replace(tzinfo=None)
    hour = local.replace(minute=0, second=0, microsecond=0)
    if local.minute >= 30:
        hour += timedelta(hours=1)
    return _hourly.get(hour)


def set_forecast(days: list[tuple[date, float | None]]) -> None:
    global _forecast
    _forecast = days


def get_forecast() -> list[tuple[date, float | None]]:
    return _forecast

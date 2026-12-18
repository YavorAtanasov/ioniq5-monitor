from datetime import date, datetime

import pytest
import weather

RESP = {
    "daily": {
        "time": ["2026-12-14", "2026-12-15"],
        "temperature_2m_max": [3.0, 4.5],
        "temperature_2m_min": [-2.1, -1.0],
        "temperature_2m_mean": [0.5, None],
        "precipitation_sum": [0.0, 1.2],
        "wind_speed_10m_max": [12.3, 20.0],
    },
    "hourly": {
        "time": ["2026-12-14T15:00", "2026-12-14T16:00", "2026-12-14T17:00"],
        "temperature_2m": [3.0, 4.0, None],
    },
}


@pytest.fixture(autouse=True)
def reset_hourly():
    yield
    weather.set_hourly({})
    weather.set_forecast([])


def test_resolve_location_env_wins():
    env = {"WEATHER_LATITUDE": "42.6977", "WEATHER_LONGITUDE": "23.3219"}
    assert weather.resolve_location(1.0, 2.0, env) == (42.7, 23.32)


def test_resolve_location_vehicle_rounded():
    assert weather.resolve_location(42.69771, 23.32189, {}) == (42.7, 23.32)


def test_resolve_location_none():
    assert weather.resolve_location(None, 23.3, {}) is None
    assert weather.resolve_location(0, 0, {}) is None
    env = {"WEATHER_LATITUDE": "", "WEATHER_LONGITUDE": ""}
    assert weather.resolve_location(42.69771, 23.32189, env) == (42.7, 23.32)


def test_parse_daily():
    days = weather.parse_daily(RESP)
    assert days[0] == (
        "20261214",
        {
            "temp_min_c": -2.1,
            "temp_max_c": 3.0,
            "temp_mean_c": 0.5,
            "precip_mm": 0.0,
            "wind_max_kmh": 12.3,
        },
    )
    assert days[1][1]["temp_mean_c"] is None
    assert days[1][1]["temp_max_c"] == 4.5


def test_parse_hourly_drops_null():
    assert weather.parse_hourly(RESP) == {
        datetime(2026, 12, 14, 15): 3.0,
        datetime(2026, 12, 14, 16): 4.0,
    }


def test_temp_at_rounds_to_nearest_hour():
    weather.set_hourly(
        {datetime(2026, 12, 14, 15): 3.0, datetime(2026, 12, 14, 16): 4.0}
    )

    def at(h, m):
        return weather.temp_at(datetime(2026, 12, 14, h, m).astimezone())

    assert at(16, 4) == 4.0
    assert at(15, 31) == 4.0
    assert at(15, 29) == 3.0
    assert weather.temp_at(None) is None
    assert at(9, 0) is None


def test_fetch_params(monkeypatch):
    seen = {}

    class Resp:
        def raise_for_status(self):
            seen["checked"] = True

        def json(self):
            return RESP

    def fake_get(url, params=None, timeout=None):
        seen.update(url=url, params=params, timeout=timeout)
        return Resp()

    monkeypatch.setattr(weather.requests, "get", fake_get)
    assert weather.fetch(42.7, 23.32, "Europe/Sofia") == RESP
    assert seen["url"] == "https://api.open-meteo.com/v1/forecast"
    assert seen["params"]["past_days"] == 31
    assert seen["params"]["forecast_days"] == 8
    assert seen["params"]["latitude"] == 42.7
    assert seen["params"]["longitude"] == 23.32
    assert seen["params"]["timezone"] == "Europe/Sofia"
    assert seen["timeout"] == 20
    assert seen["checked"]


def test_fetch_forecast_days_passed_through(monkeypatch):
    seen = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return RESP

    def fake_get(url, params=None, timeout=None):
        seen.update(params=params)
        return Resp()

    monkeypatch.setattr(weather.requests, "get", fake_get)
    weather.fetch(42.7, 23.32, "GMT", forecast_days=3)
    assert seen["params"]["forecast_days"] == 3


def _day(ymd, mean):
    return (ymd, {"temp_mean_c": mean, "temp_max_c": 1.0})


def test_split_days():
    days = [_day("20261217", 1.5), _day("20261218", 2.5), _day("20261219", 3.5)]
    past, future = weather.split_days(days, date(2026, 12, 18))
    assert past == days[:2]
    assert future == [(date(2026, 12, 19), 3.5)]


def test_split_days_null_temp():
    _, future = weather.split_days([_day("20261219", None)], date(2026, 12, 18))
    assert future == [(date(2026, 12, 19), None)]


def test_forecast_cache_roundtrip():
    forecast = [(date(2026, 12, 19), 3.5), (date(2026, 12, 20), None)]
    weather.set_forecast(forecast)
    assert weather.get_forecast() == forecast


def test_weather_timezone():
    assert weather.weather_timezone({"TZ": "Europe/Sofia"}) == "Europe/Sofia"
    assert weather.weather_timezone({}) == "GMT"
    assert weather.weather_timezone({"TZ": ""}) == "GMT"


def test_resolve_location_warns_on_half_configured(capsys):
    env = {"WEATHER_LATITUDE": "42.6977", "WEATHER_LONGITUDE": ""}
    assert weather.resolve_location(42.69771, 23.32189, env) == (42.7, 23.32)
    out = capsys.readouterr().out
    assert "WEATHER_LATITUDE" in out and "both" in out
    weather.resolve_location(42.69771, 23.32189, {})
    assert capsys.readouterr().out == ""

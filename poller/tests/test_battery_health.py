from datetime import date, datetime, time, timedelta, timezone

import battery_health
import pytest
from battery_health import DayRecord, day_soc, estimate, soc_span_start

TZ = timezone(timedelta(hours=2))
DAY = date(2026, 3, 10)


def at(day_offset, hour, minute=0):
    return datetime(2026, 3, 10 + day_offset, hour, minute, tzinfo=TZ)


def test_day_soc_simple_drop():
    readings = [(at(-1, 22), 80.0), (at(0, 8), 75.0), (at(0, 18), 70.0)]
    assert day_soc(readings, [], DAY, TZ) == (10.0, False)


def test_day_soc_rise_marks_charged():
    readings = [(at(-1, 22), 80.0), (at(0, 8), 70.0), (at(0, 18), 78.0)]
    assert day_soc(readings, [], DAY, TZ)[1] is True


def test_day_soc_rise_of_one_is_noise():
    readings = [(at(-1, 22), 80.0), (at(0, 8), 70.0), (at(0, 18), 71.0)]
    assert day_soc(readings, [], DAY, TZ)[1] is False


def test_day_soc_charging_flag_marks_charged():
    readings = [(at(-1, 22), 80.0), (at(0, 18), 70.0)]
    assert day_soc(readings, [at(0, 12)], DAY, TZ) == (10.0, True)


def test_day_soc_charging_outside_window_ignored():
    readings = [(at(-1, 22), 80.0), (at(0, 18), 70.0)]
    assert day_soc(readings, [at(-1, 10), at(1, 3)], DAY, TZ) == (10.0, False)


def test_day_soc_no_prior_reading():
    readings = [(at(0, 8), 75.0), (at(0, 18), 70.0)]
    assert day_soc(readings, [], DAY, TZ) == (None, False)


def test_day_soc_no_reading_on_day():
    readings = [(at(-1, 22), 80.0)]
    assert day_soc(readings, [], DAY, TZ) == (None, False)


def rec(drop, consumed, regen=None, temp=None, charged=False, d=DAY):
    return DayRecord(d, drop, charged, consumed, regen, temp)


def test_estimate_basic():
    r = estimate([rec(12, 3.0, 1.0), rec(10, 4.7, 1.2)], 77.4)
    assert r["capacity_est_kwh"] == pytest.approx(35.0)
    assert r["capacity_est_net_kwh"] == pytest.approx(25.0)
    assert r["capacity_pct_of_nominal"] == pytest.approx(45.22, rel=0.01)
    assert r["days_used"] == 2
    assert r["soc_drop_total"] == 22


def test_estimate_excludes_charged_days():
    base = estimate([rec(12, 3.0, 1.0), rec(10, 4.7, 1.2)], 77.4)
    more = estimate(
        [rec(12, 3.0, 1.0), rec(10, 4.7, 1.2), rec(50, 1.0, charged=True)], 77.4
    )
    assert more == base


def test_estimate_below_threshold_returns_none():
    assert estimate([rec(10, 3.0), rec(9, 3.0)], 77.4) is None


def test_estimate_without_nominal():
    r = estimate([rec(12, 3.0), rec(10, 4.7)], None)
    assert r["capacity_pct_of_nominal"] is None


def test_estimate_temp_mean_ignores_none():
    r = estimate([rec(12, 3.0, temp=10.0), rec(10, 4.7), rec(5, 1, temp=20.0)], None)
    assert r["temp_mean_c"] == 15.0


def test_estimate_temp_mean_none_when_no_temps():
    assert estimate([rec(12, 3.0), rec(10, 4.7)], None)["temp_mean_c"] is None


def test_soc_span_start():
    readings = [(at(-4, 22), 90.0), (at(0, 8), 80.0)]
    assert soc_span_start(readings, DAY, TZ) == date(2026, 3, 6)
    assert soc_span_start(readings, date(2026, 3, 8), TZ) is None


def local_noon(d, hour=12):
    return datetime.combine(d, time(hour)).astimezone()


def test_update_sums_energy_over_gap_and_stamps_points(monkeypatch):
    today = date(2026, 3, 10)
    day = timedelta(days=1)
    soc = [(today - 4 * day, 90.0), (today - day, 60.0), (today, 50.0)]
    records = [
        {"_time": local_noon(d, 22), "_field": "soc_pct", "_value": v} for d, v in soc
    ]
    energy = {today - 3 * day: 2.0, today - 2 * day: 3.0, today - day: 5.0, today: 4.0}
    records += [
        {"_time": local_noon(d), "_field": "consumed_kwh", "_value": v}
        for d, v in energy.items()
    ]
    written = []
    monkeypatch.setattr(battery_health, "query_records", lambda flux: records)
    monkeypatch.setattr(battery_health, "get_vehicle_tag", lambda: "VIN1")
    monkeypatch.setenv("INFLUX_BUCKET", "vehicle")
    monkeypatch.setattr(
        battery_health,
        "write_point",
        lambda m, f, tags=None, timestamp=None: written.append((m, f, tags, timestamp)),
    )

    n = battery_health.update_battery_health(480.0, 77.4, today, days_back=2, window=2)

    assert n == 2
    by_date = {tags["date"]: (f, ts) for _, f, tags, ts in written}
    today_f, today_ts = by_date["20260310"]
    yday_f, yday_ts = by_date["20260309"]
    # yesterday's drop (30) spans three dates: 2 + 3 + 5 = 10 kWh
    assert yday_f["capacity_est_kwh"] == pytest.approx(10 / 0.30)
    assert today_f["capacity_est_kwh"] == pytest.approx(14 / 0.40)
    assert today_f["range_at_100_est_km"] == 480.0
    assert "range_at_100_est_km" not in yday_f
    assert today_ts == local_noon(today, 0)
    assert yday_ts == local_noon(today - day, 0)


def test_update_excludes_day_when_span_misses_energy(monkeypatch):
    today = date(2026, 3, 10)
    day = timedelta(days=1)
    records = [
        {"_time": local_noon(today - 3 * day, 22), "_field": "soc_pct", "_value": 90.0},
        {"_time": local_noon(today, 22), "_field": "soc_pct", "_value": 40.0},
        {"_time": local_noon(today), "_field": "consumed_kwh", "_value": 9.0},
    ]
    written = []
    monkeypatch.setattr(battery_health, "query_records", lambda flux: records)
    monkeypatch.setattr(battery_health, "get_vehicle_tag", lambda: "VIN1")
    monkeypatch.setenv("INFLUX_BUCKET", "vehicle")
    monkeypatch.setattr(
        battery_health, "write_point", lambda m, f, **kw: written.append(f)
    )
    battery_health.update_battery_health(None, None, today, days_back=1, window=1)
    assert written == []

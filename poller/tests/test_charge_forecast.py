from datetime import date, timedelta

import pytest
from charge_forecast import (
    DayHistory,
    EfficiencyModel,
    expected_km,
    fit_efficiency,
    kwh_per_pct,
    parse_forecast_days,
    project,
)

TODAY = date(2026, 12, 18)  # a Friday


def line_days(n=12, km=20.0, slope=-1.0, intercept=30.0):
    return [
        DayHistory(
            TODAY - timedelta(days=i + 1),
            km,
            km * (intercept + slope * i) / 100,
            float(i),
        )
        for i in range(n)
    ]


def line_model():
    return EfficiencyModel("temperature", 30.0, -1.0, 12, 19.0, 30.0)


def avg_model(eff=25.0):
    return EfficiencyModel("average", eff, 0.0, 12, eff, eff)


def flat_km(km, n=28):
    return {TODAY - timedelta(days=i): km for i in range(1, n + 1)}


def temps(n=3):
    return [(TODAY + timedelta(days=i), 5.0) for i in range(n)]


def test_fit_temperature_line():
    m = fit_efficiency(line_days())
    assert m.kind == "temperature"
    assert m.a == pytest.approx(30.0)
    assert m.b == pytest.approx(-1.0)


def test_fit_excludes_short_and_extreme_days():
    days = line_days()
    days.append(DayHistory(TODAY - timedelta(days=20), 3.0, 0.5, 5.0))
    days.append(DayHistory(TODAY - timedelta(days=21), 36.0, 31.4, 5.0))
    m = fit_efficiency(days)
    assert m.a == pytest.approx(30.0)
    assert m.b == pytest.approx(-1.0)
    assert m.days_used == 12


def test_fit_falls_back_to_average():
    assert fit_efficiency(line_days(9)).kind == "average"
    narrow = [
        DayHistory(TODAY - timedelta(days=i + 1), 20.0, 5.0 + i * 0.1, float(i % 5))
        for i in range(12)
    ]
    m = fit_efficiency(narrow)
    assert m.kind == "average"
    assert m.a == pytest.approx(
        sum(d.kwh for d in narrow) / sum(d.km for d in narrow) * 100
    )


def test_fit_empty_returns_none():
    assert fit_efficiency([]) is None


def test_predict_clamped():
    m = line_model()
    assert m.predict(-10) == 30
    assert m.predict(40) == 19


def test_predict_none_temp_uses_a():
    assert line_model().predict(None) == 30.0
    assert (
        EfficiencyModel("temperature", 35.0, -1.0, 12, 19.0, 30.0).predict(None) == 30.0
    )


def test_expected_km_missing_days_are_zero():
    km = {TODAY - timedelta(days=i): 28.0 for i in range(1, 15)}
    assert expected_km(km, TODAY, TODAY + timedelta(days=1)) == pytest.approx(14.0)


def test_expected_km_weekday():
    monday = date(2026, 12, 21)
    km = flat_km(10.0, 28)
    mondays = [monday - timedelta(days=7 * i) for i in range(1, 9)]
    for d in mondays[:6]:
        km[d] = 50.0
    assert expected_km(km, TODAY, monday) == pytest.approx(37.5)
    tuesday = monday + timedelta(days=1)
    assert expected_km(km, TODAY, tuesday) == pytest.approx(
        sum(v for d, v in km.items() if d >= TODAY - timedelta(days=28)) / 28
    )


def test_kwh_per_pct():
    assert kwh_per_pct(52.4, 77.4) == pytest.approx(0.524)
    assert kwh_per_pct(None, 77.4) == pytest.approx(0.7353, abs=1e-4)
    assert kwh_per_pct(None, None) is None


def test_project_finds_charge_day():
    rows, s = project(29, TODAY, temps(), avg_model(), flat_km(30.0), 0.0, 0.5, 20)
    assert rows[0].pct == pytest.approx(15)
    assert rows[0].soc_end == pytest.approx(14)
    assert s["days_until_charge"] == 0
    assert s["charge_by_date"] == TODAY.isoformat()


def test_project_today_remaining_km():
    rows, _ = project(80, TODAY, temps(), avg_model(), flat_km(30.0), 40.0, 0.5, 20)
    assert rows[0].pct == 0
    assert rows[0].soc_end == 80
    assert rows[0].kwh == pytest.approx(30 * 25 / 100)


def test_project_none_within_horizon():
    rows, s = project(90, TODAY, temps(), avg_model(), flat_km(5.0), 0.0, 0.5, 20)
    assert len(rows) == 3
    assert s["charge_by_date"] == "none"
    assert s["days_until_charge"] == -1


def test_project_already_below_threshold():
    _, s = project(15, TODAY, temps(), avg_model(), flat_km(5.0), 0.0, 0.5, 20)
    assert s["days_until_charge"] == 0
    assert s["charge_by_date"] == TODAY.isoformat()


def test_project_without_capacity():
    rows, s = project(60, TODAY, temps(), avg_model(), flat_km(30.0), 0.0, None, 20)
    assert all(r.pct is None and r.soc_end is None for r in rows)
    assert s["charge_by_date"] == "unknown"
    assert s["days_until_charge"] == -1


def test_project_without_soc():
    rows, s = project(None, TODAY, temps(), avg_model(), flat_km(30.0), 0.0, 0.5, 20)
    assert all(r.pct is None and r.soc_end is None for r in rows)
    assert s["charge_by_date"] == "unknown"
    assert s["days_until_charge"] == -1


def test_project_soc_end_clamped_at_zero():
    rows, s = project(10, TODAY, temps(), avg_model(), flat_km(100.0), 0.0, 0.5, 20)
    assert all(r.soc_end >= 0 for r in rows)
    assert rows[-1].soc_end == 0
    assert s["days_until_charge"] == 0


def test_project_clamp_keeps_first_crossing():
    rows, s = project(50, TODAY, temps(4), avg_model(), flat_km(60.0), 0.0, 0.5, 20)
    assert s["days_until_charge"] == 1
    assert rows[-1].soc_end == 0


def test_parse_forecast_days(capsys):
    assert parse_forecast_days(None) == 7
    assert parse_forecast_days("") == 7
    assert parse_forecast_days(" 5 ") == 5
    assert parse_forecast_days("99") == 15
    assert parse_forecast_days("-3") == 0
    assert parse_forecast_days("abc") == 7
    assert "FORECAST_DAYS" in capsys.readouterr().out


def _records(days=20, with_soc=True):
    from datetime import datetime, time

    def ts(d):
        return datetime.combine(d, time()).astimezone()

    recs = []
    for i in range(days):
        d = TODAY - timedelta(days=i + 1)
        t = float(i)
        recs.append(rec(ts(d), "energy_daily", "distance_km", 20.0))
        recs.append(rec(ts(d), "energy_daily", "consumed_kwh", 20.0 * (30 - i) / 100))
        recs.append(rec(ts(d), "weather_daily", "temp_mean_c", t))
    recs.append(rec(ts(TODAY), "weather_daily", "temp_mean_c", 3.0))
    if with_soc:
        recs.append(rec(ts(TODAY), "battery_health", "capacity_est_kwh", 50.0))
        recs.append(rec(ts(TODAY), "vehicle_status", "soc_pct", 40.0))
    return recs


def rec(t, m, f, v):
    return {"_time": t, "_measurement": m, "_field": f, "_value": v}


def _patch(monkeypatch, records):
    import influx_writer
    import weather

    monkeypatch.setenv("INFLUX_BUCKET", "b")
    writes = []
    monkeypatch.setattr(influx_writer, "query_records", lambda flux: records)
    monkeypatch.setattr(influx_writer, "get_vehicle_tag", lambda: "VIN1")
    monkeypatch.setattr(
        influx_writer,
        "write_point",
        lambda m, f, tags=None, timestamp=None, **kw: writes.append(
            (m, f, tags, timestamp)
        ),
    )
    monkeypatch.setattr(
        weather,
        "get_forecast",
        lambda: [(TODAY + timedelta(days=i), 2.0) for i in range(1, 8)],
    )
    return writes


def test_update_charge_forecast_end_to_end(monkeypatch):
    from charge_forecast import update_charge_forecast

    writes = _patch(monkeypatch, _records())
    assert update_charge_forecast(TODAY, 20.0, 77.4) == 8
    rows = [w for w in writes if w[0] == "charge_forecast"]
    assert len(rows) == 8
    assert rows[0][2] == {"date": "20261218"}
    assert rows[0][3].hour == 0 and rows[0][3].minute == 0
    assert rows[0][3].date() == TODAY
    summary = [w for w in writes if w[0] == "charge_forecast_summary"]
    assert len(summary) == 1
    assert "charge_by_date" in summary[0][1] and "model" in summary[0][1]


def test_update_charge_forecast_no_weather_forecast(monkeypatch, capsys):
    import weather
    from charge_forecast import update_charge_forecast

    writes = _patch(monkeypatch, _records())
    monkeypatch.setattr(weather, "get_forecast", list)
    assert update_charge_forecast(TODAY, 20.0, 77.4) == 0
    assert writes == []
    assert "no weather forecast yet" in capsys.readouterr().out


def _today_distance_used(monkeypatch, extra):
    from charge_forecast import update_charge_forecast

    writes = _patch(monkeypatch, _records() + extra)
    update_charge_forecast(TODAY, 20.0, 77.4)
    rows = [w for w in writes if w[0] == "charge_forecast"]
    return rows[0][1]


def test_km_today_from_trips(monkeypatch):
    from datetime import datetime, time

    mid = datetime.combine(TODAY, time()).astimezone()
    base = _today_distance_used(monkeypatch, [])
    trips = [rec(mid, "trips", "distance_km", 10.0)] * 2
    with_trips = _today_distance_used(
        monkeypatch, trips + [rec(mid, "energy_daily", "distance_km", 1.0)]
    )
    # 20 km of trips are already done today, so less of today's use remains
    assert with_trips["pct_pred"] < base["pct_pred"]
    big = _today_distance_used(monkeypatch, [rec(mid, "trips", "distance_km", 500.0)])
    assert big["pct_pred"] == 0


def test_km_today_falls_back_to_energy_daily(monkeypatch):
    from datetime import datetime, time

    mid = datetime.combine(TODAY, time()).astimezone()
    got = _today_distance_used(
        monkeypatch, [rec(mid, "energy_daily", "distance_km", 500.0)]
    )
    assert got["pct_pred"] == 0


def test_update_charge_forecast_no_history(monkeypatch):
    from charge_forecast import update_charge_forecast

    writes = _patch(monkeypatch, [])
    assert update_charge_forecast(TODAY, 20.0, None) == 0
    assert writes == []

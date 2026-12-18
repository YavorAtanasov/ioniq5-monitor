"""Charging forecast: when will the battery reach the charge threshold.

Pure logic. Driving efficiency (kWh/100 km) is fitted against temperature from
recent days, expected daily distance comes from the usual per-weekday usage,
and both are projected onto the state of charge day by day.
"""

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass
class DayHistory:
    day: date
    km: float | None
    kwh: float | None
    temp: float | None


@dataclass
class EfficiencyModel:
    kind: str  # "temperature" | "average"
    a: float
    b: float
    days_used: int
    lo: float
    hi: float

    def predict(self, temp: float | None) -> float:
        """Efficiency in kWh/100 km, clamped to the range seen in history."""
        eff = self.a
        if self.kind == "temperature" and temp is not None:
            eff = self.a + self.b * temp
        return min(max(eff, self.lo), self.hi)


@dataclass
class DayForecast:
    day: date
    temp: float | None
    km: float
    eff: float
    kwh: float
    pct: float | None
    soc_end: float | None


def fit_efficiency(
    days: list[DayHistory],
    min_days: int = 10,
    min_spread: float = 5.0,
    min_km: float = 5.0,
    max_eff: float = 60.0,
) -> EfficiencyModel | None:
    usable = [
        d
        for d in days
        if d.km is not None
        and d.kwh is not None
        and d.km >= min_km
        and d.kwh / d.km * 100 <= max_eff
    ]
    if not usable:
        return None
    effs = [d.kwh / d.km * 100 for d in usable]
    lo, hi = min(effs), max(effs)

    with_temp = [d for d in usable if d.temp is not None]
    if len(with_temp) >= min_days:
        temps = [d.temp for d in with_temp]
        if max(temps) - min(temps) >= min_spread:
            w = [d.km for d in with_temp]
            ys = [d.kwh / d.km * 100 for d in with_temp]
            sw = sum(w)
            mx = sum(wi * t for wi, t in zip(w, temps)) / sw
            my = sum(wi * y for wi, y in zip(w, ys)) / sw
            sxx = sum(wi * (t - mx) ** 2 for wi, t in zip(w, temps))
            sxy = sum(wi * (t - mx) * (y - my) for wi, t, y in zip(w, temps, ys))
            b = sxy / sxx
            return EfficiencyModel("temperature", my - b * mx, b, len(usable), lo, hi)

    a = sum(d.kwh for d in usable) / sum(d.km for d in usable) * 100
    return EfficiencyModel("average", a, 0.0, len(usable), lo, hi)


def expected_km(km_by_day: dict[date, float], today: date, target: date) -> float:
    """Usual distance on `target`: same-weekday mean, else the 28-day mean."""
    same = [
        today - timedelta(days=i)
        for i in range(1, 57)
        if (today - timedelta(days=i)).weekday() == target.weekday()
    ]
    if sum(d in km_by_day for d in same) >= 6:
        return sum(km_by_day.get(d, 0.0) for d in same) / len(same)
    recent = (today - timedelta(days=i) for i in range(1, 29))
    return sum(km_by_day.get(d, 0.0) for d in recent) / 28


def kwh_per_pct(
    capacity_est_kwh: float | None, nominal_kwh: float | None
) -> float | None:
    if capacity_est_kwh:
        return capacity_est_kwh / 100
    if nominal_kwh:
        return nominal_kwh * 0.95 / 100
    return None


def project(
    soc_now: float | None,
    today: date,
    temps: list[tuple[date, float | None]],
    model: EfficiencyModel,
    km_by_day: dict[date, float],
    km_today: float,
    per_pct: float | None,
    threshold: float,
) -> tuple[list[DayForecast], dict]:
    """Day-by-day forecast; `temps` lists today first, then the future days."""
    rows: list[DayForecast] = []
    soc = soc_now
    charge_idx: int | None = None
    for i, (day, temp) in enumerate(temps):
        km = expected_km(km_by_day, today, day)
        eff = model.predict(temp)
        kwh = km * eff / 100
        pct = soc_end = None
        if per_pct is not None and soc is not None:
            use_kwh = max(km - km_today, 0.0) * eff / 100 if i == 0 else kwh
            pct = use_kwh / per_pct
            raw_end = soc - pct
            if charge_idx is None and raw_end < threshold:
                charge_idx = i
            soc_end = max(raw_end, 0.0)
            soc = soc_end
        rows.append(DayForecast(day, temp, km, eff, kwh, pct, soc_end))

    summary: dict = {
        "soc_now": soc_now,
        "threshold_pct": threshold,
        "model": model.kind,
        "days_until_charge": -1.0,
        "days_used": model.days_used,
        "kwh_per_pct": per_pct,
        "fit_a": model.a,
        "fit_b": model.b,
    }
    if soc_now is not None and soc_now < threshold:
        charge_idx = 0
    if charge_idx is not None:
        summary["days_until_charge"] = float(charge_idx)
        summary["charge_by_date"] = temps[charge_idx][0].isoformat()
        if soc_now is not None and soc_now < threshold:
            summary["charge_by_date"] = today.isoformat()
    elif per_pct is None or soc_now is None:
        summary["charge_by_date"] = "unknown"
    else:
        summary["charge_by_date"] = "none"
    return rows, summary


def parse_forecast_days(raw: str | None) -> int:
    """FORECAST_DAYS: 7 if unset or invalid, clamped to 0..15."""
    raw = (raw or "").strip()
    if not raw:
        return 7
    try:
        return min(max(int(raw), 0), 15)
    except ValueError:
        print(f"[forecast] ignoring FORECAST_DAYS={raw!r}: not a whole number")
        return 7


QUERY_DAYS = 60


def _flux() -> str:
    import json
    import os

    from influx_writer import get_vehicle_tag

    return f"""
base = from(bucket: {json.dumps(os.environ["INFLUX_BUCKET"])})
  |> range(start: -{QUERY_DAYS}d)
  |> filter(fn: (r) => r.vehicle == {json.dumps(get_vehicle_tag())})
daily = base
  |> filter(fn: (r) =>
      (r._measurement == "energy_daily" and (r._field == "distance_km" or r._field == "consumed_kwh"))
      or (r._measurement == "trips" and r._field == "distance_km")
      or (r._measurement == "weather_daily" and r._field == "temp_mean_c"))
latest = base
  |> filter(fn: (r) =>
      (r._measurement == "battery_health" and r._field == "capacity_est_kwh")
      or (r._measurement == "vehicle_status" and r._field == "soc_pct"))
  |> group(columns: ["_measurement", "_field"])
  |> sort(columns: ["_time"])
  |> last()
union(tables: [daily, latest])
  |> keep(columns: ["_time", "_measurement", "_field", "_value"])
"""


def update_charge_forecast(
    today: date, threshold: float, nominal_kwh: float | None
) -> int:
    """Write the per-day `charge_forecast` points and a summary; returns #days."""
    from datetime import datetime, time

    import weather
    from influx_writer import query_records, write_point

    daily: dict[tuple[str, date], float] = {}
    trips_km: dict[date, float] = {}
    capacity = soc = None
    for rec in query_records(_flux()):
        t, m, field, value = (
            rec["_time"],
            rec["_measurement"],
            rec["_field"],
            rec["_value"],
        )
        if m == "battery_health":
            capacity = float(value)
        elif m == "vehicle_status":
            soc = float(value)
        elif m == "trips":
            day = t.astimezone().date()
            trips_km[day] = trips_km.get(day, 0.0) + float(value)
        else:
            daily[(field, t.astimezone().date())] = float(value)

    history = [
        DayHistory(
            d,
            daily.get(("distance_km", d)),
            daily.get(("consumed_kwh", d)),
            daily.get(("temp_mean_c", d)),
        )
        for d in (today - timedelta(days=i) for i in range(1, QUERY_DAYS + 1))
    ]
    model = fit_efficiency(history)
    if model is None:
        print("[forecast] not enough driving history yet")
        return 0

    forecast = weather.get_forecast()
    if not forecast:
        print("[forecast] no weather forecast yet, skipping")
        return 0

    km_by_day = {d.day: d.km for d in history if d.km is not None}
    temps = [(today, daily.get(("temp_mean_c", today))), *forecast]
    rows, summary = project(
        soc,
        today,
        temps,
        model,
        km_by_day,
        trips_km.get(today, daily.get(("distance_km", today), 0.0)),
        kwh_per_pct(capacity, nominal_kwh),
        threshold,
    )
    for r in rows:
        write_point(
            "charge_forecast",
            {
                "temp_mean_c": r.temp,
                "km_pred": r.km,
                "kwh_per_100km_pred": r.eff,
                "kwh_pred": r.kwh,
                "pct_pred": r.pct,
                "soc_end_pred": r.soc_end,
            },
            tags={"date": r.day.strftime("%Y%m%d")},
            timestamp=datetime.combine(r.day, time()).astimezone(),
        )
    write_point("charge_forecast_summary", summary)
    print(
        f"[forecast] below {threshold}% on {summary['charge_by_date']} "
        f"(model={model.kind}, days={model.days_used})"
    )
    return len(rows)

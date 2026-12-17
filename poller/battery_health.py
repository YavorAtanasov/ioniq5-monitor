"""Rough battery-capacity trend from SoC drop versus energy used.

Per local day, the SoC lost over the day is compared with the energy the car
reports it consumed; over a rolling window of days without charging that gives
an estimate of the usable capacity. See the README ("Battery health").
"""

import json
import os
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from itertools import pairwise

from influx_writer import get_vehicle_tag, query_records, write_point

# An SoC rise larger than this between two readings means the car was charged
# (SoC is reported as whole percent, so +-1 is rounding noise).
CHARGE_RISE_PCT = 1.0
QUERY_DAYS = 62


@dataclass
class DayRecord:
    day: date
    soc_drop: float | None
    charged: bool
    consumed_kwh: float | None
    regen_kwh: float | None
    temp_mean_c: float | None


def soc_span_start(
    readings: list[tuple[datetime, float]], day: date, tz: tzinfo | None = None
) -> date | None:
    """Local date of the last reading before `day`: where day_soc's span starts.

    None when there is no such reading or none on `day` itself.
    """
    before = [
        r[0].astimezone(tz).date() for r in readings if r[0].astimezone(tz).date() < day
    ]
    on_day = any(r[0].astimezone(tz).date() == day for r in readings)
    return before[-1] if before and on_day else None


def day_soc(
    readings: list[tuple[datetime, float]],
    charging: list[datetime],
    day: date,
    tz: tzinfo | None = None,
) -> tuple[float | None, bool]:
    """SoC lost on a local `day` and whether the car was charged in that span.

    The span runs from the last reading before the day to the last reading on
    it. `readings` are (aware time, soc) sorted by time; `tz=None` is the
    system's local time zone.
    """
    before = [r for r in readings if r[0].astimezone(tz).date() < day]
    on_day = [r for r in readings if r[0].astimezone(tz).date() == day]
    if not before or not on_day:
        return None, False
    window = [before[-1], *on_day]
    start, end = window[0][0], window[-1][0]
    charged = any(start <= t <= end for t in charging) or any(
        b[1] - a[1] > CHARGE_RISE_PCT for a, b in pairwise(window)
    )
    return window[0][1] - window[-1][1], charged


def estimate(
    days: list[DayRecord], nominal_kwh: float | None, min_soc_drop: float = 20.0
) -> dict | None:
    """Usable capacity from days with no charging; None if too little data."""
    used = [
        d
        for d in days
        if not d.charged
        and d.soc_drop is not None
        and d.soc_drop > 0
        and d.consumed_kwh is not None
    ]
    drop = sum(d.soc_drop for d in used)
    if drop < min_soc_drop:
        return None
    capacity = sum(d.consumed_kwh for d in used) / (drop / 100)
    net = sum(d.consumed_kwh - (d.regen_kwh or 0) for d in used) / (drop / 100)
    temps = [d.temp_mean_c for d in used if d.temp_mean_c is not None]
    return {
        "capacity_est_kwh": capacity,
        "capacity_est_net_kwh": net,
        "capacity_pct_of_nominal": (
            capacity / nominal_kwh * 100 if nominal_kwh else None
        ),
        "days_used": len(used),
        "soc_drop_total": drop,
        "temp_mean_c": sum(temps) / len(temps) if temps else None,
    }


def _flux():
    return f"""
from(bucket: {json.dumps(os.environ["INFLUX_BUCKET"])})
  |> range(start: -{QUERY_DAYS}d)
  |> filter(fn: (r) => r.vehicle == {json.dumps(get_vehicle_tag())})
  |> filter(fn: (r) =>
      (r._measurement == "vehicle_status" and (r._field == "soc_pct" or r._field == "is_charging"))
      or (r._measurement == "energy_daily" and (r._field == "consumed_kwh" or r._field == "regen_kwh"))
      or (r._measurement == "weather_daily" and r._field == "temp_mean_c"))
  |> keep(columns: ["_time", "_measurement", "_field", "_value"])
"""


def update_battery_health(
    range_at_100_km: float | None,
    nominal_kwh: float | None,
    today: date,
    days_back: int = 30,
    window: int = 30,
) -> int:
    """Write one `battery_health` point per recent day; returns how many."""
    soc, charging = [], []
    daily: dict[tuple[str, date], float] = {}
    for rec in query_records(_flux()):
        t, field, value = rec["_time"], rec["_field"], rec["_value"]
        if field == "soc_pct":
            soc.append((t, float(value)))
        elif field == "is_charging":
            if value:
                charging.append(t)
        else:
            daily[(field, t.astimezone().date())] = float(value)
    soc.sort()

    records = {}
    for i in range(days_back + window - 1):
        d = today - timedelta(days=i)
        drop, charged = day_soc(soc, charging, d)
        # The SoC drop spans from the last reading before d, which can be days
        # back; the energy must cover the same span. A date without energy
        # data makes the day's consumed unknown (the day is then left out).
        start = soc_span_start(soc, d)
        span = (
            []
            if start is None
            else [start + timedelta(days=k) for k in range(1, (d - start).days + 1)]
        )
        consumed = [daily.get(("consumed_kwh", x)) for x in span]
        known = bool(span) and None not in consumed
        records[d] = DayRecord(
            d,
            drop,
            charged,
            sum(consumed) if known else None,
            sum(daily.get(("regen_kwh", x), 0.0) for x in span) if known else None,
            daily.get(("temp_mean_c", d)),
        )

    written = 0
    for i in range(days_back):
        end = today - timedelta(days=i)
        days = [records[end - timedelta(days=k)] for k in range(window)]
        fields = estimate(days, nominal_kwh) or {}
        if i == 0:
            fields["range_at_100_est_km"] = range_at_100_km
        if not any(v is not None for v in fields.values()):
            continue
        write_point(
            "battery_health",
            fields,
            tags={"date": end.strftime("%Y%m%d")},
            timestamp=datetime.combine(end, time()).astimezone(),
        )
        written += 1
    return written

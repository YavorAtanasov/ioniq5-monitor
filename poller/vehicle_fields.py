"""Pure helpers that turn raw vehicle/trip API values into dashboard fields."""

from datetime import date, datetime, timedelta


def _get(obj, name, default=None):
    return getattr(obj, name, default)


def parse_trip_start(hhmmss):
    """ "160438" -> ("16:04", 16.07); None unless exactly 6 digits and a valid time."""
    if not isinstance(hhmmss, str) or len(hhmmss) != 6 or not hhmmss.isdigit():
        return None
    h, m, s = int(hhmmss[:2]), int(hhmmss[2:4]), int(hhmmss[4:])
    if h >= 24 or m >= 60 or s >= 60:
        return None
    return f"{h:02d}:{m:02d}", round(h + m / 60, 2)


def trip_start_datetime(yyyymmdd, hhmmss):
    """Trip start as an aware local datetime, or None if the time is unusable."""
    if parse_trip_start(hhmmss) is None:
        return None
    return datetime.strptime(yyyymmdd + hhmmss, "%Y%m%d%H%M%S").astimezone()


def range_at_100(target_range_km, limit_pct):
    """Estimated range at a full charge, scaled up from the range at the limit."""
    if target_range_km is None or not limit_pct:
        return None
    return target_range_km / limit_pct * 100


def consumption_30d_kwh_per_100km(value):
    """The API reports 30-day consumption in tenths of kWh/100 km."""
    if value is None:
        return None
    return value / 10


def as_bool(value):
    return None if value is None else bool(value)


def month_fields(month_info):
    """Flatten a month_trip_info into trips_monthly fields."""
    day_list = _get(month_info, "day_list", None) or []
    counts = [c for c in (_get(d, "trip_count") for d in day_list) if c is not None]
    summary = _get(month_info, "summary", None)
    return {
        "trip_count": sum(counts) if day_list else None,
        "distance_km": _get(summary, "distance"),
        "drive_time_min": _get(summary, "drive_time"),
        "idle_time_min": _get(summary, "idle_time"),
        "avg_speed_kmh": _get(summary, "avg_speed"),
        "max_speed_kmh": _get(summary, "max_speed"),
    }


def previous_month(yyyymm):
    year, month = int(yyyymm[:4]), int(yyyymm[4:])
    if month == 1:
        return f"{year - 1}12"
    return f"{year}{month - 1:02d}"


def trip_walk_start(state, today: date, lookback_days: int) -> date:
    """First day poll_trips should read.

    Until the one-shot "trip_start_backfilled" flag is set, re-read the whole
    lookback window so trips stored before start times existed get them.
    """
    earliest = today - timedelta(days=lookback_days)
    if not state.get("trip_start_backfilled") or not state.get("last_trip_date"):
        return earliest
    # older state files hold a full datetime; .date() reads both formats
    return max(datetime.fromisoformat(state["last_trip_date"]).date(), earliest)


def months_to_poll(last_poll_date: str | None, today: date) -> list[str]:
    """Months (yyyymm) the month-summary poll should read today; at most once a day.

    The previous month is included on the first run and whenever the month
    changed since the last poll, to catch its final totals.
    """
    if last_poll_date == today.isoformat():
        return []
    this_month = today.strftime("%Y%m")
    if last_poll_date is None or last_poll_date[:7] != today.isoformat()[:7]:
        return [previous_month(this_month), this_month]
    return [this_month]

import json
import os
import time
import traceback
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path

import schedule
from battery_health import update_battery_health
from charge_forecast import parse_forecast_days, update_charge_forecast
from common import get_target_vehicle, get_vehicle_manager
from influx_writer import set_vehicle_tag, write_point
from vehicle_fields import (
    as_bool,
    consumption_30d_kwh_per_100km,
    month_fields,
    months_to_poll,
    parse_trip_start,
    range_at_100,
    trip_start_datetime,
    trip_walk_start,
)
from version import __version__
from weather import (
    fetch,
    parse_daily,
    parse_hourly,
    resolve_location,
    set_forecast,
    set_hourly,
    split_days,
    temp_at,
    weather_timezone,
)

STATE_FILE = Path(__file__).resolve().parent / "data" / "state.json"
STATE_FILE.parent.mkdir(exist_ok=True)

# How far back poll_trips looks: the first-run backfill, and also the cap on
# how long a day that keeps failing is retried before it is given up on.
TRIP_LOOKBACK_DAYS = 6


# Latest range-at-100% estimate from poll_status, for the battery-health point.
_last_range_at_100: float | None = None


def nominal_capacity_kwh():
    """BATTERY_CAPACITY_KWH from the environment; None if unset or invalid."""
    raw = os.environ.get("BATTERY_CAPACITY_KWH", "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        print(f"[health] ignoring BATTERY_CAPACITY_KWH={raw!r}: not a number")
        return None


def charge_threshold_pct():
    """CHARGE_THRESHOLD_PCT from the environment; 20 if unset or invalid."""
    raw = os.environ.get("CHARGE_THRESHOLD_PCT", "").strip()
    if not raw:
        return 20.0
    try:
        return float(raw)
    except ValueError:
        print(f"[forecast] ignoring CHARGE_THRESHOLD_PCT={raw!r}: not a number")
        return 20.0


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        # state file missing or invalid -> start fresh
        return {"last_trip_date": None}
    except Exception as e:
        # Unexpected error reading state: log and return safe default
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        print(f"Error reading state file: {type(e).__name__}: {e}")
        traceback.print_exc()
        return {"last_trip_date": None}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, indent=2))


def check_state_writable():
    """Stop early if data/ can't be written, before using any API requests.

    Otherwise poll_trips couldn't record its progress and would re-fetch the
    whole lookback window on every run, quickly using up the daily limit.
    The usual cause: files created by an older image that ran as root.
    """
    target = STATE_FILE if STATE_FILE.exists() else STATE_FILE.parent
    if not os.access(target, os.W_OK):
        raise SystemExit(
            f"Cannot write to {target}. If it was created by an older version "
            "(which ran as root), run in the project folder: "
            "docker compose run --rm --user root poller chown -R 1000:1000 /app/data"
        )


def local_midnight(yyyymmdd):
    """Start of a day in the car's local time zone (TZ), as an aware datetime.

    Daily points (trips, energy) are stamped here so that, with the dashboard
    in the same time zone, each day's data sits at 00:00 of that day.
    """
    return datetime.strptime(yyyymmdd, "%Y%m%d").astimezone()


def g(obj, name, default=None):
    """getattr with a default, since not every field exists on every brand/region."""
    return getattr(obj, name, default)


# ---------------- STATUS POLL ----------------
def poll_status(vm, vehicle):
    global _last_range_at_100
    vm.check_and_refresh_token()
    vm.update_vehicle_with_cached_state(
        vehicle.id
    )  # cached only - doesn't wake the car

    ac_target = g(vehicle, "ev_target_range_charge_AC")
    ac_limit = g(vehicle, "ev_charge_limits_ac")
    range_100 = range_at_100(ac_target, ac_limit)
    if range_100 is not None:
        _last_range_at_100 = range_100
    fields = {
        "soc_pct": g(vehicle, "ev_battery_percentage"),
        "range_km": g(vehicle, "ev_driving_range", g(vehicle, "total_driving_range")),
        "odometer_km": g(vehicle, "odometer"),
        "battery12v_pct": g(vehicle, "car_battery_percentage"),
        "is_charging": g(vehicle, "ev_battery_is_charging"),
        "is_plugged_in": g(vehicle, "ev_battery_is_plugged_in"),
        "charging_power_kw": g(vehicle, "ev_charging_power"),
        "charge_time_dc_min": g(vehicle, "ev_estimated_fast_charge_duration"),
        "charge_time_station_min": g(vehicle, "ev_estimated_station_charge_duration"),
        "charge_time_mobile_min": g(vehicle, "ev_estimated_portable_charge_duration"),
        "ac_on": g(vehicle, "air_control_is_on"),
        "defrost_on": g(vehicle, "defrost_is_on"),
        "door_locked": g(vehicle, "is_locked"),
        "trunk_open": g(vehicle, "trunk_is_open"),
        "hood_open": g(vehicle, "hood_is_open"),
        "door_fl_open": g(vehicle, "front_left_door_is_open"),
        "door_fr_open": g(vehicle, "front_right_door_is_open"),
        "door_bl_open": g(vehicle, "back_left_door_is_open"),
        "door_br_open": g(vehicle, "back_right_door_is_open"),
        "ignition_on": g(vehicle, "engine_is_running"),
        "tire_warning": g(vehicle, "tire_pressure_all_warning_is_on"),
        "tire_fl_warning": as_bool(
            g(vehicle, "tire_pressure_front_left_warning_is_on")
        ),
        "tire_fr_warning": as_bool(
            g(vehicle, "tire_pressure_front_right_warning_is_on")
        ),
        "tire_rl_warning": as_bool(g(vehicle, "tire_pressure_rear_left_warning_is_on")),
        "tire_rr_warning": as_bool(
            g(vehicle, "tire_pressure_rear_right_warning_is_on")
        ),
        "washer_fluid_warning": as_bool(g(vehicle, "washer_fluid_warning_is_on")),
        "brake_fluid_warning": as_bool(g(vehicle, "brake_fluid_warning_is_on")),
        "smart_key_battery_warning": as_bool(
            g(vehicle, "smart_key_battery_warning_is_on")
        ),
        "sleep_mode": as_bool(g(vehicle, "sleep_mode_check")),
        "target_range_ac_km": ac_target,
        "target_range_dc_km": g(vehicle, "ev_target_range_charge_DC"),
        "charge_limit_ac_pct": ac_limit,
        "charge_limit_dc_pct": g(vehicle, "ev_charge_limits_dc"),
        "range_at_100_est_km": range_100,
        "consumption_30d_kwh_per_100km": consumption_30d_kwh_per_100km(
            g(vehicle, "power_consumption_30d")
        ),
        "latitude": g(vehicle, "location_latitude"),
        "longitude": g(vehicle, "location_longitude"),
        # lifetime cumulative counters, if exposed for this brand/region
        "lifetime_energy_consumed_kwh": _wh_to_kwh(g(vehicle, "total_power_consumed")),
        "lifetime_energy_regen_kwh": _wh_to_kwh(g(vehicle, "total_power_regenerated")),
    }

    # A cached update returns whatever the car last reported, which can be
    # hours old. Stamp the point with that report time, not the poll time:
    # re-polling an unchanged report then overwrites the same point instead
    # of repeating stale values (e.g. charging power after charging ended).
    reported_at = g(vehicle, "last_updated_at")
    if not isinstance(reported_at, datetime):
        reported_at = None  # write_point falls back to now
    write_point("vehicle_status", fields, timestamp=reported_at)
    print(
        f"[status] reported_at={reported_at} soc={fields['soc_pct']} "
        f"range={fields['range_km']} odo={fields['odometer_km']}"
    )


def _wh_to_kwh(value):
    if value is None:
        return None
    try:
        return float(value) / 1000.0
    except (TypeError, ValueError):
        return None


# ---------------- TRIPS POLL (distance/speed/time - cached, safe to poll often) ----------------
def poll_trips(vm, vehicle, state):
    # The API files trips under the car's *local* date, so walk local dates,
    # not UTC ones. In Docker, set TZ in .env to the car's time zone.
    today = datetime.now().date()
    start = trip_walk_start(state, today, TRIP_LOOKBACK_DAYS)

    first_failed: date | None = None
    day = start
    while day <= today:
        yyyymmdd = day.strftime("%Y%m%d")
        try:
            vm.update_day_trip_info(vehicle.id, yyyymmdd)
            day_info = g(vehicle, "day_trip_info")
            trip_list = g(day_info, "trip_list", []) if day_info else []
            day_ts = local_midnight(yyyymmdd)
            for idx, trip in enumerate(trip_list):
                fields = {
                    "distance_km": g(trip, "distance"),
                    "duration_min": g(trip, "drive_time"),
                    "idle_min": g(trip, "idle_time"),
                    "avg_speed_kmh": g(trip, "avg_speed"),
                    "max_speed_kmh": g(trip, "max_speed"),
                }
                trip_start = parse_trip_start(g(trip, "hhmmss"))
                if trip_start:
                    fields["start_time"], fields["start_hour"] = trip_start
                fields["start_temp_c"] = temp_at(
                    trip_start_datetime(yyyymmdd, g(trip, "hhmmss"))
                )
                write_point(
                    "trips",
                    fields,
                    tags={"date": yyyymmdd, "trip_index": idx},
                    timestamp=day_ts,
                )
            # Always log, even when empty - a silent "nothing to write" here
            # was previously indistinguishable from a broken query.
            print(
                f"[trips] {yyyymmdd}: day_info={'present' if day_info else 'MISSING'}, "
                f"trip_list has {len(trip_list)} entr{'y' if len(trip_list) == 1 else 'ies'}"
            )
        except (
            Exception
        ) as e:  # broad catch to keep polling resilient; re-raises interrupts
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"[trips] {yyyymmdd} FAILED: {type(e).__name__}: {e}")
            traceback.print_exc()
            if first_failed is None:
                first_failed = day

        day += timedelta(days=1)

    # Resume from the first day that failed so it is retried next run, instead
    # of being skipped for good. TRIP_LOOKBACK_DAYS caps how long that lasts.
    state["last_trip_date"] = (first_failed or today).isoformat()
    if first_failed is None:
        state["trip_start_backfilled"] = True
    save_state(state)


# ---------------- DAILY ENERGY POLL (cached, less frequent) ----------------
def _stat_date_str(stat):
    """DailyDrivingStats.date is a datetime/date object, not a yyyymmdd string - convert it."""
    dt = g(stat, "date")
    if dt is None:
        return None
    if hasattr(dt, "strftime"):
        return dt.strftime("%Y%m%d")
    return str(dt)


def poll_energy_daily(vm, vehicle, state):
    # The library fills vehicle.daily_stats during a *cached* update in every
    # region (EU, CA and US), so there is no need to force a live refresh -
    # which would wake the car and drain its 12V battery.
    vm.check_and_refresh_token()
    vm.update_vehicle_with_cached_state(vehicle.id)

    daily_stats = g(vehicle, "daily_stats", []) or []
    available_dates = [_stat_date_str(d) for d in daily_stats]
    if not daily_stats:
        print(
            "[energy] vehicle.daily_stats is empty - "
            "this brand/region/account may not expose it."
        )
        return
    else:
        print(f"[energy] daily_stats available for: {available_dates}")

    # Write out EVERY day the API gives us, rather than only checking a
    # narrow window tracked by our own state file. The API can return more
    # history than a day at a time, and our old date-walking logic was
    # silently missing it. Writes are idempotent (same date = overwrite),
    # so this is safe to repeat every run.
    for match in daily_stats:
        yyyymmdd = _stat_date_str(match)
        if not yyyymmdd:
            continue
        distance = g(match, "distance")
        consumed_kwh = _wh_to_kwh(g(match, "total_consumed"))
        regen_kwh = _wh_to_kwh(g(match, "regenerated_energy"))
        kwh_per_100km = (
            (consumed_kwh / distance) * 100
            if consumed_kwh is not None and distance
            else None
        )
        day_ts = local_midnight(yyyymmdd)
        write_point(
            "energy_daily",
            {
                "distance_km": distance,
                "consumed_kwh": consumed_kwh,
                "regen_kwh": regen_kwh,
                "kwh_per_100km": kwh_per_100km,
                "engine_kwh": _wh_to_kwh(g(match, "engine_consumption")),
                "climate_kwh": _wh_to_kwh(g(match, "climate_consumption")),
                "devices_kwh": _wh_to_kwh(g(match, "onboard_electronics_consumption")),
                "battery_care_kwh": _wh_to_kwh(g(match, "battery_care_consumption")),
            },
            tags={"date": yyyymmdd},
            timestamp=day_ts,
        )
        print(
            f"[energy] {yyyymmdd}: consumed={consumed_kwh} regen={regen_kwh} kwh/100km={kwh_per_100km}"
        )


# ---------------- MONTH SUMMARY POLL (once a day) ----------------
def poll_month_trips(vm, vehicle, state):
    today = datetime.now().date()
    for yyyymm in months_to_poll(state.get("last_month_poll_date"), today):
        try:
            vm.update_month_trip_info(vehicle.id, yyyymm)
            info = g(vehicle, "month_trip_info")
            if info is None:
                print(f"[month] {yyyymm}: month_trip_info MISSING")
                continue
            fields = month_fields(info)
            write_point(
                "trips_monthly",
                fields,
                tags={"month": yyyymm},
                timestamp=local_midnight(yyyymm + "01"),
            )
            print(
                f"[month] {yyyymm}: trips={fields['trip_count']} "
                f"distance={fields['distance_km']}"
            )
        except Exception as e:  # not available everywhere (e.g. US/CA); keep going
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"[month] {yyyymm} FAILED: {type(e).__name__}: {e}")
    # Marked even after a failure: a month that keeps failing then costs one
    # attempt a day, not one per energy run.
    state["last_month_poll_date"] = today.isoformat()
    save_state(state)


# ---------------- BATTERY HEALTH (computed from stored data, no API calls) ----------------
def poll_battery_health():
    written = update_battery_health(
        _last_range_at_100, nominal_capacity_kwh(), datetime.now().date()
    )
    print(f"[health] wrote {written} points")


# ---------------- WEATHER POLL (Open-Meteo, not the car API) ----------------
def poll_weather(vehicle):
    location = resolve_location(
        g(vehicle, "location_latitude"), g(vehicle, "location_longitude"), os.environ
    )
    if location is None:
        print("[weather] no location, skipping")
        return
    forecast_days = parse_forecast_days(os.environ.get("FORECAST_DAYS")) + 1
    resp = fetch(
        *location, tz=weather_timezone(os.environ), forecast_days=forecast_days
    )
    days, future = split_days(parse_daily(resp), datetime.now().date())
    for yyyymmdd, fields in days:
        write_point(
            "weather_daily",
            fields,
            tags={"date": yyyymmdd},
            timestamp=local_midnight(yyyymmdd),
        )
    set_hourly(parse_hourly(resp))
    set_forecast(future)
    print(f"[weather] wrote {len(days)} days, forecast {len(future)} days")


# ---------------- SCHEDULER ----------------
def record_run(job):
    """Heartbeat for the dashboard's "Poller ran": written after each job that
    succeeds, so a stale time there means the poller is down or failing."""
    write_point("poller", {"ok": True}, tags={"job": job})


LOGIN_RETRY_FIRST_SECONDS = 5 * 60
LOGIN_RETRY_MAX_SECONDS = 60 * 60


def login_with_retry(vm):
    """Log in and load the vehicle list, retrying with backoff on failure.

    Exiting instead would let Docker restart the container within seconds,
    and every restart logs in again - with a wrong password or a vendor
    outage that quickly burns the daily request limit or locks the account.
    """
    delay = LOGIN_RETRY_FIRST_SECONDS
    while True:
        try:
            vm.check_and_refresh_token()
            print("Logged in, fetching vehicle list...", flush=True)
            vm.update_all_vehicles_with_cached_state()
            return
        except Exception as e:  # broad catch to keep retrying; re-raises interrupts
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(
                f"Login failed: {type(e).__name__}: {e}. "
                f"Retrying in {delay // 60} min.",
                flush=True,
            )
            traceback.print_exc()
            time.sleep(delay)
            delay = min(delay * 2, LOGIN_RETRY_MAX_SECONDS)


def main():
    print(f"ioniq5-monitor v{__version__} starting up...", flush=True)
    check_state_writable()
    state = load_state()
    print("Loaded local state, connecting to Bluelink/Kia Connect...", flush=True)
    vm = get_vehicle_manager()
    print(
        "VehicleManager created, logging in (this can take a few seconds)...",
        flush=True,
    )
    login_with_retry(vm)
    vehicle = get_target_vehicle(vm)
    set_vehicle_tag(vehicle.VIN)
    print(f"Poller ready for vehicle id={vehicle.id}", flush=True)

    status_minutes = int(os.environ.get("STATUS_POLL_MINUTES", "60"))
    trip_minutes = int(os.environ.get("TRIP_POLL_MINUTES", "30"))
    energy_minutes = int(os.environ.get("ENERGY_POLL_MINUTES", "240"))
    weather_minutes = int(os.environ.get("WEATHER_POLL_MINUTES", "180"))

    def run_job(name: str, fn: Callable[[], None], record: bool = True) -> bool:
        try:
            fn()
            if record:
                record_run(name)
            return True
        except (
            Exception
        ) as e:  # broad catch to keep polling resilient; re-raises interrupts
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"{name} job error: {type(e).__name__}: {e}")
            traceback.print_exc()
            return False

    def run_status():
        run_job("status", lambda: poll_status(vm, vehicle))

    def run_weather():
        if run_job("weather", lambda: poll_weather(vehicle)):
            run_job(
                "forecast",
                lambda: update_charge_forecast(
                    datetime.now().date(),
                    charge_threshold_pct(),
                    nominal_capacity_kwh(),
                ),
            )

    def run_trips():
        # poll_status/poll_energy_daily refresh the token themselves
        def job():
            vm.check_and_refresh_token()
            poll_trips(vm, vehicle, state)

        run_job("trips", job)

    def run_energy():
        # separate jobs so a month failure doesn't hide energy
        run_job("energy", lambda: poll_energy_daily(vm, vehicle, state))
        run_job("month", lambda: poll_month_trips(vm, vehicle, state), record=False)
        run_job("health", poll_battery_health)

    run_status()
    run_weather()  # before trips, so new trips get their start temperature
    run_trips()
    run_energy()

    schedule.every(status_minutes).minutes.do(run_status)
    schedule.every(weather_minutes).minutes.do(run_weather)
    schedule.every(trip_minutes).minutes.do(run_trips)
    schedule.every(energy_minutes).minutes.do(run_energy)

    print(
        f"Scheduled: status every {status_minutes}m, trips every {trip_minutes}m, "
        f"energy every {energy_minutes}m, weather every {weather_minutes}m"
    )
    while True:
        schedule.run_pending()
        time.sleep(5)


if __name__ == "__main__":
    import sys

    try:
        main()
    except SystemExit as e:
        print(f"Exiting: {e}", flush=True)
        sys.exit(1)
    except Exception as e:
        if isinstance(e, (KeyboardInterrupt, SystemExit)):
            raise
        print("FATAL - unhandled exception:", flush=True)
        traceback.print_exc()
        sys.exit(1)

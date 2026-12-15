import json
import os
import time
import traceback
from datetime import date, datetime, timedelta
from pathlib import Path

import schedule
from common import get_target_vehicle, get_vehicle_manager
from influx_writer import set_vehicle_tag, write_point
from version import __version__

STATE_FILE = Path(__file__).resolve().parent / "data" / "state.json"
STATE_FILE.parent.mkdir(exist_ok=True)

# How far back poll_trips looks: the first-run backfill, and also the cap on
# how long a day that keeps failing is retried before it is given up on.
TRIP_LOOKBACK_DAYS = 6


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
    vm.check_and_refresh_token()
    vm.update_vehicle_with_cached_state(
        vehicle.id
    )  # cached only - doesn't wake the car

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
    earliest = today - timedelta(days=TRIP_LOOKBACK_DAYS)
    start = earliest
    if state.get("last_trip_date"):
        # older state files hold a full datetime; .date() reads both formats
        start = max(datetime.fromisoformat(state["last_trip_date"]).date(), earliest)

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

    def run_status():
        try:
            poll_status(vm, vehicle)
            record_run("status")
        except (
            Exception
        ) as e:  # broad catch to keep polling resilient; re-raises interrupts
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"poll_status error: {type(e).__name__}: {e}")
            traceback.print_exc()

    def run_trips():
        try:
            # poll_status/poll_energy_daily refresh the token themselves
            vm.check_and_refresh_token()
            poll_trips(vm, vehicle, state)
            record_run("trips")
        except (
            Exception
        ) as e:  # broad catch to keep polling resilient; re-raises interrupts
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"poll_trips error: {type(e).__name__}: {e}")
            traceback.print_exc()

    def run_energy():
        try:
            poll_energy_daily(vm, vehicle, state)
            record_run("energy")
        except (
            Exception
        ) as e:  # broad catch to keep polling resilient; re-raises interrupts
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            print(f"poll_energy_daily error: {type(e).__name__}: {e}")
            traceback.print_exc()

    run_status()
    run_trips()
    run_energy()

    schedule.every(status_minutes).minutes.do(run_status)
    schedule.every(trip_minutes).minutes.do(run_trips)
    schedule.every(energy_minutes).minutes.do(run_energy)

    print(
        f"Scheduled: status every {status_minutes}m, trips every {trip_minutes}m, energy every {energy_minutes}m"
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

"""
One-time migration: move daily points from midnight UTC to local midnight.

Previously, trips and energy_daily points were stamped at 00:00 UTC of their
day. The poller now stamps them at 00:00 in the car's time zone (TZ), so the
old points must move, or every day the poller rewrites would appear twice.

    python migrate_daily_timestamps.py           # dry run: show what would change
    python migrate_daily_timestamps.py --apply   # do it

In Docker (TZ is taken from .env, like the poller):

    docker compose run --rm poller python migrate_daily_timestamps.py --apply

Safe to run more than once: points already at local midnight are left alone.
If the new poller has already written a point for the same day, that newer
point is kept and the old one is only deleted.
"""

import os
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from urllib3.exceptions import TimeoutError as Urllib3Timeout

load_dotenv(dotenv_path=Path(__file__).resolve().parent.parent / ".env")

MEASUREMENTS = ("trips", "energy_daily")
TAGS = {"vehicle", "date", "trip_index"}
# The client's default 10 s timeout is too short for deletes on a Raspberry Pi
# (SD card): each delete rewrites index data and can take much longer.
TIMEOUT_MS = 10 * 60 * 1000


def local_midnight(yyyymmdd):
    return datetime.strptime(yyyymmdd, "%Y%m%d").astimezone()


def series_key(record, tags):
    return tuple(sorted((k, record[k]) for k in tags))


def main():
    apply = "--apply" in sys.argv
    bucket, org = os.environ["INFLUX_BUCKET"], os.environ["INFLUX_ORG"]
    print(f"Local time zone: {datetime.now().astimezone().tzname()}")
    if datetime.now().astimezone().utcoffset() == timedelta(0):
        print("TZ is UTC (or unset): local midnight is UTC midnight, nothing to do.")
        return

    with InfluxDBClient(
        url=os.environ["INFLUX_URL"],
        token=os.environ["INFLUX_TOKEN"],
        org=org,
        timeout=TIMEOUT_MS,
    ) as client:
        query_api = client.query_api()
        write_api = client.write_api(write_options=SYNCHRONOUS)
        delete_api = client.delete_api()

        for measurement in MEASUREMENTS:
            records = [
                r.values
                for table in query_api.query(
                    f'from(bucket: "{bucket}") |> range(start: 0)'
                    f' |> filter(fn: (r) => r._measurement == "{measurement}")'
                    ' |> pivot(rowKey: ["_time"], columnKey: ["_field"],'
                    ' valueColumn: "_value")'
                )
                for r in table.records
            ]
            existing = set()  # (series, time) already present
            to_move = []
            for r in records:
                tags = TAGS & r.keys()
                existing.add((series_key(r, tags), r["_time"]))
                if "date" not in r:
                    continue
                target = local_midnight(r["date"])
                if r["_time"] != target:
                    to_move.append((r, tags, target))

            old_times = defaultdict(int)
            points = []
            skipped = 0
            for r, tags, target in to_move:
                old_times[r["_time"]] += 1
                if (series_key(r, tags), target) in existing:
                    skipped += 1  # the poller already wrote this day; keep it
                    continue
                point = Point(measurement).time(target, WritePrecision.MS)
                for k in tags:
                    point = point.tag(k, r[k])
                for k, v in r.items():
                    if k in tags or k.startswith("_") or k in ("result", "table"):
                        continue
                    if v is not None:
                        point = point.field(k, v)
                points.append(point)

            print(
                f"{measurement}: {len(records)} points, {len(to_move)} to move "
                f"({len(points)} rewritten at local midnight, {skipped} already "
                f"there), {len(old_times)} old timestamps to delete"
            )
            if not apply:
                continue
            # Write everything first, delete afterwards: if anything stops
            # half-way, no data is lost, and running again finishes the job.
            if points:
                write_api.write(bucket=bucket, org=org, record=points)
                print(f"  wrote {len(points)} points")
            # Deleting by exact timestamp removes only the old points: none
            # of the new local-midnight points share a timestamp with them.
            for i, t in enumerate(sorted(old_times), 1):
                started = time.monotonic()
                try:
                    delete_api.delete(
                        start=t,
                        stop=t,
                        predicate=f'_measurement="{measurement}"',
                        bucket=bucket,
                        org=org,
                    )
                except (TimeoutError, Urllib3Timeout):
                    raise SystemExit(
                        f"\nDeleting {measurement} points at {t} timed out. InfluxDB "
                        "usually finishes it in the background: wait a few minutes "
                        "and run this command again - it continues where it stopped."
                    )
                print(
                    f"  deleted old {measurement} points {i}/{len(old_times)} "
                    f"({t:%Y-%m-%d}, {time.monotonic() - started:.1f}s)",
                    flush=True,
                )

    if not apply:
        print("\nDry run - nothing changed. Run again with --apply to migrate.")
    else:
        print(f"\nDone at {datetime.now(UTC):%Y-%m-%d %H:%M:%S} UTC.")


if __name__ == "__main__":
    main()

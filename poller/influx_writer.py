import os
import re
from datetime import UTC, datetime

from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from influxdb_client.rest import ApiException

_client = None
_write_api = None
_vehicle_tag = None


def set_vehicle_tag(vin):
    """Tag every point with this VIN: the vehicle actually polled, which can
    differ from BLUELINK_VIN when that is unset or matches no vehicle."""
    global _vehicle_tag
    _vehicle_tag = vin


def get_vehicle_tag():
    """The value of the `vehicle` tag that write_point puts on every point."""
    return _vehicle_tag or os.environ.get("BLUELINK_VIN", "default")


def _get_client():
    global _client
    if _client is None:
        _client = InfluxDBClient(
            url=os.environ["INFLUX_URL"],
            token=os.environ["INFLUX_TOKEN"],
            org=os.environ["INFLUX_ORG"],
        )
    return _client


def _get_write_api():
    global _write_api
    if _write_api is None:
        _write_api = _get_client().write_api(write_options=SYNCHRONOUS)
    return _write_api


def query_records(flux):
    """Run a Flux query; returns one dict (the record's values) per row."""
    tables = _get_client().query_api().query(flux, org=os.environ["INFLUX_ORG"])
    return [rec.values for table in tables for rec in table.records]


def _normalize(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    return str(v)


# InfluxDB rejects a whole point if any one field changes type, e.g. a flag the
# API sent as 0/1 arriving as true/false after a library update. It names only
# the first conflicting field, so drop fields one at a time and retry.
_TYPE_CONFLICT = re.compile(r'field type conflict: input field \\?"([^"\\]+)\\?"')


def write_point(measurement, fields, tags=None, timestamp=None, vehicle_tag=None):
    tags = tags or {}
    timestamp = timestamp or datetime.now(UTC)
    vehicle_tag = vehicle_tag or get_vehicle_tag()
    fields = {k: _normalize(v) for k, v in fields.items() if v is not None}

    while fields:
        point = Point(measurement).tag("vehicle", vehicle_tag)
        for k, v in tags.items():
            point = point.tag(k, str(v))
        for k, v in fields.items():
            point = point.field(k, v)
        point = point.time(timestamp, WritePrecision.MS)
        try:
            _get_write_api().write(
                bucket=os.environ["INFLUX_BUCKET"],
                org=os.environ["INFLUX_ORG"],
                record=point,
            )
            return
        except ApiException as e:
            match = _TYPE_CONFLICT.search(str(e.body)) if e.status == 422 else None
            if not match or match.group(1) not in fields:
                raise
            name = match.group(1)
            print(
                f"[influx] {measurement}.{name}={fields.pop(name)!r} has a different "
                "type than earlier points; writing the point without it"
            )

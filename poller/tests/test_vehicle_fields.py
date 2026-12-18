from datetime import date
from types import SimpleNamespace

import pytest
from vehicle_fields import (
    as_bool,
    consumption_30d_kwh_per_100km,
    month_fields,
    months_to_poll,
    parse_trip_start,
    previous_month,
    range_at_100,
    trip_start_datetime,
    trip_walk_start,
)


def test_parse_trip_start_valid():
    assert parse_trip_start("160438") == ("16:04", 16.07)
    assert parse_trip_start("000000") == ("00:00", 0.0)


@pytest.mark.parametrize("bad", [None, "", "16", "2504xx", "250000", "126100", 160438])
def test_parse_trip_start_rejects(bad):
    assert parse_trip_start(bad) is None


def test_trip_start_datetime():
    dt = trip_start_datetime("20261214", "160438")
    assert (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second) == (
        2026,
        12,
        14,
        16,
        4,
        38,
    )
    assert dt.tzinfo is not None
    assert trip_start_datetime("20261214", None) is None


def test_range_at_100():
    assert range_at_100(398, 80) == pytest.approx(497.5)
    assert range_at_100(None, 80) is None
    assert range_at_100(398, 0) is None
    assert range_at_100(398, None) is None


def test_consumption_30d():
    assert consumption_30d_kwh_per_100km(279) == pytest.approx(27.9)
    assert consumption_30d_kwh_per_100km(None) is None


def test_as_bool():
    assert as_bool(0) is False and as_bool(1) is True and as_bool(None) is None


def test_month_fields():
    info = SimpleNamespace(
        summary=SimpleNamespace(
            distance=333, drive_time=836, idle_time=149, avg_speed=27.1, max_speed=120
        ),
        day_list=[
            SimpleNamespace(trip_count=2),
            SimpleNamespace(trip_count=None),
            SimpleNamespace(trip_count=3),
        ],
    )
    assert month_fields(info) == {
        "trip_count": 5,
        "distance_km": 333,
        "drive_time_min": 836,
        "idle_time_min": 149,
        "avg_speed_kmh": 27.1,
        "max_speed_kmh": 120,
    }


def test_month_fields_empty():
    f = month_fields(SimpleNamespace(summary=None, day_list=[]))
    assert all(v is None for v in f.values())


def test_previous_month():
    assert previous_month("202601") == "202512"
    assert previous_month("202612") == "202611"


def test_trip_walk_start_backfills_once():
    today = date(2026, 12, 17)
    state = {"last_trip_date": "2026-12-16"}
    assert trip_walk_start(state, today, 6) == date(2026, 12, 11)
    state["trip_start_backfilled"] = True
    assert trip_walk_start(state, today, 6) == date(2026, 12, 16)
    assert trip_walk_start({"trip_start_backfilled": True}, today, 6) == date(
        2026, 12, 11
    )
    # last_trip_date older than the lookback is capped; datetimes are read too
    state = {"trip_start_backfilled": True, "last_trip_date": "2026-11-01T10:00:00"}
    assert trip_walk_start(state, today, 6) == date(2026, 12, 11)


def test_months_to_poll():
    today = date(2026, 12, 17)
    assert months_to_poll(None, today) == ["202611", "202612"]
    assert months_to_poll("2026-12-16", today) == ["202612"]
    assert months_to_poll("2026-12-17", today) == []
    # month changed since the last poll, even if not on day 1
    assert months_to_poll("2026-11-30", today) == ["202611", "202612"]
    assert months_to_poll("2026-12-31", date(2027, 1, 2)) == ["202612", "202701"]

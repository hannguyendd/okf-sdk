from datetime import date, datetime, timedelta, timezone

import pytest

from okf_claude import weeks


def test_week_folder_year_boundary():
    assert weeks.week_folder(date(2025, 12, 30)) == "2025-12-29_2026-01-04"
    assert weeks.iso_week(date(2025, 12, 29)) == "2026-W01"


def test_week_folder_sunday_night_utc():
    assert weeks.week_folder(datetime(2026, 12, 13, 23, 30, tzinfo=timezone.utc)) == "2026-12-07_2026-12-13"
    # 2026-12-14T01:00+07:00 is Sunday 18:00 UTC
    local = datetime(2026, 12, 14, 1, 0, tzinfo=timezone(timedelta(hours=7)))
    assert weeks.week_folder(local) == "2026-12-07_2026-12-13"


def test_week_bounds_and_parse_roundtrip():
    assert weeks.week_bounds(date(2026, 12, 10)) == (date(2026, 12, 7), date(2026, 12, 13))
    assert weeks.parse_week_folder("2026-12-07_2026-12-13") == (date(2026, 12, 7), date(2026, 12, 13))


@pytest.mark.parametrize(
    "name",
    ["notes", "2026-12-08_2026-12-14", "2026-12-07_2026-12-12", "2026-12-07-2026-12-13", "2026-13-01_2026-13-07"],
)
def test_parse_week_folder_rejects(name):
    assert weeks.parse_week_folder(name) is None


def test_week_description_and_finished():
    assert weeks.week_description(date(2026, 12, 7)) == (
        "Claude Code sessions in 2026-W50 (Mon 7 Dec – Sun 13 Dec 2026), "
        "with one weekly summary per project."
    )
    assert not weeks.is_finished(date(2026, 12, 7), date(2026, 12, 13))
    assert weeks.is_finished(date(2026, 12, 7), date(2026, 12, 14))

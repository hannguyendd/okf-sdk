"""Weeks for episode folders: ISO weeks (Monday–Sunday) in UTC.

An episode's week folder is ``episodes/<monday>_<sunday>``, e.g.
``episodes/2026-12-07_2026-12-13``; names sort chronologically.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

_FOLDER_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})$")


def week_bounds(d: date) -> tuple[date, date]:
    """Monday and Sunday of ``d``'s ISO week."""
    monday = d - timedelta(days=d.weekday())
    return monday, monday + timedelta(days=6)


def _utc_date(when: datetime | date) -> date:
    if isinstance(when, datetime):
        if when.tzinfo is not None:
            when = when.astimezone(timezone.utc)
        return when.date()
    return when


def week_folder(when: datetime | date) -> str:
    start, end = week_bounds(_utc_date(when))
    return f"{start.isoformat()}_{end.isoformat()}"


def parse_week_folder(name: str) -> tuple[date, date] | None:
    """``(monday, sunday)`` for a valid week folder name, else ``None``."""
    m = _FOLDER_RE.match(name)
    if not m:
        return None
    try:
        start, end = date.fromisoformat(m.group(1)), date.fromisoformat(m.group(2))
    except ValueError:
        return None
    if start.weekday() != 0 or end != start + timedelta(days=6):
        return None
    return start, end


def iso_week(start: date) -> str:
    year, week, _ = start.isocalendar()
    return f"{year}-W{week:02d}"


def week_description(start: date) -> str:
    end = start + timedelta(days=6)
    return (
        f"Claude Code sessions in {iso_week(start)} "
        f"(Mon {start.day} {start:%b} – Sun {end.day} {end:%b %Y}), "
        "with one weekly summary per project."
    )


def is_finished(start: date, today: date) -> bool:
    """True once ``today`` is after the week's Sunday."""
    return today > start + timedelta(days=6)

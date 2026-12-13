"""Datele calendaristice în română, scrise la fel pe site și în textele generate."""

from datetime import date

MONTHS_RO = [
    "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie",
    "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie",
]


def date_ro(d: date | None) -> str:
    """„5 decembrie 2026”; o dată lipsă se scrie „—”."""
    return f"{d.day} {MONTHS_RO[d.month - 1]} {d.year}" if d else "—"

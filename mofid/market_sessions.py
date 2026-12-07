"""Market-specific trading calendars for Mofid-visible Iranian instruments.

These are conservative baseline windows, not a substitute for the live market
supervisor's notice or a symbol's own trading status. Instrument-specific
notices always override this calendar.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
SAT_TO_WED = frozenset({5, 6, 0, 1, 2})
THURSDAY = 3


@dataclass(frozen=True)
class MarketSchedule:
    preopen_start: time | None
    open_start: time
    close: time
    weekdays: frozenset[int] = SAT_TO_WED
    thursday_close: time | None = None


SCHEDULES = {
    # TSE/IFB equities: pre-open from 08:45; continuous session starts 09:00.
    "equity": MarketSchedule(time(8, 45), time(9, 0), time(12, 30)),
    # Fixed-income, real-estate, project and fund-of-funds ETFs.
    "fixed_income": MarketSchedule(time(8, 25), time(8, 30), time(18, 0)),
    # Gold/silver commodity funds and exchange-traded warehouse receipts.
    "gold_silver": MarketSchedule(
        time(11, 45), time(12, 0), time(18, 0),
        frozenset(SAT_TO_WED | {THURSDAY}),
        thursday_close=time(15, 0),
    ),
    # Agricultural warehouse receipts and related instruments.
    "agriculture": MarketSchedule(time(8, 45), time(8, 45), time(15, 0)),
}

# Runner windows are split to keep each authenticated browser session below
# GitHub-hosted runner limits and to avoid simultaneous Mofid logins.
RUNNER_WINDOWS = (
    (SAT_TO_WED, time(8, 20), time(13, 10), "MORNING_AND_EQUITY_CLOSE"),
    (SAT_TO_WED, time(13, 15), time(18, 5), "EXTENDED_HOURS"),
    (frozenset({THURSDAY}), time(11, 40), time(15, 5), "THURSDAY_COMMODITY"),
)


def _now_tehran(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(TEHRAN)
    if now.tzinfo is None:
        return now.replace(tzinfo=TEHRAN)
    return now.astimezone(TEHRAN)


def runner_window(now: datetime | None = None) -> tuple[time, time, str] | None:
    """Return the active non-overlapping browser-runner window, if any."""
    current = _now_tehran(now)
    clock = current.timetz().replace(tzinfo=None)
    for weekdays, start, end, name in RUNNER_WINDOWS:
        if current.weekday() in weekdays and start <= clock <= end:
            return start, end, name
    return None


def in_runner_window(now: datetime | None = None) -> bool:
    return runner_window(now) is not None


def classify_instrument(name: str = "", metadata: str = "") -> str:
    """Conservative text classifier; unknown products require symbol-level checks."""
    text = (str(name) + " " + str(metadata)).casefold()
    if any(token in text for token in ("اختیار", "آپشن", "option", "future", "آتی")):
        return "instrument_specific"
    if any(token in text for token in (
        "درآمد ثابت", "اخزا", "اراد", "مرابحه", "اوراق", "مستغلات",
        "املاک", "زمین و ساختمان", "پروژه", "صندوق در صندوق",
    )):
        return "fixed_income"
    if any(token in text for token in (
        "طلا", "سکه", "شمش", "نقره", "gold", "silver",
    )):
        return "gold_silver"
    if any(token in text for token in (
        "زعفران", "پسته", "گندم", "جو", "ذرت", "کشمش", "محصولات کشاورزی",
    )):
        return "agriculture"
    if any(token in text for token in (
        "سهام", "حق تقدم", "بورس", "فرابورس", "equity", "stock",
    )):
        return "equity"
    return "instrument_specific"


def market_state(
    instrument_class: str,
    now: datetime | None = None,
) -> str:
    """Return PREOPEN, OPEN, CLOSED or INSTRUMENT_SPECIFIC."""
    schedule = SCHEDULES.get(instrument_class)
    if schedule is None:
        return "INSTRUMENT_SPECIFIC"
    current = _now_tehran(now)
    if current.weekday() not in schedule.weekdays:
        return "CLOSED"
    clock = current.timetz().replace(tzinfo=None)
    if schedule.preopen_start and schedule.preopen_start <= clock < schedule.open_start:
        return "PREOPEN"
    close_time = (
        schedule.thursday_close
        if current.weekday() == THURSDAY and schedule.thursday_close is not None
        else schedule.close
    )
    if schedule.open_start <= clock <= close_time:
        return "OPEN"
    return "CLOSED"

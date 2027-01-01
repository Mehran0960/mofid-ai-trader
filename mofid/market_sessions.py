"""Instrument-class trading calendars for Mofid-visible Iranian markets.

Schedules are effective-dated baselines derived from exchange notices. A
symbol-level notice, halt, auction phase or broker state always overrides them.
Unknown instruments fail closed rather than inheriting another class's hours.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
SAT_TO_WED = frozenset({5, 6, 0, 1, 2})
SAT_TO_THU = frozenset({5, 6, 0, 1, 2, 3})
THURSDAY = 3
EQUITY_EXTENDED_FROM = date(2026, 12, 29)  # 1405/10/08
EQUITY_TAL_FROM = date(2026, 12, 29)  # TAL moved from 12:45-13:00 to 13:15-13:30
EQUITY_TAL_OLD_START = time(12, 45)
EQUITY_TAL_OLD_END = time(13, 0)
EQUITY_TAL_START = time(13, 15)
EQUITY_TAL_END = time(13, 30)


@dataclass(frozen=True)
class MarketSchedule:
    preopen_start: time | None
    open_start: time
    close: time
    weekdays: frozenset[int] = SAT_TO_WED
    thursday_close: time | None = None
    thursday_open_start: time | None = None
    thursday_preopen_start: time | None = None


SCHEDULES = {
    # TSE/IFB fixed-income ETFs: pre-open 08:25-08:30, trade 08:30-18:00.
    "fixed_income": MarketSchedule(time(8, 25), time(8, 30), time(18, 0)),
    # Eligible property, land/building, project and fund-of-funds ETFs:
    # pre-open 08:45-09:00, trade 09:00-18:00.
    "extended_fund": MarketSchedule(time(8, 45), time(9, 0), time(18, 0)),
    # TSE/IFB shares and equity/mixed ETFs: 09:00-12:30 through Dec 28;
    # from Dec 29 continuous trading extends to 13:00. Closing auction is
    # a separate phase and is not considered continuous-trading OPEN here.
    "equity": MarketSchedule(time(8, 45), time(9, 0), time(12, 30)),
    # Gold/silver ETFs, including AYAR: 12:00-18:00 Saturday-Wednesday.
    # Do not extend this ETF session to Thursday.
    "gold_silver": MarketSchedule(time(11, 45), time(12, 0), time(18, 0)),
    # Gold/silver commodity warehouse receipts and related certificates/
    # derivatives: Thursday 12:00-15:00 is a separate market session.
    "gold_silver_certificates": MarketSchedule(
        time(11, 45), time(12, 0), time(18, 0),
        SAT_TO_THU, thursday_close=time(15, 0),
    ),
    # Non-saffron agricultural warehouse receipts: 12:00-18:00 Sat-Wed;
    # Thursday 11:45-15:00 (pre-open 11:30-11:45).
    "agriculture": MarketSchedule(
        time(11, 45), time(12, 0), time(18, 0),
        SAT_TO_THU,
        thursday_close=time(15, 0),
        thursday_open_start=time(11, 45),
        thursday_preopen_start=time(11, 30),
    ),
    # Energy financial/derivative instruments: pre-open 08:55-09:00,
    # continuous trading 09:00-15:00. Trading weekdays default to Sat-Wed.
    "energy_instruments": MarketSchedule(time(8, 55), time(9, 0), time(15, 0)),
    # Energy physical markets (electricity, oil, gas and other carriers):
    # no pre-open in the published baseline; continuous trading 09:00-15:00.
    "energy_physical": MarketSchedule(None, time(9, 0), time(15, 0)),
}

# One browser session per market window. Thursday's commodity session is a
# separate window and therefore has its own scheduled runner start.
RUNNER_WINDOWS = (
    (SAT_TO_WED, time(8, 20), time(13, 10), "MORNING_AND_EQUITY_CLOSE"),
    (SAT_TO_WED, time(13, 15), time(18, 5), "EXTENDED_HOURS"),
    (frozenset({THURSDAY}), time(11, 40), time(15, 5), "THURSDAY_COMMODITY"),
)
OFFLINE_ORDER_START = time(18, 10)
THURSDAY_OFFLINE_ORDER_START = time(15, 10)
OFFLINE_ORDER_END = time(23, 55)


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


def in_offline_order_window(now: datetime | None = None) -> bool:
    """Allow offline tickets after the relevant same-day market sessions close.

    The supervisor still checks the candidate's trade date and re-reads
    Mofid's current offline ticket, legal price band, cash and open orders.
    """
    current = _now_tehran(now)
    clock = current.timetz().replace(tzinfo=None)
    if current.weekday() in SAT_TO_WED:
        start = OFFLINE_ORDER_START
    elif current.weekday() == THURSDAY:
        start = THURSDAY_OFFLINE_ORDER_START
    else:
        return False
    return start <= clock <= OFFLINE_ORDER_END


def classify_instrument(name: str = "", metadata: str = "") -> str:
    """Classify only where public session rules are sufficiently specific."""
    raw_name = str(name).strip()
    text = (raw_name + " " + str(metadata)).casefold()
    # Listed option contracts use the Persian ض (call) / ط (put) ticker
    # prefixes and normally contain a numeric contract/underlying identifier.
    # Keep them out of every regular cash-market asset class.
    if raw_name.startswith(("ض", "ط")) and any(char.isdigit() for char in raw_name):
        return "option"
    if any(token in text for token in ("اختیار", "آپشن", "option")):
        return "option"
    if any(token in text for token in ("future", "آتی")):
        if any(token in text for token in ("طلا", "سکه", "نقره", "gold", "silver")):
            return "gold_silver_certificates"
        return "instrument_specific"
    if "گواهی سپرده" in text and any(
        token in text for token in ("طلا", "سکه", "نقره", "gold", "silver")
    ):
        return "gold_silver_certificates"
    if any(token in text for token in (
        "درآمد ثابت", "اخزا", "اراد", "مرابحه", "اوراق",
    )):
        return "fixed_income"
    if any(token in text for token in (
        "مستغلات", "املاک", "زمین و ساختمان", "پروژه", "صندوق در صندوق",
    )):
        return "extended_fund"
    if any(token in text for token in (
        "طلا", "سکه", "شمش", "نقره", "gold", "silver", "عیار",
    )):
        return "gold_silver"
    # Saffron instruments have a different session and are intentionally not
    # assigned the non-saffron agricultural warehouse-receipt calendar.
    if "زعفران" in text:
        return "instrument_specific"
    if any(token in text for token in (
        "گندم", "جو", "ذرت", "پسته", "کشمش", "محصولات کشاورزی",
    )):
        return "agriculture"
    if "بازار فیزیکی" in text and any(token in text for token in (
        "انرژی", "برق", "نفت", "گاز", "حامل",
    )):
        return "energy_physical"
    if any(token in text for token in (
        "صندوق انرژی", "بورس انرژی", "گواهی صرفه جویی انرژی",
        "گواهی ظرفیت", "قرارداد سلف موازی", "بازار مشتقه انرژی",
    )):
        return "energy_instruments"
    if any(token in text for token in (
        "سهام", "حق تقدم", "بورس", "فرابورس", "equity", "stock",
        "صندوق سهامی", "صندوق مختلط",
    )):
        return "equity"
    return "instrument_specific"


def market_state(
    instrument_class: str,
    now: datetime | None = None,
    *,
    closing_auction_eligible: bool = False,
) -> str:
    """Return PREOPEN, OPEN, CLOSING_AUCTION, CLOSED or INSTRUMENT_SPECIFIC.

    Set closing_auction_eligible only when the exact symbol is confirmed to
    belong to a market segment that runs TAL; auction windows are never treated
    as continuous-trading OPEN time.
    """
    schedule = SCHEDULES.get(instrument_class)
    if schedule is None:
        return "INSTRUMENT_SPECIFIC"
    current = _now_tehran(now)
    if current.weekday() not in schedule.weekdays:
        return "CLOSED"
    clock = current.timetz().replace(tzinfo=None)

    open_start = schedule.open_start
    close_time = schedule.close
    preopen_start = schedule.preopen_start

    if current.weekday() == THURSDAY:
        close_time = schedule.thursday_close or schedule.close
        if schedule.thursday_open_start is not None:
            open_start = schedule.thursday_open_start
            preopen_start = schedule.thursday_preopen_start

    if instrument_class == "equity" and current.date() >= EQUITY_EXTENDED_FROM:
        close_time = time(13, 0)

    if instrument_class == "equity" and closing_auction_eligible:
        if current.date() >= EQUITY_TAL_FROM:
            tal_start, tal_end = EQUITY_TAL_START, EQUITY_TAL_END
        else:
            tal_start, tal_end = EQUITY_TAL_OLD_START, EQUITY_TAL_OLD_END
        if tal_start <= clock < tal_end:
            return "CLOSING_AUCTION"

    if preopen_start and preopen_start <= clock < open_start:
        return "PREOPEN"
    if open_start <= clock <= close_time:
        return "OPEN"
    return "CLOSED"

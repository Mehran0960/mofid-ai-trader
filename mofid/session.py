"""Conservative Tehran-time gate for ordinary equity-session analysis.

This is only a clock/day guard. A live broker market-state signal is still
required because public holidays and exchange-specific interruptions vary.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
# Python weekday(): Monday=0 ... Sunday=6. Iranian equity sessions: Sat-Wed.
TRADING_WEEKDAYS = frozenset({5, 6, 0, 1, 2})
SESSION_START = time(9, 5)   # avoid the opening few minutes
SESSION_END = time(12, 25)   # stop new entries before the close


@dataclass(frozen=True)
class SessionCheck:
    local_time: datetime
    trading_weekday: bool
    inside_entry_window: bool
    broker_confirms_open: bool
    allowed: bool
    reason: str


def check_equity_entry_session(
    now: datetime | None = None,
    *,
    broker_market_open: bool = False,
) -> SessionCheck:
    """Return whether a new equity entry is allowed by the time gate.

    broker_market_open must be explicitly True. This function does not infer
    an exchange holiday calendar or treat a clock window as proof of liquidity.
    """
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = current.astimezone(TEHRAN)
    weekday_ok = local.weekday() in TRADING_WEEKDAYS
    time_ok = SESSION_START <= local.timetz().replace(tzinfo=None) < SESSION_END
    broker_ok = broker_market_open is True

    if not weekday_ok:
        reason = "NON_TRADING_WEEKDAY"
    elif not time_ok:
        reason = "OUTSIDE_ENTRY_WINDOW"
    elif not broker_ok:
        reason = "BROKER_MARKET_STATE_NOT_CONFIRMED"
    else:
        reason = "ENTRY_WINDOW_CONFIRMED"

    return SessionCheck(
        local_time=local,
        trading_weekday=weekday_ok,
        inside_entry_window=time_ok,
        broker_confirms_open=broker_ok,
        allowed=weekday_ok and time_ok and broker_ok,
        reason=reason,
    )

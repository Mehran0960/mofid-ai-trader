"""Time gate for read-only Mofid account snapshots."""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
SNAPSHOT_START = time(12, 5)
SNAPSHOT_END = time(12, 20)
TRADING_WEEKDAYS = frozenset({5, 6, 0, 1, 2})  # Saturday through Wednesday


def in_account_snapshot_window(now: datetime | None = None) -> bool:
    """Allow a read-only broker login only from 12:05 to 12:20 Tehran, Sat-Wed."""
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TEHRAN)
    else:
        current = current.astimezone(TEHRAN)
    local_time = current.timetz().replace(tzinfo=None)
    return current.weekday() in TRADING_WEEKDAYS and SNAPSHOT_START <= local_time <= SNAPSHOT_END

"""Time gate for read-only Mofid account snapshots."""
from __future__ import annotations

import os
from datetime import datetime, time
from zoneinfo import ZoneInfo

TEHRAN = ZoneInfo("Asia/Tehran")
SNAPSHOT_START = time(18, 10)
SNAPSHOT_END = time(23, 55)
TRADING_WEEKDAYS = frozenset({5, 6, 0, 1, 2})  # Saturday through Wednesday


def in_account_snapshot_window(now: datetime | None = None) -> bool:
    """Allow a read-only broker login after the final Tehran session, 18:10-23:55 Sat-Wed."""
    current = now or datetime.now(TEHRAN)
    if current.tzinfo is None:
        current = current.replace(tzinfo=TEHRAN)
    else:
        current = current.astimezone(TEHRAN)
    local_time = current.timetz().replace(tzinfo=None)
    return current.weekday() in TRADING_WEEKDAYS and SNAPSHOT_START <= local_time <= SNAPSHOT_END


def manual_readonly_preflight_enabled(
    event_name: str | None = None,
    override: str | None = None,
) -> bool:
    """Allow an explicitly flagged owner-triggered read-only preflight.

    A push is eligible only because the workflow separately restricts it to the
    trusted owner, main branch, and these exact workflow/schedule paths. This
    helper never enables order creation, amendment, cancellation, or broker writes.
    """
    event = os.environ.get("GITHUB_EVENT_NAME", "") if event_name is None else event_name
    flag = os.environ.get("MOFID_MANUAL_READONLY_PREFLIGHT", "") if override is None else override
    return str(event).strip() in {"workflow_dispatch", "push"} and str(flag).strip().casefold() in {
        "1", "true", "yes"
    }

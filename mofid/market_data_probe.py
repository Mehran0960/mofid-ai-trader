"""One-shot read-only connectivity check. Logs only aggregate provider metadata."""
from __future__ import annotations

import sys

from .market_data import MarketDataUnavailable, fetch_market_watch


def _numeric_values(rows, key):
    values = []
    for row in rows:
        try:
            values.append(int(row[key]))
        except (KeyError, TypeError, ValueError):
            continue
    return values


def main() -> int:
    try:
        snapshot = fetch_market_watch()
    except MarketDataUnavailable as exc:
        print("RESULT=MARKET_DATA_UNAVAILABLE")
        print(f"DETAIL={exc}")
        return 1
    except Exception as exc:
        print("RESULT=MARKET_DATA_ERROR")
        print(f"DETAIL={type(exc).__name__}")
        return 2

    rows = snapshot["rows"]
    field_names = sorted({key for row in rows[:20] for key in row.keys()})
    event_times = _numeric_values(rows, "hEven")
    event_dates = [value for value in _numeric_values(rows, "dEven") if value > 0]

    print("RESULT=MARKET_DATA_OK")
    print(f"ROW_COUNT={snapshot['row_count']}")
    print(f"FETCHED_AT_UTC={snapshot['fetched_at_utc']}")
    print(f"MAX_EVENT_TIME={max(event_times) if event_times else 'NOT_EXPOSED'}")
    print(f"NONZERO_EVENT_DATE_COUNT={len(event_dates)}")
    print(f"MAX_EVENT_DATE={max(event_dates) if event_dates else 'NOT_EXPOSED'}")
    print(f"FIELD_NAMES={','.join(field_names)}")
    print("FRESHNESS=UNVERIFIED_UNTIL_CURRENT_SESSION_DATE_IS_CONFIRMED")
    print("RAW_QUOTES_LOGGED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())

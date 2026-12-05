"""One-shot read-only connectivity check. Logs only aggregate provider metadata."""
from __future__ import annotations

import sys

from .market_data import MarketDataUnavailable, fetch_market_watch


def _max_numeric(rows, key):
    values = []
    for row in rows:
        try:
            values.append(int(row[key]))
        except (KeyError, TypeError, ValueError):
            continue
    return max(values) if values else None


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
    max_event_time = _max_numeric(rows, "hEven")
    max_event_date = _max_numeric(rows, "dEven")

    print("RESULT=MARKET_DATA_OK")
    print(f"ROW_COUNT={snapshot['row_count']}")
    print(f"FETCHED_AT_UTC={snapshot['fetched_at_utc']}")
    print(f"MAX_EVENT_TIME={max_event_time if max_event_time is not None else 'NOT_EXPOSED'}")
    print(f"MAX_EVENT_DATE={max_event_date if max_event_date is not None else 'NOT_EXPOSED'}")
    print(f"FIELD_NAMES={','.join(field_names)}")
    print("RAW_QUOTES_LOGGED=false")
    return 0


if __name__ == "__main__":
    sys.exit(main())

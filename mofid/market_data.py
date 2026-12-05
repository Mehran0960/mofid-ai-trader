"""Small, read-only client for the public TSETMC market-watch snapshot.

The endpoint is community-documented rather than an official broker trading API.
It is used for discovery/monitoring only and is never used to place orders.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


MARKET_WATCH_URL = "https://cdn.tsetmc.com/api/ClosingPrice/GetMarketWatch"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class MarketDataUnavailable(RuntimeError):
    """Raised when the public market-data source is unavailable or malformed."""


def fetch_market_watch(timeout: float = 20.0) -> dict:
    """Fetch one market-wide snapshot; never logs or persists raw rows."""
    if timeout <= 0 or timeout > 30:
        raise ValueError("timeout must be between 0 and 30 seconds")

    params: list[tuple[str, str]] = [
        ("market", "0"),
        ("industrialGroup", ""),
        *[(f"paperTypes[{i}]", str(i + 1)) for i in range(9)],
        ("showTraded", "false"),
        ("withBestLimits", "false"),
        ("hEven", "0"),
        ("RefID", "0"),
    ]
    url = f"{MARKET_WATCH_URL}?{urlencode(params)}"
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Referer": "https://www.tsetmc.com/",
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read(12_000_000)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise MarketDataUnavailable(
            f"market-data request failed ({type(exc).__name__})"
        ) from None

    if status != 200:
        raise MarketDataUnavailable(f"market-data HTTP status {status}")
    try:
        payload = json.loads(body.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MarketDataUnavailable("market-data source returned non-JSON content") from None

    if isinstance(payload, dict):
        rows = payload.get("marketwatch")
    else:
        rows = payload

    if not isinstance(rows, list) or not rows:
        raise MarketDataUnavailable("market-watch response contained no rows")
    if not all(isinstance(row, dict) for row in rows):
        raise MarketDataUnavailable("market-watch response had an unexpected row format")

    # Return metadata only. The caller must explicitly decide whether to retain
    # selected, non-sensitive quote fields in memory for analysis.
    return {
        "source": "TSETMC public market-watch endpoint",
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "row_count": len(rows),
        "rows": rows,
    }

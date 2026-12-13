#!/usr/bin/env python3
"""Read adjusted daily traded prices for the 12-fund benchmark from Fundai.

The API key is read only from FUNDAI_API_KEY. It is never printed or written
to output files. This command is a manual, read-only data import; it places no
orders and does not change any broker account.

Fundai's adjusted daily close prices reflect capital increases and cash
dividends. They are adjusted traded-price total-return proxies for listed
funds, not historical NAV observations.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://fundai.ir/api/data/v1"
USER_AGENT = "mofid-ai-trader-fund-benchmark/1.0"
STARTER_CREDITS = 100
DEFAULT_SYMBOLS = (
    "پاسارگاد",
    "عیار",
    "خوشه",
    "اطلس",
    "آگاس",
    "تمشک",
    "صنم",
    "فیروزه",
    "نقران",
    "سینرژی",
    "نهال",
    "عمارت دی",
)


class IngestError(RuntimeError):
    """Raised when Fundai data cannot be safely imported."""


def estimated_adjusted_price_credits(symbol_count: int, limit: int) -> int:
    if symbol_count < 1:
        raise ValueError("symbol_count must be positive")
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    # Fundai currently documents adjusted=true at 2 credits per 10 sessions.
    return symbol_count * math.ceil(limit / 10) * 2


def _request_json(
    url: str,
    api_key: str,
    *,
    timeout: float = 25.0,
    opener=None,
) -> tuple[dict[str, Any], dict[str, str]]:
    if opener is None:
        opener = urlopen
    request = Request(
        url,
        headers={
            "Authorization": "Bearer " + api_key,
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="GET",
    )
    try:
        with opener(request, timeout=timeout) as response:
            payload = json.loads(response.read(8_000_000).decode("utf-8-sig"))
            headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
    except HTTPError as exc:
        # Never include the request headers or secret in an exception message.
        raise IngestError("Fundai HTTP error " + str(exc.code)) from None
    except (URLError, TimeoutError, OSError) as exc:
        raise IngestError("Fundai network error: " + type(exc).__name__) from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise IngestError("Fundai returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise IngestError("Fundai response root is not an object")
    if "detail" in payload:
        raise IngestError("Fundai rejected the request: " + str(payload.get("detail"))[:180])
    return payload, headers


def read_account_credits(api_key: str, *, opener=None) -> int:
    payload, _ = _request_json(BASE_URL + "/me/", api_key, opener=opener)
    data = payload.get("data")
    if not isinstance(data, dict):
        raise IngestError("Fundai /me response did not contain account data")
    try:
        credits = int(data["credits"])
    except (KeyError, TypeError, ValueError):
        raise IngestError("Fundai /me response did not contain a valid credit balance") from None
    if credits < 0:
        raise IngestError("Fundai returned a negative credit balance")
    return credits


def parse_adjusted_price_rows(payload: dict[str, Any], symbol: str) -> dict[str, float]:
    rows = payload.get("data")
    if not isinstance(rows, list):
        raise IngestError("Fundai price response for " + symbol + " has no data list")
    result: dict[str, float] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise IngestError("Fundai returned a non-object price row for " + symbol)
        raw_date = str(row.get("date", "")).strip()
        try:
            day = date.fromisoformat(raw_date).isoformat()
        except ValueError:
            raise IngestError("Fundai returned an invalid date for " + symbol) from None
        try:
            close = float(row.get("close_rial"))
        except (TypeError, ValueError):
            raise IngestError("Fundai returned a missing or invalid close price for " + symbol) from None
        if not math.isfinite(close) or close <= 0:
            raise IngestError("Fundai returned a non-positive close price for " + symbol)
        if day in result:
            raise IngestError("Fundai returned a duplicate date for " + symbol + ": " + day)
        result[day] = close
    if not result:
        raise IngestError("Fundai returned no daily prices for " + symbol)
    return dict(sorted(result.items()))


def fetch_symbol_prices(
    symbol: str,
    api_key: str,
    *,
    limit: int,
    start_date: str | None = None,
    end_date: str | None = None,
    opener=None,
) -> tuple[dict[str, float], int]:
    if not symbol.strip():
        raise ValueError("symbol must not be blank")
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    params: dict[str, str] = {"adjusted": "true", "limit": str(limit)}
    if start_date:
        params["from"] = date.fromisoformat(start_date).isoformat()
    if end_date:
        params["to"] = date.fromisoformat(end_date).isoformat()
    if start_date and end_date and date.fromisoformat(start_date) > date.fromisoformat(end_date):
        raise ValueError("from date must be on or before to date")
    url = (
        BASE_URL
        + "/companies/"
        + quote(symbol, safe="")
        + "/prices/?"
        + urlencode(params)
    )
    payload, headers = _request_json(url, api_key, opener=opener)
    rows = parse_adjusted_price_rows(payload, symbol)
    charged = headers.get("x-credits-charged")
    try:
        credits_charged = int(charged) if charged is not None else estimated_adjusted_price_credits(1, len(rows))
    except ValueError:
        raise IngestError("Fundai returned an invalid X-Credits-Charged header") from None
    if credits_charged < 0:
        raise IngestError("Fundai returned a negative credit charge")
    # The requested limit is the safety budget. Never silently accept a longer series.
    if len(rows) > limit:
        raise IngestError("Fundai returned more rows than the requested limit for " + symbol)
    return rows, credits_charged


def fetch_benchmark_prices(
    symbols: tuple[str, ...] | list[str],
    api_key: str,
    *,
    limit: int,
    min_common_days: int,
    start_date: str | None = None,
    end_date: str | None = None,
    confirm_credit_spend: bool = False,
    opener=None,
) -> tuple[dict[str, dict[str, float]], dict[str, Any]]:
    if len(set(symbols)) != len(symbols):
        raise ValueError("symbols must be unique")
    if not symbols:
        raise ValueError("at least one symbol is required")
    if min_common_days < 1 or min_common_days > limit:
        raise ValueError("min_common_days must be between 1 and limit")

    estimated = estimated_adjusted_price_credits(len(symbols), limit)
    if estimated > STARTER_CREDITS and not confirm_credit_spend:
        raise IngestError(
            f"Estimated worst-case cost is {estimated} credits for {len(symbols)} funds "
            f"and {limit} rows each; this exceeds the {STARTER_CREDITS}-credit starter grant. "
            "No price requests were sent. Set --confirm-credit-spend only after checking your balance."
        )

    account_credits = read_account_credits(api_key, opener=opener)
    if account_credits < estimated:
        raise IngestError(
            f"Insufficient Fundai balance: {account_credits} credits available, "
            f"up to {estimated} required. No price requests were sent."
        )

    all_prices: dict[str, dict[str, float]] = {}
    charges: dict[str, int] = {}
    for symbol in symbols:
        prices, spent = fetch_symbol_prices(
            symbol,
            api_key,
            limit=limit,
            start_date=start_date,
            end_date=end_date,
            opener=opener,
        )
        all_prices[symbol] = prices
        charges[symbol] = spent

    common_dates = sorted(set.intersection(*(set(rows) for rows in all_prices.values())))
    if len(common_dates) < min_common_days:
        raise IngestError(
            f"Only {len(common_dates)} common trading dates across all funds; "
            f"{min_common_days} required. Raw rows have not been written."
        )
    manifest = {
        "schema_version": 1,
        "source": "Fundai API /companies/{symbol}/prices/?adjusted=true",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "symbols": list(symbols),
        "requested_limit_per_symbol": limit,
        "minimum_common_days_required": min_common_days,
        "adjustment_basis": "Fundai documents adjusted=true as adjustment for capital increases and cash dividends.",
        "price_field": "close_rial",
        "currency": "IRR",
        "series_type": "ADJUSTED_TRADED_CLOSE_PRICE_NOT_HISTORICAL_NAV",
        "common_dates": len(common_dates),
        "common_start_date": common_dates[0],
        "common_end_date": common_dates[-1],
        "rows_per_symbol": {symbol: len(rows) for symbol, rows in all_prices.items()},
        "credits_charged_by_symbol": charges,
        "total_credits_charged": sum(charges.values()),
        "estimated_worst_case_credits": estimated,
        "account_credits_before_prices": account_credits,
        "live_orders_enabled": False,
        "execution_authorized": False,
    }
    return all_prices, manifest


def write_outputs(
    prices: dict[str, dict[str, float]],
    manifest: dict[str, Any],
    csv_path: str | Path,
    manifest_path: str | Path,
) -> None:
    csv_file = Path(csv_path)
    manifest_file = Path(manifest_path)
    csv_file.parent.mkdir(parents=True, exist_ok=True)
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    with csv_file.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", "symbol", "adjusted_total_return_per_unit"])
        for symbol in sorted(prices):
            for day, close in sorted(prices[symbol].items()):
                writer.writerow([day, symbol, format(close, ".10g")])
    manifest_file.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=10, help="daily observations per fund; 10 is a low-cost smoke test")
    parser.add_argument("--min-common-days", type=int, default=1)
    parser.add_argument("--from-date", default=None, help="optional first date YYYY-MM-DD")
    parser.add_argument("--to-date", default=None, help="optional last date YYYY-MM-DD")
    parser.add_argument("--confirm-credit-spend", action="store_true", help="explicitly allow a worst-case request budget above the 100-credit starter grant")
    parser.add_argument("--output", default="data/benchmarks/iran_fund_adjusted_prices_daily.csv")
    parser.add_argument("--manifest", default="data/benchmarks/iran-fund-prices-manifest.json")
    args = parser.parse_args()

    api_key = os.environ.get("FUNDAI_API_KEY", "").strip()
    if not api_key:
        print(json.dumps({"result": "MISSING_FUNDAI_API_KEY", "expected_secret": "FUNDAI_API_KEY"}))
        return 2

    try:
        prices, manifest = fetch_benchmark_prices(
            DEFAULT_SYMBOLS,
            api_key,
            limit=args.limit,
            min_common_days=args.min_common_days,
            start_date=args.from_date,
            end_date=args.to_date,
            confirm_credit_spend=args.confirm_credit_spend,
        )
        write_outputs(prices, manifest, args.output, args.manifest)
    except (IngestError, ValueError) as exc:
        # Deliberately do not include request headers, key material or raw response bodies.
        print(json.dumps({"result": "FUNDAI_PRICE_IMPORT_BLOCKED", "reason": str(exc)}))
        return 1

    print(json.dumps({
        "result": "FUNDAI_PRICE_IMPORT_COMPLETE",
        "symbols": len(prices),
        "common_dates": manifest["common_dates"],
        "from": manifest["common_start_date"],
        "to": manifest["common_end_date"],
        "credits_charged": manifest["total_credits_charged"],
        "csv": args.output,
        "manifest": args.manifest,
        "live_orders_enabled": False,
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

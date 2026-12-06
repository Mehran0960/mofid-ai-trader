"""Historical, multi-horizon research using public TSETMC market data.

The workflow evaluates intraday tick-derived bars separately from adjusted
daily OHLC history. It reports full-sample and chronological hold-out results,
but never sends broker orders. Current-universe selection can introduce
survivorship bias, so results remain research evidence rather than a live claim.
"""
from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Mapping
from zoneinfo import ZoneInfo

from .backtest import BacktestConfig, BacktestResult, run_backtest
from .daily_history import fetch_daily_history
from .market_data import fetch_market_watch
from .paper_session_report import fetch_json, fetch_tick_bars

TEHRAN = ZoneInfo("Asia/Tehran")
MAX_SYMBOLS = 8
INTRADAY_CALENDAR_DAYS = 28
MIN_BARS_PER_SYMBOL_DAY = 90
MIN_SYMBOLS_PER_SESSION = 5
TICK_WORKERS = 3
DAILY_WORKERS = 4
DAILY_MIN_HISTORY_BARS = 120
MIN_OOS_SESSIONS_FOR_INTRADAY = 5
MIN_OOS_SESSIONS_FOR_MONTH = 60
MIN_OOS_TRADES_FOR_CLAIM = 10


def _number(value: object) -> float:
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return 0.0


def last_market_dates(last_date: int, calendar_days: int) -> list[int]:
    """Return recent TSE trading weekdays; holidays are filtered by empty data."""
    text = str(int(last_date))
    anchor = datetime(int(text[:4]), int(text[4:6]), int(text[6:8])).date()
    dates: list[int] = []
    for offset in range(calendar_days):
        day = anchor - timedelta(days=offset)
        if day.weekday() not in (3, 4):  # Thursday and Friday
            dates.append(int(day.strftime("%Y%m%d")))
    return dates


def select_liquid_universe(
    rows: object,
    *,
    fallback_date: int | None = None,
) -> tuple[int | None, list[dict]]:
    """Normalise Worker snapshots or raw TSETMC market-watch rows.

    Raw market-watch rows are used only to discover instrument codes and rank
    the current liquid universe. Their prices and event timestamps are never
    passed to the backtest; all performance inputs come from dated history.
    """
    if not isinstance(rows, list) or not rows:
        return None, []

    dated: list[tuple[int, dict]] = []
    undated: list[dict] = []
    for source in rows:
        if not isinstance(source, dict):
            continue
        code = str(source.get("ins_code") or source.get("insCode") or "").strip()
        symbol = str(source.get("symbol") or source.get("lVal18AFC") or source.get("lva") or "").strip()
        if not code.isdigit() or not symbol:
            continue

        value = _number(source.get("traded_value") or source.get("qTotCap"))
        volume = _number(source.get("traded_volume") or source.get("qTotTran5J"))
        last = _number(source.get("last_price") or source.get("pDrCotVal") or source.get("pClosing"))
        if value <= 0 and volume > 0 and last > 0:
            value = volume * last
        if value < 0:
            continue

        row = dict(source)
        row["ins_code"] = code
        row["symbol"] = symbol
        row["traded_value"] = value
        try:
            trade_date = int(source.get("trade_date") or source.get("dEven") or 0)
        except (TypeError, ValueError):
            trade_date = 0

        if trade_date >= 20100101:
            dated.append((trade_date, row))
        else:
            undated.append(row)

    if dated:
        latest_date = max(item[0] for item in dated)
        candidates = [row for day, row in dated if day == latest_date]
    elif undated and fallback_date is not None:
        latest_date = int(fallback_date)
        candidates = undated
    else:
        return None, []

    by_code: dict[str, dict] = {}
    for row in candidates:
        code = row["ins_code"]
        previous = by_code.get(code)
        if previous is None or _number(row.get("traded_value")) > _number(previous.get("traded_value")):
            by_code[code] = row

    selected = sorted(
        by_code.values(),
        key=lambda row: (-_number(row.get("traded_value")), str(row.get("symbol") or "")),
    )[:MAX_SYMBOLS]
    return latest_date, selected


def make_config(
    starting_cash: int,
    *,
    max_holding_bars: int,
    flatten_at_session_end: bool,
    carry_lookback: bool,
    signal_every: int,
    signal_lookback: int,
    entry_start_timestamp_ms: int | None = None,
) -> BacktestConfig:
    return BacktestConfig(
        starting_cash_rial=float(starting_cash),
        risk_per_trade_pct=0.01,
        max_daily_loss_pct=0.015,
        max_total_drawdown_pct=0.20,
        max_single_position_pct=0.52,
        max_gross_exposure_pct=0.52,
        max_open_positions=1,
        max_orders_per_day=1,
        max_holding_bars=max_holding_bars,
        signal_every_n_bars=signal_every,
        signal_lookback_bars=signal_lookback,
        max_entry_gap_atr=0.5,
        min_net_edge_pct=0.005,
        min_online_buy_order_value_rial=5_000_000,
        flatten_at_session_end=flatten_at_session_end,
        carry_signal_lookback_across_sessions=carry_lookback,
        entry_start_timestamp_ms=entry_start_timestamp_ms,
    )


def metrics_line(label: str, result: BacktestResult) -> str:
    profit_factor = (
        f"{result.profit_factor:.2f}"
        if result.profit_factor is not None
        else "undefined"
    )
    average_hold = (
        sum(trade.bars_held for trade in result.trades) / len(result.trades)
        if result.trades else 0.0
    )
    return (
        f"{label}: trades={result.trade_count}, "
        f"net_return={result.total_return_pct:.2f}%, "
        f"win_rate={result.win_rate_pct:.1f}%, "
        f"profit_factor={profit_factor}, "
        f"max_drawdown={result.max_drawdown_pct:.2f}%, "
        f"avg_hold_bars={average_hold:.1f}"
    )


def write_summary(lines: list[str]) -> None:
    print("\n".join(lines))
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with open(summary_path, "a", encoding="utf-8") as handle:
                handle.write("\n".join(lines) + "\n")
        except OSError:
            print("SUMMARY_WRITE=FAILED")


def main() -> int:
    starting_cash = int(os.environ.get("PAPER_STARTING_CASH_RIAL", "100000000"))
    if starting_cash <= 0:
        print("RESULT=INVALID_VIRTUAL_CAPITAL")
        return 2

    try:
        latest_payload = fetch_json("/latest?limit=500")
        context_payload = fetch_json("/context-history?limit=2500")
    except Exception as exc:
        print("RESULT=MARKET_MONITOR_UNAVAILABLE")
        print(f"ERROR_TYPE={type(exc).__name__}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    now_date = int(datetime.now(TEHRAN).strftime("%Y%m%d"))
    latest_date, selected = select_liquid_universe(latest_payload.get("rows"))
    universe_source = "CLOUDFLARE_FRESH_MARKET_MONITOR"

    age = None
    if latest_date is not None:
        age = (
            datetime.strptime(str(now_date), "%Y%m%d").date()
            - datetime.strptime(str(latest_date), "%Y%m%d").date()
        ).days

    if latest_date is None or not selected or age is None or age > 10:
        # The monitor intentionally stores only fresh in-session quotes, so its
        # D1 table may be empty before the first session. Use public MarketWatch
        # only to identify/rank instrument codes; the actual backtest uses
        # historical tick and daily-history endpoints, never these quote values.
        try:
            raw_snapshot = fetch_market_watch()
            latest_date, selected = select_liquid_universe(
                raw_snapshot.get("rows"),
                fallback_date=now_date,
            )
            universe_source = "TSETMC_MARKET_WATCH_UNIVERSE_ONLY"
        except Exception as exc:
            print("RESULT=HISTORICAL_UNIVERSE_UNAVAILABLE")
            print(f"ERROR_TYPE={type(exc).__name__}")
            print("LIVE_ORDERS_ENABLED=false")
            return 0

    if latest_date is None or len(selected) < MIN_SYMBOLS_PER_SESSION:
        print("RESULT=INSUFFICIENT_HISTORICAL_UNIVERSE")
        print(f"SYMBOLS_FOUND={len(selected)}")
        print("LIVE_ORDERS_ENABLED=false")
        return 0

    context_rows = context_payload.get("rows")
    context_by_timestamp: dict[int, Mapping[str, object]] = {}
    if isinstance(context_rows, list):
        for row in context_rows:
            if isinstance(row, dict) and row.get("snapshot_slot_ms") is not None:
                try:
                    context_by_timestamp[int(row["snapshot_slot_ms"])] = row
                except (TypeError, ValueError):
                    continue

    lines = [
        "# Mofid multi-horizon historical research",
        f"- Latest market session in source: **{latest_date}**",
        f"- Current liquid universe: **{len(selected)} symbols**",
        f"- Universe source: **{universe_source}** (fallback MarketWatch is used only for symbol selection)",
        f"- Virtual starting capital: **{starting_cash:,} IRR** (not broker balance)",
        "- Entry policy: one open position, one new entry per session, 1% risk budget",
        "- Risk gates: 1.5% daily loss, 20% peak-to-trough drawdown, 52% exposure cap",
        "- Costs: modeled two-sided fees and 15 bps slippage each side",
        "- Live orders: **disabled**",
        "- Important: scores rank qualified signals; they are not profit probabilities",
        "- Important: current-universe history may contain survivorship bias",
        "",
    ]

    # Recent one-minute research: hourly and same-session holding windows.
    trade_dates = last_market_dates(latest_date, INTRADAY_CALENDAR_DAYS)
    tick_tasks = [(item, day) for item in selected for day in trade_dates]
    tick_histories: dict[str, list] = {}
    session_symbols: dict[int, set[str]] = {}
    tick_failures = 0
    tick_empty_or_thin = 0

    with ThreadPoolExecutor(max_workers=TICK_WORKERS) as pool:
        futures = [
            pool.submit(fetch_tick_bars, item, day)
            for item, day in tick_tasks
        ]
        for future in as_completed(futures):
            try:
                key, day, bars, failed = future.result()
            except Exception:
                tick_failures += 1
                continue
            if failed:
                tick_failures += 1
                continue
            if len(bars) < MIN_BARS_PER_SYMBOL_DAY:
                tick_empty_or_thin += 1
                continue
            tick_histories.setdefault(key, []).extend(bars)
            session_symbols.setdefault(day, set()).add(key)

    eligible_tick_dates = {
        day for day, symbols in session_symbols.items()
        if len(symbols) >= MIN_SYMBOLS_PER_SESSION
    }
    tick_histories = {
        symbol: [bar for bar in bars if bar.trade_date in eligible_tick_dates]
        for symbol, bars in tick_histories.items()
    }
    tick_histories = {
        symbol: bars for symbol, bars in tick_histories.items()
        if bars
    }
    lines.extend([
        "## Intraday tick-history tests",
        f"- Requested tick histories: {len(tick_tasks)}",
        f"- Failed requests: {tick_failures}",
        f"- Empty/thin histories: {tick_empty_or_thin}",
        f"- Eligible market sessions: {len(eligible_tick_dates)}",
        f"- Symbols with valid bars: {len(tick_histories)}",
    ])

    eligible_tick_dates_sorted = sorted(eligible_tick_dates)
    intraday_oos_start_ms = None
    intraday_oos_sessions = 0
    if len(tick_histories) >= MIN_SYMBOLS_PER_SESSION and len(eligible_tick_dates_sorted) >= 10:
        intraday_split_index = int(len(eligible_tick_dates_sorted) * 0.70)
        intraday_oos_dates = eligible_tick_dates_sorted[intraday_split_index:]
        intraday_oos_sessions = len(intraday_oos_dates)
        intraday_oos_start_ms = min(
            bar.timestamp_ms
            for bars in tick_histories.values()
            for bar in bars
            if bar.trade_date == intraday_oos_dates[0]
        )
        lines.append(f"- Intraday chronological hold-out starts: **{intraday_oos_dates[0]}**")
        lines.append(f"- Intraday hold-out sessions: **{intraday_oos_sessions}**")

        for label, holding, flatten in (
            ("Hourly / 60 one-minute bars", 60, True),
            ("Same-session / up to 210 one-minute bars", 210, True),
        ):
            config = make_config(
                starting_cash,
                max_holding_bars=holding,
                flatten_at_session_end=flatten,
                carry_lookback=False,
                signal_every=3,
                signal_lookback=120,
            )
            full_result = run_backtest(
                tick_histories,
                config,
                market_context_by_timestamp=context_by_timestamp or None,
            )
            holdout_result = run_backtest(
                tick_histories,
                replace(config, entry_start_timestamp_ms=intraday_oos_start_ms),
                market_context_by_timestamp=context_by_timestamp or None,
            )
            lines.append("- " + metrics_line(label + " full sample", full_result))
            lines.append("- " + metrics_line(label + " hold-out", holdout_result))
            if (
                intraday_oos_sessions < MIN_OOS_SESSIONS_FOR_INTRADAY
                or holdout_result.trade_count < MIN_OOS_TRADES_FOR_CLAIM
            ):
                lines.append(
                    f"- {label} validation: **insufficient hold-out sample "
                    f"({holdout_result.trade_count} trades / {intraday_oos_sessions} sessions)**"
                )
            else:
                lines.append(
                    f"- {label} validation: **hold-out sample available; "
                    "still requires positive net expectancy and stable drawdown**"
                )
    else:
        lines.append("- Intraday result: **insufficient tick-history cross-section or chronological hold-out sessions**")

    # Daily OHLC research: one, five and twenty trading-session holding horizons.
    daily_histories: dict[str, list] = {}
    daily_failures = 0
    with ThreadPoolExecutor(max_workers=DAILY_WORKERS) as pool:
        futures = [
            pool.submit(fetch_daily_history, item)
            for item in selected
        ]
        for future in as_completed(futures):
            try:
                key, bars, failed = future.result()
            except Exception:
                daily_failures += 1
                continue
            if failed:
                daily_failures += 1
                continue
            if len(bars) >= DAILY_MIN_HISTORY_BARS:
                daily_histories[key] = bars

    daily_symbols_by_date: dict[int, set[str]] = {}
    for symbol, bars in daily_histories.items():
        for bar in bars:
            daily_symbols_by_date.setdefault(bar.trade_date, set()).add(symbol)
    eligible_daily_dates = {
        day for day, symbols in daily_symbols_by_date.items()
        if len(symbols) >= MIN_SYMBOLS_PER_SESSION
    }
    daily_histories = {
        symbol: [bar for bar in bars if bar.trade_date in eligible_daily_dates]
        for symbol, bars in daily_histories.items()
    }
    daily_histories = {
        symbol: bars for symbol, bars in daily_histories.items()
        if len(bars) >= DAILY_MIN_HISTORY_BARS
    }
    daily_dates = sorted({
        bar.trade_date
        for bars in daily_histories.values()
        for bar in bars
    })

    lines.extend([
        "",
        "## Daily OHLC swing tests",
        f"- Daily-history request failures: {daily_failures}",
        f"- Symbols with at least {DAILY_MIN_HISTORY_BARS} bars: {len(daily_histories)}",
        f"- Cross-section sessions: {len(daily_dates)}",
    ])

    if len(daily_histories) >= MIN_SYMBOLS_PER_SESSION and len(daily_dates) >= DAILY_MIN_HISTORY_BARS:
        split_index = int(len(daily_dates) * 0.70)
        oos_start_date = daily_dates[split_index]
        oos_start_ms = min(
            bar.timestamp_ms
            for bars in daily_histories.values()
            for bar in bars
            if bar.trade_date == oos_start_date
        )
        oos_sessions = len(daily_dates) - split_index
        lines.append(f"- Chronological hold-out starts: **{oos_start_date}**")
        lines.append(f"- Hold-out sessions: **{oos_sessions}**")

        for label, holding, minimum_oos_sessions in (
            ("Daily / 1 session", 1, 20),
            ("Weekly / 5 sessions", 5, 30),
            ("Monthly / 20 sessions", 20, MIN_OOS_SESSIONS_FOR_MONTH),
        ):
            config = make_config(
                starting_cash,
                max_holding_bars=holding,
                flatten_at_session_end=False,
                carry_lookback=True,
                signal_every=1,
                signal_lookback=120,
            )
            full_result = run_backtest(daily_histories, config)
            holdout_result = run_backtest(
                daily_histories,
                replace(config, entry_start_timestamp_ms=oos_start_ms),
            )
            lines.append("- " + metrics_line(label + " full sample", full_result))
            lines.append("- " + metrics_line(label + " hold-out", holdout_result))

            # A chronological split with too few sessions or closed trades is
            # shown diagnostically but is not accepted as proof of an edge.
            if oos_sessions < minimum_oos_sessions:
                lines.append(
                    f"- {label} validation: **hold-out too short "
                    f"({oos_sessions}/{minimum_oos_sessions} sessions)**"
                )
            elif len(holdout_result.trades) < MIN_OOS_TRADES_FOR_CLAIM:
                lines.append(
                    f"- {label} validation: **insufficient closed hold-out trades "
                    f"({len(holdout_result.trades)}/{MIN_OOS_TRADES_FOR_CLAIM})**"
                )
            else:
                lines.append(
                    f"- {label} validation: **minimum hold-out sample available; "
                    "positive net expectancy and stable drawdown still required**"
                )
    else:
        lines.append(
            "- Daily/week/month result: **insufficient adjusted daily history or "
            "cross-section; no performance claim generated**"
        )

    lines.extend([
        "",
        "## Interpretation",
        "- All returns are historical simulations after modeled fees and slippage, not forecasts.",
        "- Daily OHLC uses conservative stop-first handling when both stop and target are touched.",
        "- Overnight stop/target gaps are filled at the observed session open.",
        "- The daily history is adjusted using TSETMC's previous-close reference where available; issuer-level corporate-action checks are still required.",
        "- Current liquid-symbol selection can create survivorship bias; results are not a full-market portfolio backtest.",
        "- No threshold tuning or live order execution is performed by this research workflow.",
        "",
        "PRIVATE_ACCOUNT_DATA_USED=false",
        "LIVE_ORDERS_ENABLED=false",
        "RESULT=HISTORICAL_RESEARCH_COMPLETE",
    ])
    write_summary(lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())

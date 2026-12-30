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
from .broker_market_feed import BrokerMarketFeedError, fetch_broker_universe
from .market_data import fetch_market_watch
from .paper_session_report import fetch_json, fetch_tick_bars
from .strategy import STRATEGY_NAMES
from .market_sessions import classify_instrument

TEHRAN = ZoneInfo("Asia/Tehran")
MAX_SYMBOLS = 50
MAX_TICK_SYMBOLS = 8
DAILY_CLASS_LIMITS = {
    "equity": 20,
    "fixed_income": 10,
    "gold_silver": 10,
    "agriculture": 5,
    "instrument_specific": 5,
}
INTRADAY_CLASS_LIMITS = {
    "equity": 2,
    "fixed_income": 2,
    "gold_silver": 2,
    "agriculture": 1,
    "instrument_specific": 1,
}
INTRADAY_CALENDAR_DAYS = 28
MIN_BARS_PER_SYMBOL_DAY = 90
MIN_SYMBOLS_PER_SESSION = 5
TICK_WORKERS = 3
DAILY_WORKERS = 4
DAILY_MIN_HISTORY_BARS = 120
MIN_OOS_SESSIONS_FOR_INTRADAY = 5
MIN_OOS_SESSIONS_FOR_MONTH = 60
MIN_OOS_TRADES_FOR_CLAIM = 10


# Shorter horizons are preferred only when every statistical gate is already
# passed. This is a ranking prior, never a relaxation of sample/edge/drawdown.
HORIZON_PREFERENCE = {
    "Hourly / 60 one-minute bars": 1.35,
    "Same-session / up to 210 one-minute bars": 1.25,
    "Daily / 1 session": 1.15,
    "Weekly / 5 sessions": 1.00,
    "Monthly / 20 sessions": 0.90,
}


def horizon_preference_multiplier(label: str) -> float:
    """Mildly prefer short holding periods after all validation gates pass."""
    return HORIZON_PREFERENCE.get(str(label), 1.0)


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


def _rotation_window(rows: list[dict], cap: int, rotation_slot: int) -> list[dict]:
    """Take a deterministic, non-repeating window from one ranked asset class."""
    if cap <= 0 or not rows:
        return []
    if len(rows) <= cap:
        return list(rows)
    start = (rotation_slot * cap) % len(rows)
    return [rows[(start + offset) % len(rows)] for offset in range(cap)]


def select_class_balanced_universe(
    rows: list[dict],
    *,
    max_symbols: int,
    class_limits: Mapping[str, int],
    rotation_slot: int = 0,
) -> list[dict]:
    """Select a liquid, rotating sample without allowing one asset class to dominate."""
    if max_symbols < 1:
        raise ValueError("max_symbols must be positive")
    if not isinstance(rotation_slot, int) or rotation_slot < 0:
        raise ValueError("rotation_slot must be a non-negative integer")
    if any(not isinstance(value, int) or value < 0 for value in class_limits.values()):
        raise ValueError("class limits must be non-negative integers")
    if sum(class_limits.values()) > max_symbols:
        raise ValueError("class limits cannot exceed max_symbols")

    ranked = sorted(
        (dict(row) for row in rows if isinstance(row, Mapping)),
        key=lambda row: (
            -_number(row.get("traded_value")),
            str(row.get("symbol") or ""),
            str(row.get("ins_code") or ""),
        ),
    )
    by_class: dict[str, list[dict]] = {}
    for row in ranked:
        market_class = str(row.get("market_class") or "").strip()
        if market_class not in class_limits:
            market_class = classify_instrument(
                str(row.get("symbol") or row.get("name") or ""),
                " ".join(str(row.get(key) or "") for key in ("metadata", "description", "lvc", "lVal18AFC")),
            )
        row["market_class"] = market_class
        by_class.setdefault(market_class, []).append(row)

    selected: list[dict] = []
    selected_codes: set[str] = set()
    for market_class, cap in class_limits.items():
        window = _rotation_window(by_class.get(market_class, []), cap, rotation_slot)
        for row in window:
            identity = str(row.get("ins_code") or row.get("symbol") or "")
            if identity and identity not in selected_codes and len(selected) < max_symbols:
                selected.append(row)
                selected_codes.add(identity)

    if len(selected) < max_symbols:
        for row in ranked:
            identity = str(row.get("ins_code") or row.get("symbol") or "")
            if identity and identity not in selected_codes:
                selected.append(row)
                selected_codes.add(identity)
                if len(selected) >= max_symbols:
                    break

    selected.sort(
        key=lambda row: (
            -_number(row.get("traded_value")),
            str(row.get("symbol") or ""),
            str(row.get("ins_code") or ""),
        )
    )
    return selected[:max_symbols]


def asset_class_counts(rows: list[dict]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        market_class = str(row.get("market_class") or "instrument_specific")
        counts[market_class] = counts.get(market_class, 0) + 1
    return dict(sorted(counts.items()))


def select_liquid_universe(
    rows: object,
    *,
    fallback_date: int | None = None,
    max_symbols: int = MAX_SYMBOLS,
    class_limits: Mapping[str, int] | None = None,
    rotation_slot: int = 0,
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
        is_valid_isin = len(code) == 12 and code[:2].isalpha() and code.isalnum()
        if not (code.isdigit() or is_valid_isin) or not symbol:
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
        existing_class = str(source.get("market_class") or "").strip()
        row["market_class"] = existing_class or classify_instrument(
            symbol,
            " ".join(str(source.get(key) or "") for key in ("metadata", "description", "lvc", "lVal18AFC")),
        )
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

    if max_symbols < 1:
        raise ValueError("max_symbols must be positive")
    ranked = sorted(
        by_code.values(),
        key=lambda row: (-_number(row.get("traded_value")), str(row.get("symbol") or "")),
    )
    if class_limits is not None:
        selected = select_class_balanced_universe(
            ranked,
            max_symbols=max_symbols,
            class_limits=class_limits,
            rotation_slot=rotation_slot,
        )
    else:
        selected = ranked[:max_symbols]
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
    entry_end_timestamp_ms: int | None = None,
    signal_strategy: str = "trend_confluence",
) -> BacktestConfig:
    return BacktestConfig(
        starting_cash_rial=float(starting_cash),
        risk_per_trade_pct=0.005,
        max_daily_loss_pct=0.015,
        max_total_drawdown_pct=0.20,
        max_single_position_pct=0.35,
        max_gross_exposure_pct=0.70,
        max_open_positions=2,
        max_orders_per_day=2,
        max_holding_bars=max_holding_bars,
        signal_every_n_bars=signal_every,
        signal_lookback_bars=signal_lookback,
        signal_strategy=signal_strategy,
        max_entry_gap_atr=0.5,
        min_net_edge_pct=0.005,
        min_online_buy_order_value_rial=5_000_000,
        flatten_at_session_end=flatten_at_session_end,
        carry_signal_lookback_across_sessions=carry_lookback,
        entry_start_timestamp_ms=entry_start_timestamp_ms,
        entry_end_timestamp_ms=entry_end_timestamp_ms,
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
    rotation_slot = int(datetime.now(TEHRAN).timestamp() // (7 * 86400))
    latest_date, selected = select_liquid_universe(
        latest_payload.get("rows"),
        max_symbols=MAX_SYMBOLS,
        class_limits=DAILY_CLASS_LIMITS,
        rotation_slot=rotation_slot,
    )
    universe_source = "CLOUDFLARE_FRESH_MARKET_MONITOR"

    age = None
    if latest_date is not None:
        age = (
            datetime.strptime(str(now_date), "%Y%m%d").date()
            - datetime.strptime(str(latest_date), "%Y%m%d").date()
        ).days

    if latest_date is None or not selected or age is None or age > 10:
        # First use the persisted Mofid-session crosswalk. Its prices are used
        # only to discover current ISIN/TSETMC IDs; all backtest bars still come
        # from dated TSETMC tick and daily-history sources.
        broker_universe_used = False
        try:
            broker_payload = fetch_broker_universe(now_date)
            broker_date, broker_selected = select_liquid_universe(
                broker_payload.get("rows"),
                max_symbols=MAX_SYMBOLS,
                class_limits=DAILY_CLASS_LIMITS,
                rotation_slot=rotation_slot,
            )
            if broker_date == now_date and len(broker_selected) >= MIN_SYMBOLS_PER_SESSION:
                latest_date, selected = broker_date, broker_selected
                universe_source = "MOFID_BROKER_SESSION_QUOTES_EXACT_CROSSWALK"
                broker_universe_used = True
        except (BrokerMarketFeedError, ValueError):
            broker_universe_used = False

        if not broker_universe_used:
            # Final fallback: raw public MarketWatch for symbol discovery only.
            try:
                raw_snapshot = fetch_market_watch()
                latest_date, selected = select_liquid_universe(
                    raw_snapshot.get("rows"),
                    fallback_date=now_date,
                    max_symbols=MAX_SYMBOLS,
                    class_limits=DAILY_CLASS_LIMITS,
                    rotation_slot=rotation_slot,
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
        f"- Asset-class coverage: **{asset_class_counts(selected)}**",
        f"- Universe selection: **class-balanced and rotating (slot {rotation_slot})**",
        f"- Universe source: **{universe_source}** (fallback MarketWatch is used only for symbol selection)",
        f"- Virtual starting capital: **{starting_cash:,} IRR** (not broker balance)",
        "- Entry policy: one open position, one new entry per session, 1% risk budget",
        "- Risk gates: 1.5% daily loss, 20% peak-to-trough drawdown, 52% exposure cap",
        "- Costs: modeled two-sided fees and 15 bps slippage each side",
        "- Live orders: **disabled**",
        "- Important: scores rank qualified signals; they are not profit probabilities",
        "- Selection preference: shorter holding horizons rank ahead only after identical validation gates pass",
        "- Important: current-universe history may contain survivorship bias",
        "",
    ]

    # Recent one-minute research: hourly and same-session holding windows.
    trade_dates = last_market_dates(latest_date, INTRADAY_CALENDAR_DAYS)
    tick_selected = select_class_balanced_universe(
        selected,
        max_symbols=MAX_TICK_SYMBOLS,
        class_limits=INTRADAY_CLASS_LIMITS,
        rotation_slot=rotation_slot,
    )
    tick_tasks = [(item, day) for item in tick_selected for day in trade_dates]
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
        f"- Daily research universe: {len(selected)} instruments",
        f"- Intraday research subset: {len(tick_selected)} liquid instruments",
        f"- Intraday asset-class coverage: {asset_class_counts(tick_selected)}",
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
        train_end_index = int(len(daily_dates) * 0.60)
        validation_end_index = int(len(daily_dates) * 0.80)
        validation_start_date = daily_dates[train_end_index]
        final_test_start_date = daily_dates[validation_end_index]
        validation_start_ms = min(
            bar.timestamp_ms
            for bars in daily_histories.values()
            for bar in bars
            if bar.trade_date == validation_start_date
        )
        final_test_start_ms = min(
            bar.timestamp_ms
            for bars in daily_histories.values()
            for bar in bars
            if bar.trade_date == final_test_start_date
        )
        train_end_ms = validation_start_ms - 1
        validation_end_ms = final_test_start_ms - 1
        train_sessions = train_end_index
        validation_sessions = validation_end_index - train_end_index
        final_test_sessions = len(daily_dates) - validation_end_index
        lines.append(f"- Development sample: **{train_sessions} sessions**")
        lines.append(f"- Validation sample: **{validation_start_date}–before {final_test_start_date} ({validation_sessions} sessions)**")
        lines.append(f"- Sealed final hold-out starts: **{final_test_start_date} ({final_test_sessions} sessions)**")
        lines.append("- Position policy: **2 concurrent positions maximum, 0.5% risk per position, 1.5% daily loss stop**")

        validation_candidates: list[tuple[float, str, str, int, BacktestResult, BacktestResult]] = []
        research_matrix = []
        for strategy_name in STRATEGY_NAMES:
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
                    signal_strategy=strategy_name,
                )
                train_result = run_backtest(
                    daily_histories,
                    replace(config, entry_end_timestamp_ms=train_end_ms),
                )
                validation_result = run_backtest(
                    daily_histories,
                    replace(
                        config,
                        entry_start_timestamp_ms=validation_start_ms,
                        entry_end_timestamp_ms=validation_end_ms,
                    ),
                )
                research_matrix.append(
                    (strategy_name, label, train_result, validation_result, minimum_oos_sessions)
                )
                lines.append(
                    "- " + metrics_line(f"Validation {strategy_name} / {label}", validation_result)
                )
                if (
                    train_result.trade_count >= MIN_OOS_TRADES_FOR_CLAIM
                    and validation_result.trade_count >= MIN_OOS_TRADES_FOR_CLAIM
                    and train_result.net_pnl_rial > 0
                    and validation_result.net_pnl_rial > 0
                    and train_result.profit_factor is not None
                    and train_result.profit_factor >= 1.0
                    and validation_result.profit_factor is not None
                    and validation_result.profit_factor >= 1.15
                    and validation_result.max_drawdown_pct < 8.0
                    and validation_sessions >= minimum_oos_sessions
                ):
                    validation_score = (
                        validation_result.total_return_pct
                        / max(0.5, validation_result.max_drawdown_pct)
                    ) * horizon_preference_multiplier(label)
                    validation_candidates.append((
                        validation_score,
                        strategy_name,
                        label,
                        holding,
                        train_result,
                        validation_result,
                    ))

        if validation_candidates:
            validation_candidates.sort(key=lambda item: item[0], reverse=True)
            selected_candidate = validation_candidates[0]
            _, chosen_strategy, chosen_label, chosen_holding, _, chosen_validation = selected_candidate
            chosen_config = make_config(
                starting_cash,
                max_holding_bars=chosen_holding,
                flatten_at_session_end=False,
                carry_lookback=True,
                signal_every=1,
                signal_lookback=120,
                signal_strategy=chosen_strategy,
            )
            final_result = run_backtest(
                daily_histories,
                replace(chosen_config, entry_start_timestamp_ms=final_test_start_ms),
            )
            lines.append("")
            lines.append("## Frozen strategy on sealed final hold-out")
            lines.append(f"- Selected using development + validation only: **{chosen_strategy} / {chosen_label}**")
            lines.append("- " + metrics_line("Final hold-out", final_result))
            if final_test_sessions < 20 or final_result.trade_count < MIN_OOS_TRADES_FOR_CLAIM:
                lines.append(
                    f"- Final status: **insufficient evidence "
                    f"({final_result.trade_count} trades / {final_test_sessions} sessions)**"
                )
            elif (
                final_result.net_pnl_rial > 0
                and final_result.profit_factor is not None
                and final_result.profit_factor >= 1.20
                and final_result.max_drawdown_pct < 8.0
            ):
                lines.append("- Final status: **research candidate passed minimum hold-out gates; paper trading only**")
            else:
                lines.append("- Final status: **failed final hold-out gates; do not promote**")
        else:
            lines.append("")
            lines.append("## Frozen strategy on sealed final hold-out")
            lines.append("- No strategy/horizon passed development and validation gates.")
            lines.append("- Final hold-out remains sealed to avoid choosing a strategy by repeatedly inspecting the test data.")
            lines.append("- Status: **NO_VALIDATED_STRATEGY; paper-only**")
    else:
        lines.append(
            "- Strategy matrix: **insufficient adjusted daily history or cross-section; no performance claim generated**"
        )

    lines.extend([
        "",
        "## Interpretation",
        "- All returns are historical simulations after modeled fees and slippage, not forecasts.",
        "- Daily OHLC uses conservative stop-first handling when both stop and target are touched.",
        "- Overnight stop/target gaps are filled at the observed session open.",
        "- The daily history is adjusted using TSETMC's previous-close reference where available; issuer-level corporate-action checks are still required.",
        "- Current liquid-symbol selection can create survivorship bias; results are not a full-market portfolio backtest.",
        "- Strategy selection is made on the development/validation windows only; the final chronological hold-out is evaluated once for the single frozen candidate.",
        "- No live order execution is performed by this research workflow.",
        "",
        "PRIVATE_ACCOUNT_DATA_USED=false",
        "LIVE_ORDERS_ENABLED=false",
        "RESULT=HISTORICAL_RESEARCH_COMPLETE",
    ])
    write_summary(lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())

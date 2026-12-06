"""Persistent, risk-gated paper portfolio for next-session daily signals.

This module simulates fills and positions only. It has no broker or order API.
State is JSON-serialisable so a scheduled GitHub Actions job can carry the
virtual portfolio forward using its retained workflow artifact.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import floor, isfinite
from typing import Mapping, Sequence

from .costs import EquityExecutionCosts
from .observations import SampledBar


@dataclass(frozen=True)
class PaperPortfolioConfig:
    starting_cash_rial: float = 100_000_000.0
    risk_per_trade_pct: float = 0.005
    max_daily_loss_pct: float = 0.015
    max_total_drawdown_pct: float = 0.20
    max_single_position_pct: float = 0.35
    max_gross_exposure_pct: float = 0.70
    max_open_positions: int = 2
    max_new_entries_per_session: int = 2
    min_order_value_rial: int = 5_000_000
    max_entry_gap_atr_pct: float = 0.50
    costs: EquityExecutionCosts = field(default_factory=EquityExecutionCosts)


def initial_paper_state(starting_cash_rial: float = 100_000_000.0) -> dict:
    if not isfinite(starting_cash_rial) or starting_cash_rial <= 0:
        raise ValueError("starting virtual capital must be finite and positive")
    return {
        "schema_version": 1,
        "starting_cash_rial": float(starting_cash_rial),
        "cash_rial": float(starting_cash_rial),
        "peak_equity_rial": float(starting_cash_rial),
        "daily_start_equity_rial": float(starting_cash_rial),
        "daily_start_date": 0,
        "last_processed_market_date": 0,
        "entries_this_session": 0,
        "daily_halted": False,
        "halted": False,
        "positions": [],
        "pending_entries": [],
        "closed_trades": [],
    }


def _sell_proceeds(quantity: int, price: float, costs: EquityExecutionCosts) -> float:
    return (
        quantity
        * costs.effective_sell_price(price)
        * (1.0 - costs.sell_fee_rate)
    )


def marked_equity(
    state: Mapping[str, object],
    current_bars: Mapping[str, SampledBar] | None = None,
    costs: EquityExecutionCosts = EquityExecutionCosts(),
) -> float:
    cash = float(state["cash_rial"])
    marked = cash
    for position in state.get("positions", []):
        symbol = str(position["symbol"])
        bar = current_bars.get(symbol) if current_bars else None
        mark = float(bar.candle.close) if bar is not None else float(position["last_price"])
        marked += _sell_proceeds(int(position["quantity"]), mark, costs)
    return marked


def _close_position(
    state: dict,
    position: dict,
    *,
    exit_reference_price: float,
    exit_date: int,
    reason: str,
    costs: EquityExecutionCosts,
) -> dict:
    quantity = int(position["quantity"])
    proceeds = _sell_proceeds(quantity, exit_reference_price, costs)
    state["cash_rial"] = float(state["cash_rial"]) + proceeds
    gross_pnl = (
        exit_reference_price - float(position["entry_reference_price"])
    ) * quantity
    net_pnl = proceeds - float(position["entry_cost_rial"])
    trade = {
        "symbol": str(position["symbol"]),
        "strategy": str(position["strategy"]),
        "signal_date": int(position["signal_date"]),
        "entry_date": int(position["entry_date"]),
        "exit_date": int(exit_date),
        "quantity": quantity,
        "entry_reference_price": float(position["entry_reference_price"]),
        "exit_reference_price": float(exit_reference_price),
        "stop_price": float(position["stop_price"]),
        "target_price": float(position["target_price"]),
        "exit_reason": reason,
        "gross_pnl_rial": gross_pnl,
        "net_pnl_rial": net_pnl,
        "net_return_pct": (
            net_pnl / float(position["entry_cost_rial"]) * 100.0
            if position["entry_cost_rial"] else 0.0
        ),
        "bars_held": int(position["bars_held"]),
    }
    state["closed_trades"] = (state.get("closed_trades", []) + [trade])[-200:]
    state["positions"] = [
        item for item in state.get("positions", [])
        if item["symbol"] != position["symbol"]
    ]
    return trade


def _entry_quantity(
    *,
    entry_price: float,
    stop_price: float,
    equity: float,
    cash: float,
    gross_exposure: float,
    daily_loss_room: float,
    risk_multiplier: float,
    config: PaperPortfolioConfig,
) -> tuple[int, float]:
    effective_entry = (
        config.costs.effective_buy_price(entry_price)
        * (1.0 + config.costs.buy_fee_rate)
    )
    effective_stop_proceeds = (
        config.costs.effective_sell_price(stop_price)
        * (1.0 - config.costs.sell_fee_rate)
    )
    risk_per_share = effective_entry - effective_stop_proceeds
    if not isfinite(risk_per_share) or risk_per_share <= 0:
        return 0, 0.0

    if not isfinite(risk_multiplier) or not 0 < risk_multiplier <= 1:
        return 0, 0.0
    risk_budget = min(
        equity * config.risk_per_trade_pct * risk_multiplier,
        max(0.0, daily_loss_room),
    )
    position_budget = min(
        equity * config.max_single_position_pct,
        max(0.0, equity * config.max_gross_exposure_pct - gross_exposure),
        cash,
    )
    quantity = min(
        floor(risk_budget / risk_per_share),
        floor(position_budget / entry_price),
        floor(cash / effective_entry),
    )
    entry_cost = quantity * effective_entry
    if quantity <= 0 or quantity * entry_price < config.min_order_value_rial:
        return 0, 0.0
    if entry_cost > cash:
        return 0, 0.0
    return quantity, entry_cost


def _horizon_for_strategy(strategy: str) -> int:
    return {
        "trend_confluence": 5,
        "breakout_20": 20,
        "trend_pullback": 5,
        "momentum_20": 20,
        "mean_reversion": 3,
    }.get(strategy, 5)


def process_paper_session(
    state: dict,
    current_bars: Mapping[str, SampledBar],
    new_candidates: Sequence[Mapping[str, object]],
    *,
    market_date: int,
    market_regime: str = "UNKNOWN",
    valid_market_dates: Sequence[int] | None = None,
    config: PaperPortfolioConfig = PaperPortfolioConfig(),
) -> tuple[dict, list[dict]]:
    """Mark positions, process next-session entries/exits, and stage fresh signals.

    Calling twice for the same market_date is idempotent: the second call will
    not duplicate entries, exits, or pending signals.
    """
    if state.get("schema_version") != 1:
        raise ValueError("unsupported paper portfolio state version")
    if market_date < 20100101:
        raise ValueError("market_date must be YYYYMMDD")
    if market_date < int(state.get("last_processed_market_date", 0)):
        raise ValueError("paper portfolio cannot move backwards in market time")
    last_processed_date = int(state.get("last_processed_market_date", 0))
    same_session_refresh = market_date == last_processed_date
    closed_today = any(
        int(trade.get("exit_date") or 0) == market_date
        for trade in state.get("closed_trades", [])
    )
    if same_session_refresh and (
        state.get("positions")
        or state.get("pending_entries")
        or closed_today
        or int(state.get("entries_this_session", 0)) > 0
        or state.get("halted")
        or state.get("daily_halted")
    ):
        return state, [{"event": "DUPLICATE_SESSION_IGNORED", "market_date": market_date}]

    config.costs.validate()
    if same_session_refresh:
        # A previous scan may have had only partial market context and staged
        # nothing. Allow a fresh signal pass on the same completed session, but
        # never reset the daily loss budget, counters, positions or trade log.
        events: list[dict] = [{
            "event": "SAME_SESSION_SIGNAL_REFRESH",
            "market_date": market_date,
        }]
        start_equity = float(state["daily_start_equity_rial"])
        entries_today = int(state.get("entries_this_session", 0))
    else:
        events = []
        state["daily_halted"] = False
        start_equity = marked_equity(state, costs=config.costs)
        state["daily_start_equity_rial"] = start_equity
        state["daily_start_date"] = market_date
        entries_today = 0

    # 1. Manage positions already open before today's session.
    for position in list(state.get("positions", [])):
        symbol = str(position["symbol"])
        bar = current_bars.get(symbol)
        if bar is None or bar.trade_date != market_date:
            continue

        # If a portfolio scan missed a known trading session for this symbol,
        # do not pretend its stop/target was monitored. Exit at the first next
        # observable opening price instead of silently carrying stale risk.
        last_observed_date = int(position.get("last_date", position.get("entry_date", 0)))
        missed_dates = [
            int(day)
            for day in (valid_market_dates or ())
            if last_observed_date < int(day) < market_date
        ]
        if missed_dates and bar.candle.open is not None:
            trade = _close_position(
                state,
                position,
                exit_reference_price=float(bar.candle.open),
                exit_date=market_date,
                reason="DATA_GAP_EXIT",
                costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
            continue

        open_price = bar.candle.open
        if open_price is not None and open_price <= float(position["stop_price"]):
            trade = _close_position(
                state, position, exit_reference_price=open_price,
                exit_date=market_date, reason="GAP_STOP", costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
            continue
        if open_price is not None and open_price >= float(position["target_price"]):
            trade = _close_position(
                state, position, exit_reference_price=open_price,
                exit_date=market_date, reason="GAP_TARGET", costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
            continue

        position["last_price"] = float(bar.candle.close)
        position["bars_held"] = int(position["bars_held"]) + 1
        position["last_date"] = market_date
        hit_stop = bar.candle.low <= float(position["stop_price"])
        hit_target = bar.candle.high >= float(position["target_price"])

        if hit_stop and hit_target:
            trade = _close_position(
                state, position, exit_reference_price=float(position["stop_price"]),
                exit_date=market_date, reason="STOP_FIRST_BOTH_TOUCHED",
                costs=config.costs,
            )
        elif hit_stop:
            trade = _close_position(
                state, position, exit_reference_price=float(position["stop_price"]),
                exit_date=market_date, reason="STOP", costs=config.costs,
            )
        elif hit_target:
            trade = _close_position(
                state, position, exit_reference_price=float(position["target_price"]),
                exit_date=market_date, reason="TARGET", costs=config.costs,
            )
        elif int(position["bars_held"]) >= int(position["max_holding_bars"]):
            trade = _close_position(
                state, position, exit_reference_price=float(bar.candle.close),
                exit_date=market_date, reason="TIME_EXIT", costs=config.costs,
            )
        else:
            trade = None
        if trade is not None:
            events.append({"event": "POSITION_CLOSED", **trade})

    # Apply the daily circuit breaker before any fresh entry is considered.
    # An overnight gap loss must not be followed by a new position that session.
    pre_entry_equity = marked_equity(state, current_bars, config.costs)
    pre_entry_daily_loss = (
        pre_entry_equity - float(state["daily_start_equity_rial"])
    )
    if pre_entry_daily_loss <= (
        -float(state["daily_start_equity_rial"]) * config.max_daily_loss_pct
    ):
        state["daily_halted"] = True
        state["pending_entries"] = []
        for position in list(state.get("positions", [])):
            mark_bar = current_bars.get(str(position["symbol"]))
            mark = (
                float(mark_bar.candle.close)
                if mark_bar is not None
                else float(position["last_price"])
            )
            trade = _close_position(
                state,
                position,
                exit_reference_price=mark,
                exit_date=market_date,
                reason="DAILY_LOSS_STOP",
                costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        events.append({"event": "DAILY_CIRCUIT_BREAKER_TRIGGERED"})

    # A prior peak-to-trough breach is a global circuit breaker. Check it
    # before new entries so the system never tries to trade out of a drawdown.
    pre_entry_equity = marked_equity(state, current_bars, config.costs)
    pre_entry_peak = max(float(state["peak_equity_rial"]), pre_entry_equity)
    state["peak_equity_rial"] = pre_entry_peak
    pre_entry_drawdown_pct = (
        (pre_entry_peak - pre_entry_equity) / pre_entry_peak
        if pre_entry_peak > 0 else 0.0
    )
    if pre_entry_drawdown_pct >= config.max_total_drawdown_pct:
        state["halted"] = True
        state["daily_halted"] = True
        state["pending_entries"] = []
        for position in list(state.get("positions", [])):
            mark_bar = current_bars.get(str(position["symbol"]))
            mark = (
                float(mark_bar.candle.close)
                if mark_bar is not None
                else float(position["last_price"])
            )
            trade = _close_position(
                state, position,
                exit_reference_price=mark,
                exit_date=market_date,
                reason="MAX_TOTAL_DRAWDOWN_STOP",
                costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        events.append({"event": "GLOBAL_DRAWDOWN_CIRCUIT_BREAKER_TRIGGERED"})

    # 2. Execute pending paper entries at today's actual opening price.
    remaining_pending: list[dict] = []
    for candidate in state.get("pending_entries", []):
        symbol = str(candidate["symbol"])
        bar = current_bars.get(symbol)
        signal_date = int(candidate["signal_date"])
        if signal_date >= market_date:
            remaining_pending.append(candidate)
            continue
        if valid_market_dates is not None:
            intervening_sessions = sorted({
                int(day)
                for day in valid_market_dates
                if signal_date < int(day) <= market_date
            })
            if intervening_sessions and intervening_sessions[0] != market_date:
                events.append({
                    "event": "ENTRY_EXPIRED_SKIPPED_SESSION",
                    "symbol": symbol,
                    "signal_date": signal_date,
                    "next_session": intervening_sessions[0],
                    "current_session": market_date,
                })
                continue
        if market_regime in ("UNKNOWN", "BEAR"):
            events.append({
                "event": "ENTRY_BLOCKED_MARKET_REGIME",
                "symbol": symbol,
                "market_regime": market_regime,
            })
            continue
        if bar is None or bar.trade_date != market_date or bar.candle.open is None:
            events.append({"event": "ENTRY_EXPIRED_NO_OPEN", "symbol": symbol})
            continue
        if (
            float(bar.candle.open) < float(candidate["entry_min"])
            or float(bar.candle.open) > float(candidate["entry_max"])
        ):
            events.append({
                "event": "ENTRY_EXPIRED_OUTSIDE_BAND",
                "symbol": symbol,
                "opening_price": float(bar.candle.open),
            })
            continue
        if state.get("halted") or state.get("daily_halted"):
            events.append({"event": "ENTRY_BLOCKED_BY_CIRCUIT_BREAKER", "symbol": symbol})
            continue
        if len(state.get("positions", [])) >= config.max_open_positions:
            events.append({"event": "ENTRY_BLOCKED_MAX_POSITIONS", "symbol": symbol})
            continue
        if entries_today >= config.max_new_entries_per_session:
            events.append({"event": "ENTRY_BLOCKED_MAX_DAILY_ENTRIES", "symbol": symbol})
            continue
        if any(p["symbol"] == symbol for p in state.get("positions", [])):
            events.append({"event": "DUPLICATE_POSITION_BLOCKED", "symbol": symbol})
            continue

        fill = float(bar.candle.open)
        stop_distance = float(candidate["last_close"]) - float(candidate["stop_reference"])
        target_distance = float(candidate["target_reference"]) - float(candidate["last_close"])
        stop_price = fill - stop_distance
        target_price = fill + target_distance
        if stop_distance <= 0 or target_distance <= 0 or stop_price <= 0:
            events.append({"event": "INVALID_STORED_RISK_LEVELS", "symbol": symbol})
            continue

        equity = marked_equity(state, current_bars, config.costs)
        gross_exposure = sum(
            int(p["quantity"]) * float(p["last_price"])
            for p in state.get("positions", [])
        )
        daily_pnl = equity - float(state["daily_start_equity_rial"])
        daily_loss_room = (
            float(state["daily_start_equity_rial"]) * config.max_daily_loss_pct
            + daily_pnl
        )
        stored_risk_multiplier = float(candidate.get("risk_multiplier", 1.0))
        effective_risk_multiplier = min(
            stored_risk_multiplier,
            0.5 if market_regime == "NEUTRAL" else 1.0,
        )
        quantity, entry_cost = _entry_quantity(
            entry_price=fill,
            stop_price=stop_price,
            equity=equity,
            cash=float(state["cash_rial"]),
            gross_exposure=gross_exposure,
            daily_loss_room=daily_loss_room,
            risk_multiplier=effective_risk_multiplier,
            config=config,
        )
        if quantity <= 0:
            events.append({"event": "ENTRY_BLOCKED_POSITION_SIZE", "symbol": symbol})
            continue

        state["cash_rial"] = float(state["cash_rial"]) - entry_cost
        position = {
            "symbol": symbol,
            "strategy": str(candidate["strategy"]),
            "signal_date": signal_date,
            "entry_date": market_date,
            "entry_reference_price": fill,
            "entry_cost_rial": entry_cost,
            "quantity": quantity,
            "stop_price": stop_price,
            "target_price": target_price,
            "last_price": fill,
            "last_date": market_date,
            "bars_held": 1,
            "max_holding_bars": int(candidate.get(
                "max_holding_bars",
                _horizon_for_strategy(str(candidate["strategy"])),
            )),
        }
        state.setdefault("positions", []).append(position)
        entries_today += 1
        events.append({
            "event": "PAPER_ENTRY_OPENED",
            "symbol": symbol,
            "strategy": position["strategy"],
            "market_date": market_date,
            "entry_price": fill,
            "quantity": quantity,
            "notional_rial": quantity * fill,
            "stop_price": stop_price,
            "target_price": target_price,
        })

        # Check the entry-day range after the opening fill, using stop-first
        # handling whenever OHLC cannot identify intraday event order.
        hit_stop = bar.candle.low <= stop_price
        hit_target = bar.candle.high >= target_price
        if hit_stop and hit_target:
            trade = _close_position(
                state, position, exit_reference_price=stop_price,
                exit_date=market_date, reason="STOP_FIRST_BOTH_TOUCHED",
                costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        elif hit_stop:
            trade = _close_position(
                state, position, exit_reference_price=stop_price,
                exit_date=market_date, reason="STOP", costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        elif hit_target:
            trade = _close_position(
                state, position, exit_reference_price=target_price,
                exit_date=market_date, reason="TARGET", costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        else:
            position["last_price"] = float(bar.candle.close)
            position["last_date"] = market_date

    state["pending_entries"] = remaining_pending

    # 3. Revalue the portfolio and apply hard circuit breakers.
    equity = marked_equity(state, current_bars, config.costs)
    daily_loss = equity - float(state["daily_start_equity_rial"])
    if daily_loss <= -float(state["daily_start_equity_rial"]) * config.max_daily_loss_pct:
        state["daily_halted"] = True
        for position in list(state.get("positions", [])):
            mark_bar = current_bars.get(str(position["symbol"]))
            mark = float(mark_bar.candle.close) if mark_bar is not None else float(position["last_price"])
            trade = _close_position(
                state, position, exit_reference_price=mark,
                exit_date=market_date, reason="DAILY_LOSS_STOP",
                costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        state["pending_entries"] = []

    equity = marked_equity(state, current_bars, config.costs)
    peak = max(float(state["peak_equity_rial"]), equity)
    state["peak_equity_rial"] = peak
    drawdown_pct = (peak - equity) / peak if peak > 0 else 0.0
    if drawdown_pct >= config.max_total_drawdown_pct:
        state["halted"] = True
        state["daily_halted"] = True
        for position in list(state.get("positions", [])):
            mark_bar = current_bars.get(str(position["symbol"]))
            mark = float(mark_bar.candle.close) if mark_bar is not None else float(position["last_price"])
            trade = _close_position(
                state, position, exit_reference_price=mark,
                exit_date=market_date, reason="MAX_TOTAL_DRAWDOWN_STOP",
                costs=config.costs,
            )
            events.append({"event": "POSITION_CLOSED", **trade})
        state["pending_entries"] = []

    # 4. Stage signals from today's close for the next trading session.
    if not state.get("halted") and not state.get("daily_halted"):
        occupied = {
            str(position["symbol"])
            for position in state.get("positions", [])
        }
        occupied.update(str(item["symbol"]) for item in state.get("pending_entries", []))
        available_slots = max(
            0,
            config.max_open_positions
            - len(state.get("positions", []))
            - len(state.get("pending_entries", [])),
        )
        for candidate in new_candidates:
            symbol = str(candidate.get("symbol") or "")
            if not symbol or symbol in occupied or available_slots <= 0:
                continue
            if int(candidate.get("trade_date") or 0) != market_date:
                continue
            pending = dict(candidate)
            pending["signal_date"] = market_date
            pending["max_holding_bars"] = int(
                pending.get("max_holding_bars", _horizon_for_strategy(str(pending["strategy"])))
            )
            state.setdefault("pending_entries", []).append(pending)
            occupied.add(symbol)
            available_slots -= 1
            events.append({"event": "PAPER_ENTRY_STAGED", "symbol": symbol, "strategy": pending["strategy"]})

    state["entries_this_session"] = entries_today
    state["last_processed_market_date"] = market_date
    state["last_equity_rial"] = marked_equity(state, current_bars, config.costs)
    state["last_drawdown_pct"] = (
        (float(state["peak_equity_rial"]) - float(state["last_equity_rial"]))
        / float(state["peak_equity_rial"]) * 100.0
        if float(state["peak_equity_rial"]) > 0 else 0.0
    )
    return state, events

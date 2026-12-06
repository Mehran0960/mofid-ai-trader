"""Conservative long-only multi-session paper backtest.

This is a research simulator, not a live execution adapter. Entries occur no
earlier than the next observation after a signal. It models fees and slippage,
rejects stale/gapped intraday samples, supports optional overnight holds, fills
opening gaps at the open, and assumes the stop is hit first when a sampled bar
touches both stop and target.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from math import floor, isfinite
from typing import Mapping, Sequence

from .costs import EquityExecutionCosts
from .observations import SampledBar
from .regime import classify_market_context
from .strategy import STRATEGY_NAMES, Signal, analyze_long_entry


@dataclass(frozen=True)
class BacktestConfig:
    starting_cash_rial: float = 10_000_000.0
    risk_per_trade_pct: float = 0.01
    max_daily_loss_pct: float = 0.015
    max_total_drawdown_pct: float = 0.20
    max_single_position_pct: float = 0.52
    max_gross_exposure_pct: float = 0.52
    max_open_positions: int = 1
    max_orders_per_day: int = 6
    max_holding_bars: int = 60
    signal_every_n_bars: int = 3
    signal_lookback_bars: int = 120
    signal_strategy: str = "trend_confluence"
    max_entry_gap_atr: float = 0.5
    min_net_edge_pct: float = 0.005
    min_online_buy_order_value_rial: int = 5_000_000
    max_snapshot_gap_seconds: float = 90.0
    costs: EquityExecutionCosts = field(default_factory=EquityExecutionCosts)
    flatten_at_session_end: bool = True
    carry_signal_lookback_across_sessions: bool = False
    entry_start_timestamp_ms: int | None = None
    entry_end_timestamp_ms: int | None = None


@dataclass(frozen=True)
class PaperTrade:
    symbol: str
    trade_date: int
    signal_at_ms: int
    entry_at_ms: int
    exit_at_ms: int
    quantity: int
    entry_reference_price: float
    exit_reference_price: float
    stop_price: float
    target_price: float
    exit_reason: str
    gross_pnl_rial: float
    fees_and_slippage_rial: float
    net_pnl_rial: float
    net_return_pct: float
    bars_held: int


@dataclass(frozen=True)
class EquityPoint:
    timestamp_ms: int
    equity_rial: float
    drawdown_pct: float


@dataclass(frozen=True)
class BacktestResult:
    starting_cash_rial: float
    final_equity_rial: float
    net_pnl_rial: float
    total_return_pct: float
    trade_count: int
    winning_trades: int
    losing_trades: int
    win_rate_pct: float
    profit_factor: float | None
    max_drawdown_pct: float
    trades: tuple[PaperTrade, ...]
    equity_curve: tuple[EquityPoint, ...]
    data_quality: str = "SAMPLED_POINT_TO_POINT_NOT_NATIVE_OHLC"
    execution_model: str = "NEXT_OBSERVATION_WITH_MODELED_FEES_SLIPPAGE"


@dataclass
class _Candidate:
    symbol: str
    trade_date: int
    signal_at_ms: int
    signal: Signal
    risk_multiplier: float
    market_regime: str


@dataclass
class _OpenPosition:
    symbol: str
    trade_date: int
    signal_at_ms: int
    entry_at_ms: int
    quantity: int
    entry_reference_price: float
    entry_cost_rial: float
    stop_price: float
    target_price: float
    last_price: float
    bars_held: int = 0
    last_observed_trade_date: int = 0
    last_update_ms: int = 0


def _validate_config(config: BacktestConfig) -> None:
    numeric = (
        config.starting_cash_rial,
        config.risk_per_trade_pct,
        config.max_daily_loss_pct,
        config.max_total_drawdown_pct,
        config.max_single_position_pct,
        config.max_gross_exposure_pct,
        config.max_entry_gap_atr,
        config.min_net_edge_pct,
        config.max_snapshot_gap_seconds,
    )
    if not all(isfinite(float(value)) for value in numeric):
        raise ValueError("backtest config contains a non-finite value")
    if config.starting_cash_rial <= 0:
        raise ValueError("starting cash must be positive")
    if not 0 < config.risk_per_trade_pct <= 0.02:
        raise ValueError("risk_per_trade_pct must be in (0, 0.02]")
    if not 0 < config.max_daily_loss_pct <= 0.10:
        raise ValueError("max_daily_loss_pct must be in (0, 0.10]")
    if not 0 < config.max_total_drawdown_pct <= 0.50:
        raise ValueError("max_total_drawdown_pct must be in (0, 0.50]")
    if not 0 < config.max_single_position_pct <= 1:
        raise ValueError("max_single_position_pct must be in (0, 1]")
    if not 0 < config.max_gross_exposure_pct <= 1:
        raise ValueError("max_gross_exposure_pct must be in (0, 1]")
    if config.max_open_positions < 1 or config.max_orders_per_day < 1:
        raise ValueError("position and order limits must be positive")
    if (
        config.max_holding_bars < 1
        or config.signal_every_n_bars < 1
        or config.signal_lookback_bars < 60
        or config.min_online_buy_order_value_rial < 0
    ):
        raise ValueError("invalid holding, signal cadence, lookback, or minimum order limits")
    if config.signal_strategy not in STRATEGY_NAMES:
        raise ValueError("unknown signal strategy")
    if config.max_entry_gap_atr <= 0 or config.max_snapshot_gap_seconds <= 0:
        raise ValueError("gap limits must be positive")
    for value in (config.entry_start_timestamp_ms, config.entry_end_timestamp_ms):
        if value is not None and (not isinstance(value, int) or value <= 0):
            raise ValueError("entry window timestamps must be positive integers")
    if (
        config.entry_start_timestamp_ms is not None
        and config.entry_end_timestamp_ms is not None
        and config.entry_start_timestamp_ms > config.entry_end_timestamp_ms
    ):
        raise ValueError("entry window start must not be after end")
    config.costs.validate()


def _mark_equity(cash: float, positions: Mapping[str, _OpenPosition], config: BacktestConfig) -> float:
    marked = cash
    for position in positions.values():
        estimated_exit = config.costs.effective_sell_price(position.last_price)
        marked += position.quantity * estimated_exit * (1.0 - config.costs.sell_fee_rate)
    return marked


def _size_position(
    *,
    entry_reference: float,
    stop_price: float,
    equity: float,
    cash: float,
    gross_exposure: float,
    config: BacktestConfig,
    daily_loss_room: float,
    risk_multiplier: float = 1.0,
) -> tuple[int, float]:
    effective_entry_per_share = (
        config.costs.effective_buy_price(entry_reference)
        * (1.0 + config.costs.buy_fee_rate)
    )
    effective_stop_proceeds_per_share = (
        config.costs.effective_sell_price(stop_price)
        * (1.0 - config.costs.sell_fee_rate)
    )
    risk_per_share = effective_entry_per_share - effective_stop_proceeds_per_share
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
    by_risk = floor(risk_budget / risk_per_share)
    # Exposure and the exchange minimum are based on raw order notional;
    # fees/slippage are reserved separately from available cash.
    by_position = floor(position_budget / entry_reference)
    by_cash = floor(cash / effective_entry_per_share)
    quantity = min(by_risk, by_position, by_cash)
    entry_cost = quantity * effective_entry_per_share
    raw_order_notional = quantity * entry_reference

    if quantity < 1 or raw_order_notional < config.min_online_buy_order_value_rial:
        return 0, 0.0
    return quantity, entry_cost


def run_backtest(
    bars_by_symbol: Mapping[str, Sequence[SampledBar]],
    config: BacktestConfig = BacktestConfig(),
    *,
    market_context_by_timestamp: Mapping[int, Mapping[str, object]] | None = None,
) -> BacktestResult:
    """Run a day-only, long-only backtest on already quality-filtered sampled bars.

    Input contains ordered SampledBar data for one or more sessions. The
    simulator resets the signal lookback each day, forbids overnight positions,
    and never fills a candidate on the same bar that generated its signal.
    """
    _validate_config(config)

    by_timestamp: dict[int, dict[str, SampledBar]] = {}
    candidates_by_timestamp: dict[int, list[_Candidate]] = {}
    day_last_bar: dict[tuple[int, str], SampledBar] = {}

    for symbol, source_bars in bars_by_symbol.items():
        ordered = sorted(source_bars, key=lambda bar: bar.timestamp_ms)
        day_groups: dict[int, list[SampledBar]] = {}
        for bar in ordered:
            if bar.symbol != symbol:
                continue
            day_groups.setdefault(bar.trade_date, []).append(bar)

        clean_by_day: dict[int, list[SampledBar]] = {}
        for trade_date, day_bars in sorted(day_groups.items()):
            clean: list[SampledBar] = []
            seen: set[int] = set()
            previous_ts: int | None = None
            for bar in day_bars:
                if bar.timestamp_ms in seen:
                    continue
                seen.add(bar.timestamp_ms)
                if previous_ts is not None:
                    gap = (bar.timestamp_ms - previous_ts) / 1000.0
                    if gap <= 0 or gap > config.max_snapshot_gap_seconds:
                        # Start a new contiguous segment after a data gap.
                        clean = []
                clean.append(bar)
                previous_ts = bar.timestamp_ms

            if clean:
                clean_by_day[trade_date] = clean
                day_last_bar[(trade_date, symbol)] = clean[-1]
                for clean_bar in clean:
                    by_timestamp.setdefault(clean_bar.timestamp_ms, {})[symbol] = clean_bar

        all_clean_bars = [
            bar
            for trade_date in sorted(clean_by_day)
            for bar in clean_by_day[trade_date]
        ]
        candles: list = []
        previous_signal_day: int | None = None
        for index, bar in enumerate(all_clean_bars):
            if (
                not config.carry_signal_lookback_across_sessions
                and previous_signal_day != bar.trade_date
            ):
                candles = []
            previous_signal_day = bar.trade_date
            candles.append(bar.candle)

            if len(candles) < 60 or index + 1 >= len(all_clean_bars):
                continue
            if ((len(candles) - 60) % config.signal_every_n_bars) != 0:
                continue

            next_bar = all_clean_bars[index + 1]
            same_session = next_bar.trade_date == bar.trade_date
            if not same_session and not config.carry_signal_lookback_across_sessions:
                continue
            if same_session:
                gap = (next_bar.timestamp_ms - bar.timestamp_ms) / 1000.0
                if gap <= 0 or gap > config.max_snapshot_gap_seconds:
                    continue

            entry_timestamp = next_bar.timestamp_ms
            if (
                config.entry_start_timestamp_ms is not None
                and entry_timestamp < config.entry_start_timestamp_ms
            ):
                continue
            if (
                config.entry_end_timestamp_ms is not None
                and entry_timestamp > config.entry_end_timestamp_ms
            ):
                continue

            signal_window = candles[-config.signal_lookback_bars:]
            signal = analyze_long_entry(
                signal_window,
                costs=config.costs,
                min_net_edge_pct=config.min_net_edge_pct,
                strategy_name=config.signal_strategy,
            )
            if signal.action != "BUY_CANDIDATE":
                continue

            risk_multiplier = 1.0
            regime_label = "UNFILTERED"
            if market_context_by_timestamp is not None:
                # A missing historical breadth snapshot is unknown, not bearish.
                # Apply the regime gate only when a same-time context exists.
                context = market_context_by_timestamp.get(next_bar.timestamp_ms)
                if context is not None:
                    regime = classify_market_context(context)
                    regime_label = regime.label
                    if regime.label in ("UNKNOWN", "BEAR"):
                        continue
                    if regime.label == "NEUTRAL":
                        risk_multiplier = 0.75
                else:
                    regime_label = "CONTEXT_UNAVAILABLE"

            candidates_by_timestamp.setdefault(next_bar.timestamp_ms, []).append(
                _Candidate(
                    symbol=symbol,
                    trade_date=next_bar.trade_date,
                    signal_at_ms=bar.timestamp_ms,
                    signal=signal,
                    risk_multiplier=risk_multiplier,
                    market_regime=regime_label,
                )
            )

    cash = config.starting_cash_rial
    positions: dict[str, _OpenPosition] = {}
    trades: list[PaperTrade] = []
    equity_curve: list[EquityPoint] = []
    day_start_equity: dict[int, float] = {}
    day_entries: dict[int, int] = {}
    symbols_traded: set[tuple[int, str]] = set()
    daily_halted: set[int] = set()
    total_drawdown_halted = False
    peak_equity = config.starting_cash_rial
    max_drawdown = 0.0
    current_day: int | None = None

    def close_position(
        position: _OpenPosition,
        exit_reference: float,
        exit_at_ms: int,
        reason: str,
    ) -> None:
        nonlocal cash
        effective_sell = config.costs.effective_sell_price(exit_reference)
        proceeds = position.quantity * effective_sell * (1.0 - config.costs.sell_fee_rate)
        cash += proceeds
        gross_pnl = (
            exit_reference - position.entry_reference_price
        ) * position.quantity
        net_pnl = proceeds - position.entry_cost_rial
        fees_slippage = gross_pnl - net_pnl
        net_return = (
            net_pnl / position.entry_cost_rial * 100.0
            if position.entry_cost_rial else 0.0
        )
        trades.append(PaperTrade(
            symbol=position.symbol,
            trade_date=position.trade_date,
            signal_at_ms=position.signal_at_ms,
            entry_at_ms=position.entry_at_ms,
            exit_at_ms=exit_at_ms,
            quantity=position.quantity,
            entry_reference_price=position.entry_reference_price,
            exit_reference_price=exit_reference,
            stop_price=position.stop_price,
            target_price=position.target_price,
            exit_reason=reason,
            gross_pnl_rial=gross_pnl,
            fees_and_slippage_rial=fees_slippage,
            net_pnl_rial=net_pnl,
            net_return_pct=net_return,
            bars_held=position.bars_held,
        ))
        positions.pop(position.symbol, None)

    for timestamp_ms in sorted(by_timestamp):
        current_bars = by_timestamp[timestamp_ms]
        if not current_bars:
            continue
        observed_days = {bar.trade_date for bar in current_bars.values()}
        if len(observed_days) != 1:
            continue
        trade_date = next(iter(observed_days))
        if current_day != trade_date:
            # Day-only runs flatten at the prior session close. Swing runs carry
            # marked positions overnight and start a fresh daily loss budget.
            if current_day is not None and config.flatten_at_session_end:
                for symbol in list(positions):
                    position = positions[symbol]
                    prior_bar = day_last_bar.get(
                        (position.last_observed_trade_date, symbol)
                    )
                    if prior_bar is not None:
                        position.last_price = prior_bar.candle.close
                        position.last_update_ms = prior_bar.timestamp_ms
                        close_position(
                            position, position.last_price, prior_bar.timestamp_ms,
                            "SESSION_END",
                        )
            current_day = trade_date
            day_start_equity[trade_date] = _mark_equity(cash, positions, config)
            day_entries[trade_date] = 0

        # Update existing positions and exits before considering new entries.
        for symbol in list(positions):
            bar = current_bars.get(symbol)
            if bar is None:
                continue
            position = positions[symbol]
            crossed_session = bar.trade_date != position.last_observed_trade_date

            # Daily OHLC data and the first tick bar of a new session expose the
            # opening price. Stop/target gaps must fill at the open, not at the
            # old trigger price.
            if crossed_session and bar.candle.open is not None:
                if bar.candle.open <= position.stop_price:
                    position.last_price = bar.candle.open
                    position.last_observed_trade_date = bar.trade_date
                    position.last_update_ms = timestamp_ms
                    close_position(position, bar.candle.open, timestamp_ms, "GAP_STOP")
                    continue
                if bar.candle.open >= position.target_price:
                    position.last_price = bar.candle.open
                    position.last_observed_trade_date = bar.trade_date
                    position.last_update_ms = timestamp_ms
                    close_position(position, bar.candle.open, timestamp_ms, "GAP_TARGET")
                    continue

            position.last_price = bar.candle.close
            position.last_observed_trade_date = bar.trade_date
            position.last_update_ms = timestamp_ms
            position.bars_held += 1
            hit_stop = bar.candle.low <= position.stop_price
            hit_target = bar.candle.high >= position.target_price

            if hit_stop and hit_target:
                close_position(position, position.stop_price, timestamp_ms, "STOP_FIRST_BOTH_TOUCHED")
            elif hit_stop:
                close_position(position, position.stop_price, timestamp_ms, "STOP")
            elif hit_target:
                close_position(position, position.target_price, timestamp_ms, "TARGET")
            elif position.bars_held >= config.max_holding_bars:
                close_position(position, bar.candle.close, timestamp_ms, "TIME_EXIT")

        equity = _mark_equity(cash, positions, config)
        daily_pnl = equity - day_start_equity[trade_date]
        daily_loss_room = (
            day_start_equity[trade_date] * config.max_daily_loss_pct + daily_pnl
        )
        if daily_loss_room <= 0:
            daily_halted.add(trade_date)
            for symbol in list(positions):
                position = positions[symbol]
                close_position(position, position.last_price, timestamp_ms, "DAILY_LOSS_STOP")

        equity = _mark_equity(cash, positions, config)
        peak_equity = max(peak_equity, equity)
        current_total_drawdown = (
            (peak_equity - equity) / peak_equity if peak_equity else 0.0
        )
        if current_total_drawdown >= config.max_total_drawdown_pct:
            total_drawdown_halted = True
            for symbol in list(positions):
                position = positions[symbol]
                close_position(
                    position, position.last_price, timestamp_ms,
                    "MAX_TOTAL_DRAWDOWN_STOP",
                )

        candidates = sorted(
            candidates_by_timestamp.get(timestamp_ms, []),
            key=lambda item: (
                -item.signal.score,
                -(item.signal.expected_net_edge_pct or 0.0),
                -(current_bars.get(item.symbol).value_delta if current_bars.get(item.symbol) else 0),
                item.symbol,
            ),
        )

        for candidate in candidates:
            symbol = candidate.symbol
            bar = current_bars.get(symbol)
            if bar is None or bar.trade_date != trade_date:
                continue
            if trade_date in daily_halted or total_drawdown_halted:
                continue
            if symbol in positions or (trade_date, symbol) in symbols_traded:
                continue
            if day_entries[trade_date] >= config.max_orders_per_day:
                break
            if len(positions) >= config.max_open_positions:
                break

            signal = candidate.signal
            stop_distance = float(signal.entry_price) - float(signal.stop_price)
            target_distance = float(signal.target_price) - float(signal.entry_price)
            atr_estimate = stop_distance / 1.5 if stop_distance > 0 else 0.0
            entry_reference = bar.candle.open if bar.candle.open is not None else bar.candle.close
            if atr_estimate <= 0 or abs(entry_reference - float(signal.entry_price)) > (
                config.max_entry_gap_atr * atr_estimate
            ):
                continue

            stop_price = entry_reference - stop_distance
            target_price = entry_reference + target_distance
            equity = _mark_equity(cash, positions, config)
            gross_exposure = sum(
                position.quantity * position.last_price for position in positions.values()
            )
            daily_pnl = equity - day_start_equity[trade_date]
            daily_loss_room = (
                day_start_equity[trade_date] * config.max_daily_loss_pct + daily_pnl
            )
            quantity, entry_cost = _size_position(
                entry_reference=entry_reference,
                stop_price=stop_price,
                equity=equity,
                cash=cash,
                gross_exposure=gross_exposure,
                config=config,
                daily_loss_room=daily_loss_room,
                risk_multiplier=candidate.risk_multiplier,
            )
            if quantity <= 0:
                continue

            cash -= entry_cost
            position = _OpenPosition(
                symbol=symbol,
                trade_date=trade_date,
                signal_at_ms=candidate.signal_at_ms,
                entry_at_ms=timestamp_ms,
                quantity=quantity,
                entry_reference_price=entry_reference,
                entry_cost_rial=entry_cost,
                stop_price=stop_price,
                target_price=target_price,
                last_price=entry_reference,
                bars_held=1,
                last_observed_trade_date=trade_date,
                last_update_ms=timestamp_ms,
            )
            positions[symbol] = position
            symbols_traded.add((trade_date, symbol))
            day_entries[trade_date] += 1

            # Entry is modeled at the next bar's open. Its remaining intrabar
            # range must still be checked; otherwise same-bar stops/targets are
            # missed and the result can become materially optimistic.
            hit_stop = bar.candle.low <= position.stop_price
            hit_target = bar.candle.high >= position.target_price
            if hit_stop and hit_target:
                close_position(position, position.stop_price, timestamp_ms, "STOP_FIRST_BOTH_TOUCHED")
            elif hit_stop:
                close_position(position, position.stop_price, timestamp_ms, "STOP")
            elif hit_target:
                close_position(position, position.target_price, timestamp_ms, "TARGET")
            elif position.bars_held >= config.max_holding_bars:
                close_position(position, bar.candle.close, timestamp_ms, "TIME_EXIT")

        equity = _mark_equity(cash, positions, config)
        peak_equity = max(peak_equity, equity)
        drawdown = (peak_equity - equity) / peak_equity * 100.0 if peak_equity else 0.0
        max_drawdown = max(max_drawdown, drawdown)
        equity_curve.append(EquityPoint(timestamp_ms, equity, drawdown))

    # End-of-sample liquidation is required for a realized final equity value.
    # In multi-session runs, use the most recent mark actually observed for the
    # position rather than the close of its original entry session.
    for symbol in list(positions):
        position = positions[symbol]
        close_position(
            position,
            position.last_price,
            position.last_update_ms or position.entry_at_ms,
            "SESSION_END" if config.flatten_at_session_end else "END_OF_SAMPLE",
        )

    final_equity = cash
    total_net = final_equity - config.starting_cash_rial
    winners = sum(1 for trade in trades if trade.net_pnl_rial > 0)
    losers = sum(1 for trade in trades if trade.net_pnl_rial < 0)
    gross_wins = sum(trade.net_pnl_rial for trade in trades if trade.net_pnl_rial > 0)
    gross_losses = -sum(trade.net_pnl_rial for trade in trades if trade.net_pnl_rial < 0)
    profit_factor = gross_wins / gross_losses if gross_losses > 0 else None
    win_rate = winners / len(trades) * 100.0 if trades else 0.0
    total_return = total_net / config.starting_cash_rial * 100.0

    input_qualities = {
        bar.quality
        for bars in bars_by_symbol.values()
        for bar in bars
    }
    if input_qualities == {"NATIVE_TSETMC_TICK_AGGREGATED_1M"}:
        data_quality = "NATIVE_TSETMC_TICK_AGGREGATED_1M"
    elif input_qualities == {"NATIVE_TSETMC_ADJUSTED_DAILY_OHLC"}:
        data_quality = "NATIVE_TSETMC_ADJUSTED_DAILY_OHLC"
    elif input_qualities == {"SAMPLED_POINT_TO_POINT_NOT_NATIVE_OHLC"}:
        data_quality = "SAMPLED_POINT_TO_POINT_NOT_NATIVE_OHLC"
    else:
        data_quality = "MIXED_OR_UNVERIFIED_BAR_QUALITY"

    return BacktestResult(
        starting_cash_rial=config.starting_cash_rial,
        final_equity_rial=final_equity,
        net_pnl_rial=total_net,
        total_return_pct=total_return,
        trade_count=len(trades),
        winning_trades=winners,
        losing_trades=losers,
        win_rate_pct=win_rate,
        profit_factor=profit_factor,
        max_drawdown_pct=max_drawdown,
        trades=tuple(trades),
        equity_curve=tuple(equity_curve),
        data_quality=data_quality,
    )

"""Conservative transaction-cost model for Iranian listed equities."""
from __future__ import annotations

from dataclasses import dataclass
from math import ceil, isfinite


@dataclass(frozen=True)
class EquityExecutionCosts:
    buy_fee_rate: float = 0.003712
    sell_fee_rate: float = 0.008812
    buy_slippage_bps: float = 15.0
    sell_slippage_bps: float = 15.0
    min_online_buy_order_value_rial: int = 5_000_000

    def validate(self) -> None:
        rates = (
            self.buy_fee_rate,
            self.sell_fee_rate,
            self.buy_slippage_bps,
            self.sell_slippage_bps,
        )
        if not all(isfinite(float(value)) and value >= 0 for value in rates):
            raise ValueError("execution-cost inputs must be finite and non-negative")
        if self.buy_fee_rate >= 0.1 or self.sell_fee_rate >= 0.1:
            raise ValueError("fee rate is outside the supported sanity range")
        if self.buy_slippage_bps > 1000 or self.sell_slippage_bps > 1000:
            raise ValueError("slippage assumption is outside the supported sanity range")
        if self.min_online_buy_order_value_rial < 0:
            raise ValueError("minimum order value cannot be negative")

    @property
    def buy_slippage_rate(self) -> float:
        return self.buy_slippage_bps / 10_000.0

    @property
    def sell_slippage_rate(self) -> float:
        return self.sell_slippage_bps / 10_000.0

    @property
    def estimated_round_trip_cost_rate(self) -> float:
        """Approximate cost relative to entry notional, before price movement."""
        self.validate()
        entry_factor = (1.0 + self.buy_slippage_rate) * (1.0 + self.buy_fee_rate)
        exit_factor = (1.0 - self.sell_slippage_rate) * (1.0 - self.sell_fee_rate)
        return entry_factor / exit_factor - 1.0

    def effective_buy_price(self, reference_price: float) -> float:
        self.validate()
        if not isfinite(reference_price) or reference_price <= 0:
            raise ValueError("reference price must be finite and positive")
        return reference_price * (1.0 + self.buy_slippage_rate)

    def effective_sell_price(self, reference_price: float) -> float:
        self.validate()
        if not isfinite(reference_price) or reference_price <= 0:
            raise ValueError("reference price must be finite and positive")
        return reference_price * (1.0 - self.sell_slippage_rate)

    def break_even_sell_price(self, buy_reference_price: float) -> float:
        """Raw market price required at exit to break even after fees/slippage."""
        buy_cost = self.effective_buy_price(buy_reference_price) * (1.0 + self.buy_fee_rate)
        sell_factor = (1.0 - self.sell_slippage_rate) * (1.0 - self.sell_fee_rate)
        if sell_factor <= 0:
            raise ValueError("invalid sell-side cost factor")
        return buy_cost / sell_factor

    def net_pnl(self, quantity: int, buy_reference_price: float, sell_reference_price: float) -> float:
        if quantity <= 0:
            raise ValueError("quantity must be positive")
        effective_buy = self.effective_buy_price(buy_reference_price)
        effective_sell = self.effective_sell_price(sell_reference_price)
        cost = quantity * effective_buy * (1.0 + self.buy_fee_rate)
        proceeds = quantity * effective_sell * (1.0 - self.sell_fee_rate)
        return proceeds - cost

    def minimum_buy_quantity(self, price: float) -> int:
        self.validate()
        if not isfinite(price) or price <= 0:
            raise ValueError("price must be finite and positive")
        if self.min_online_buy_order_value_rial == 0:
            return 1
        return ceil(self.min_online_buy_order_value_rial / price)

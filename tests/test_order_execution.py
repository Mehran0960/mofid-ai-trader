import json
import unittest
from datetime import datetime, timezone, timedelta

from mofid.order_execution import (
    EasyTraderOrderGateway,
    LiveTradingDisabled,
    OrderDraft,
    OrderSubmissionRejected,
    OrderSubmissionUncertain,
    PortfolioRiskState,
    RiskProfile,
    build_order_payload,
    evaluate_order,
)


TZ = timezone(timedelta(hours=3, minutes=30))
NOW = datetime(2026, 12, 6, 10, 0, 0, tzinfo=TZ)


def portfolio(**kwargs):
    base = dict(
        equity_rial=100_000_000,
        available_cash_rial=100_000_000,
        gross_exposure_rial=0,
        current_symbol_value_rial=0,
        daily_loss_pct=0.0,
        peak_drawdown_pct=0.0,
    )
    base.update(kwargs)
    return PortfolioRiskState(**base)


def draft(**kwargs):
    base = dict(
        side="BUY",
        isin="IR0TEST00001",
        symbol_name="نمونه",
        asset_class="equity",
        price=10_000,
        stop_price=9_500,
        commission_rate=0.0037,
        low_allowed_price=9_000,
        high_allowed_price=11_000,
        min_quantity=1,
        max_quantity=100_000,
        requested_quantity=10_000,
        is_active=True,
        available_holding_quantity=0,
        open_sell_quantity=0,
    )
    base.update(kwargs)
    return OrderDraft(**base)


class OrderExecutionTests(unittest.TestCase):
    def test_buy_quantity_is_capped_by_risk_cash_position_and_reserve(self):
        p = portfolio()
        result = evaluate_order(draft(), p, now=NOW)
        self.assertTrue(result.allowed)
        self.assertEqual(result.reason, "BUY_RISK_GATES_PASSED")
        self.assertLessEqual(result.max_loss_rial, 500_000)
        self.assertLessEqual(result.notional_rial, 35_000_000)
        self.assertLessEqual(result.notional_rial, 85_000_000)

    def test_drawdown_and_daily_loss_block_new_buys(self):
        self.assertEqual(
            evaluate_order(draft(), portfolio(peak_drawdown_pct=20), now=NOW).reason,
            "TOTAL_DRAWDOWN_CIRCUIT_BREAKER",
        )
        self.assertEqual(
            evaluate_order(draft(), portfolio(daily_loss_pct=1.5), now=NOW).reason,
            "DAILY_LOSS_CIRCUIT_BREAKER",
        )

    def test_sell_is_allowed_to_reduce_risk_during_loss_limits(self):
        sell = draft(
            side="SELL",
            requested_quantity=100,
            available_holding_quantity=200,
            open_sell_quantity=50,
            price=100_000,
            low_allowed_price=90_000,
            high_allowed_price=110_000,
            stop_price=None,
        )
        p = portfolio(daily_loss_pct=2.0, peak_drawdown_pct=25)
        result = evaluate_order(sell, p, now=NOW)
        self.assertTrue(result.allowed)
        self.assertEqual(result.quantity, 100)

    def test_sell_cannot_exceed_available_position_less_open_orders(self):
        sell = draft(side="SELL", requested_quantity=100, available_holding_quantity=100, open_sell_quantity=50, stop_price=None)
        result = evaluate_order(sell, portfolio(), now=NOW)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "SELL_QUANTITY_EXCEEDS_AVAILABLE_HOLDINGS")

    def test_leverage_and_unverified_asset_classes_are_excluded(self):
        for asset in ("commodity", "energy", "instrument_specific", "fund_other"):
            result = evaluate_order(draft(asset_class=asset), portfolio(), now=NOW)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, "ASSET_CLASS_NOT_ENABLED_FOR_CASH_TRADING")

    def test_inactive_or_out_of_band_symbols_are_blocked(self):
        self.assertEqual(evaluate_order(draft(is_active=False), portfolio(), now=NOW).reason, "INACTIVE_SYMBOL")
        self.assertEqual(evaluate_order(draft(price=12_000), portfolio(), now=NOW).reason, "PRICE_OUTSIDE_DAILY_LIMIT")

    def test_unknown_commission_and_missing_stop_fail_closed(self):
        self.assertEqual(evaluate_order(draft(commission_rate=None), portfolio(), now=NOW).reason, "COMMISSION_NOT_CONFIRMED")
        self.assertEqual(evaluate_order(draft(stop_price=None), portfolio(), now=NOW).reason, "INVALID_OR_MISSING_STOP")

    def test_buy_order_requires_15_percent_cash_reserve_and_five_million_notional(self):
        p = portfolio(available_cash_rial=10_000_000)
        result = evaluate_order(draft(requested_quantity=1000), p, now=NOW)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "RISK_CASH_OR_EXPOSURE_LIMIT_TOO_SMALL")

    def test_payload_uses_captured_buy_and_sell_side_codes(self):
        buy = evaluate_order(draft(), portfolio(), now=NOW)
        buy_payload = build_order_payload(draft(), buy, now=NOW)
        self.assertEqual(buy_payload["order"]["side"], 0)

        sell_draft = draft(
            side="SELL",
            requested_quantity=10,
            available_holding_quantity=10,
            price=510_000,
            low_allowed_price=500_000,
            high_allowed_price=520_000,
            stop_price=None,
        )
        sell = evaluate_order(sell_draft, portfolio(), now=NOW)
        sell_payload = build_order_payload(sell_draft, sell, now=NOW)
        self.assertEqual(sell_payload["order"]["side"], 1)
        self.assertLess(sell_payload["order"]["totalValue"], sell.quantity * sell_draft.price)

    def test_gateway_does_not_submit_when_live_disabled(self):
        class FakeContext:
            def post(self, *args, **kwargs):
                raise AssertionError("must not submit")

            def get(self, *args, **kwargs):
                raise AssertionError("must not query")

        dec = evaluate_order(draft(), portfolio(), now=NOW)
        gateway = EasyTraderOrderGateway(FakeContext(), "t" * 100, live_enabled=False)
        with self.assertRaises(LiveTradingDisabled):
            gateway.submit(draft(), dec, now=NOW, dry_run=False)
        dry = gateway.submit(draft(), dec, now=NOW, dry_run=True)
        self.assertEqual(dry["status"], "DRY_RUN")

    def test_gateway_submits_once_and_verifies_order_id(self):
        class Resp:
            def __init__(self, payload, status=200):
                self.status = status
                self.payload = payload

            def json(self):
                return self.payload

        class FakeContext:
            def __init__(self):
                self.posts = 0
                self.gets = 0

            def get(self, url, **kwargs):
                self.gets += 1
                return Resp({"orders": [] if self.gets == 1 else [{"id": "ORDER1"}]})

            def post(self, url, **kwargs):
                self.posts += 1
                return Resp({"isSuccessful": True, "id": "ORDER1"})

        dec = evaluate_order(draft(), portfolio(), now=NOW)
        context = FakeContext()
        gateway = EasyTraderOrderGateway(context, "t" * 100, live_enabled=True)
        result = gateway.submit(draft(), dec, now=NOW, dry_run=False)
        self.assertEqual(result["status"], "BROKER_ORDER_CONFIRMED")
        self.assertEqual(context.posts, 1)
        self.assertEqual(context.gets, 2)

    def test_gateway_blocks_duplicate_or_unknown_open_order_before_post(self):
        class Resp:
            status = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        class ExistingOrderContext:
            def __init__(self, state):
                self.state = state
                self.posts = 0

            def get(self, url, **kwargs):
                return Resp({
                    "orders": [{
                        "id": "OLD",
                        "symbolIsin": "IR0TEST00001",
                        "side": 0,
                        "orderState": self.state,
                    }]
                })

            def post(self, url, **kwargs):
                self.posts += 1
                return Resp({"isSuccessful": True, "id": "NEW"})

        dec = evaluate_order(draft(), portfolio(), now=NOW)
        for state in (6, 8, None):
            ctx = ExistingOrderContext(state)
            gateway = EasyTraderOrderGateway(ctx, "t" * 100, live_enabled=True)
            with self.assertRaises(OrderSubmissionRejected):
                gateway.submit(draft(), dec, now=NOW, dry_run=False)
            self.assertEqual(ctx.posts, 0)

        # A clearly cancelled order must not block a new one.
        ctx = ExistingOrderContext(3)
        gateway = EasyTraderOrderGateway(ctx, "t" * 100, live_enabled=True)
        reads = {"count": 0}
        def cancelled_then_new(*args, **kwargs):
            reads["count"] += 1
            old = {"id":"OLD","symbolIsin":"IR0TEST00001","side":0,"orderState":3}
            if reads["count"] == 1:
                return Resp({"orders": [old]})
            return Resp({"orders": [old, {"id":"NEW","symbolIsin":"IR0TEST00001","side":0,"orderState":6}]})
        ctx.get = cancelled_then_new
        result = gateway.submit(draft(), dec, now=NOW, dry_run=False)
        self.assertEqual(result["status"], "BROKER_ORDER_CONFIRMED")
        self.assertEqual(ctx.posts, 1)


    def test_gateway_does_not_retry_rejected_or_unconfirmed_orders(self):
        class Resp:
            status = 200

            def __init__(self, payload):
                self.payload = payload

            def json(self):
                return self.payload

        class RejectContext:
            def __init__(self):
                self.posts = 0

            def get(self, url, **kwargs):
                return Resp({"orders": []})

            def post(self, url, **kwargs):
                self.posts += 1
                return Resp({"isSuccessful": False, "omsError": [{"code": 8006}]})

        dec = evaluate_order(draft(), portfolio(), now=NOW)
        reject = RejectContext()
        gateway = EasyTraderOrderGateway(reject, "t" * 100, live_enabled=True)
        with self.assertRaises(OrderSubmissionRejected):
            gateway.submit(draft(), dec, now=NOW, dry_run=False)
        self.assertEqual(reject.posts, 1)

        class UncertainContext(RejectContext):
            def post(self, url, **kwargs):
                self.posts += 1
                return Resp({"isSuccessful": True, "id": "ORDER2"})

            def get(self, url, **kwargs):
                return Resp({"orders": []})

        uncertain = UncertainContext()
        gateway = EasyTraderOrderGateway(uncertain, "t" * 100, live_enabled=True)
        with self.assertRaises(OrderSubmissionUncertain):
            gateway.submit(draft(), dec, now=NOW, dry_run=False)
        self.assertEqual(uncertain.posts, 1)


if __name__ == "__main__":
    unittest.main()

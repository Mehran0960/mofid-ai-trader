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
    has_open_order_for_symbol,
    has_any_active_or_unknown_order_for_isin,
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

    def test_daily_order_cap_blocks_new_buys_but_not_risk_reducing_sells(self):
        self.assertEqual(
            evaluate_order(draft(), portfolio(orders_today=2), now=NOW).reason,
            "MAX_ORDERS_PER_DAY",
        )
        sell = draft(
            side="SELL", requested_quantity=100,
            available_holding_quantity=100, price=100_000,
            low_allowed_price=90_000, high_allowed_price=110_000,
            stop_price=None,
        )
        result = evaluate_order(sell, portfolio(orders_today=2), now=NOW)
        self.assertTrue(result.allowed)
        self.assertEqual(result.reason, "SELL_EXIT_ALLOWED")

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

    def test_extended_funds_can_be_ordered_through_18_and_not_after(self):
        before_close = NOW.replace(hour=17, minute=59)
        at_close = NOW.replace(hour=18, minute=0)
        after_close = NOW.replace(hour=18, minute=1)

        before = evaluate_order(
            draft(asset_class="extended_fund"), portfolio(), now=before_close
        )
        at = evaluate_order(
            draft(asset_class="extended_fund"), portfolio(), now=at_close
        )
        after = evaluate_order(
            draft(asset_class="extended_fund"), portfolio(), now=after_close
        )
        equity_after_close = evaluate_order(
            draft(asset_class="equity"), portfolio(), now=before_close
        )

        self.assertTrue(before.allowed)
        self.assertTrue(at.allowed)
        self.assertFalse(after.allowed)
        self.assertEqual(after.reason, "MARKET_SESSION_CLOSED")
        self.assertFalse(equity_after_close.allowed)
        self.assertEqual(equity_after_close.reason, "MARKET_SESSION_CLOSED")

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

    def test_open_orders_for_symbol_block_any_side_and_unknown_state(self):
        active_buy = {"orderId":"1","symbolIsin":"IRTEST00001","side":0,"state":6}
        active_sell = {"orderId":"2","symbolIsin":"IRTEST00001","side":1,"state":6}
        unknown = {"orderId":"3","symbolIsin":"IRTEST00001","side":0,"state":"UNKNOWN"}
        terminal = {"orderId":"4","symbolIsin":"IRTEST00001","side":1,"state":3}
        other = {"orderId":"5","symbolIsin":"IROTHER00001","side":0,"state":6}
        self.assertTrue(has_open_order_for_symbol([active_buy], isin="IRTEST00001"))
        self.assertTrue(has_open_order_for_symbol([active_sell], isin="IRTEST00001"))
        self.assertTrue(has_open_order_for_symbol([unknown], isin="IRTEST00001"))
        self.assertFalse(has_open_order_for_symbol([terminal, other], isin="IRTEST00001"))
        self.assertTrue(has_open_order_for_symbol([{"malformed": True}], isin="IRTEST00001"))

    def test_combined_online_and_offline_order_guard_blocks_same_isin(self):
        online = []
        offline = [{
            "draft_id": "draft-1",
            "symbol_isin": "IR0TEST00001",
            "side": "0",
            "state": "9",
            "draft_state": "9",
            "volume": 91,
        }]
        self.assertTrue(has_any_active_or_unknown_order_for_isin(
            online, offline, isin="IR0TEST00001",
            online_list_available=True, offline_list_available=True,
        ))

    def test_combined_order_guard_allows_different_isin_only_when_both_lists_are_verified(self):
        offline = [{"draft_id":"draft-2","symbol_isin":"IROTHER00001","side":"0","state":"9"}]
        self.assertFalse(has_any_active_or_unknown_order_for_isin(
            [], offline, isin="IR0TEST00001",
            online_list_available=True, offline_list_available=True,
        ))
        self.assertTrue(has_any_active_or_unknown_order_for_isin(
            [], offline, isin="IR0TEST00001",
            online_list_available=True, offline_list_available=False,
        ))

    def test_combined_order_guard_blocks_unknown_rows_and_missing_isin(self):
        self.assertTrue(has_any_active_or_unknown_order_for_isin(
            [], [{"draft_id":"draft-3","side":"0"}], isin="IR0TEST00001",
            online_list_available=True, offline_list_available=True,
        ))
        self.assertTrue(has_any_active_or_unknown_order_for_isin(
            [], [None], isin="IR0TEST00001",
            online_list_available=True, offline_list_available=True,
        ))
        self.assertTrue(has_any_active_or_unknown_order_for_isin(
            None, [], isin="IR0TEST00001",
            online_list_available=True, offline_list_available=True,
        ))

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

    def test_mts_http_gateway_is_locked_even_if_live_flag_is_true(self):
        class FakeContext:
            def post(self, *args, **kwargs):
                raise AssertionError("MTS HTTP live submission must stay locked")

            def get(self, *args, **kwargs):
                raise AssertionError("MTS HTTP order reads are not part of UI execution")

        dec = evaluate_order(draft(), portfolio(), now=NOW)
        gateway = EasyTraderOrderGateway(FakeContext(), "t" * 100, live_enabled=True)
        with self.assertRaises(LiveTradingDisabled):
            gateway.submit(draft(), dec, now=NOW, dry_run=False)
        dry = gateway.submit(draft(), dec, now=NOW, dry_run=True)
        self.assertEqual(dry["status"], "DRY_RUN")
        self.assertFalse(dry["broker_order_verified"])


    def test_offline_order_risk_gate_allows_after_hours_but_online_does_not(self):
        after_hours = datetime(2026, 12, 6, 2, 0, 0, tzinfo=TZ)
        online = evaluate_order(draft(), portfolio(), now=after_hours)
        offline = evaluate_order(draft(), portfolio(), now=after_hours, channel="offline")
        self.assertFalse(online.allowed)
        self.assertEqual(online.reason, "MARKET_SESSION_CLOSED")
        self.assertTrue(offline.allowed)
        self.assertEqual(offline.reason, "BUY_RISK_GATES_PASSED")

    def test_unknown_order_channel_is_rejected(self):
        result = evaluate_order(draft(), portfolio(), now=NOW, channel="automatic")
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "INVALID_ORDER_CHANNEL")


if __name__ == "__main__":
    unittest.main()

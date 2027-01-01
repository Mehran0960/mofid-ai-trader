import unittest
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

from mofid.auto_order_broker_snapshot import (
    BrokerSnapshotError,
    MofidBrokerSession,
    parse_market_data_row,
    minimum_notional_for_instrument,
    parse_portfolio_holding_quantities,
    parse_online_orders,
    parse_offline_orders,
)


class BrokerSnapshotParserTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
        self.headers = {"date": format_datetime(self.now, usegmt=True), "age": "0"}

    def market_payload(self):
        return [{
            "symbolIsin": "IRO3AYAR0001",
            "lowAllowedPrice": 90000,
            "highAllowedPrice": 110000,
            "minValidBuyVolume": 1,
            "maxValidBuyVolume": 1000,
            "priceTickSize": 100,
            "bestSellPrice": 100100,
            "bestBuyPrice": 100000,
        }]

    def test_exact_fresh_marketdata_row_is_parsed(self):
        result = parse_market_data_row(
            self.market_payload(),
            isin="IRO3AYAR0001",
            headers=self.headers,
            now=self.now,
        )
        self.assertEqual(90000, result["low_allowed_price_rial"])
        self.assertEqual(110000, result["high_allowed_price_rial"])
        self.assertEqual(100100, result["broker_reference_buy_price_rial"])
        self.assertEqual("2027-01-01T10:00:00+00:00", result["observed_at"])

    def test_stale_or_missing_http_date_blocks_quote(self):
        stale_headers = {
            "date": format_datetime(self.now - timedelta(seconds=30), usegmt=True),
            "age": "0",
        }
        with self.assertRaisesRegex(BrokerSnapshotError, "BROKER_QUOTE_STALE_OR_FUTURE"):
            parse_market_data_row(
                self.market_payload(),
                isin="IRO3AYAR0001",
                headers=stale_headers,
                now=self.now,
            )
        with self.assertRaisesRegex(BrokerSnapshotError, "BROKER_QUOTE_HTTP_DATE_MISSING"):
            parse_market_data_row(
                self.market_payload(),
                isin="IRO3AYAR0001",
                headers={},
                now=self.now,
            )

    def test_bounded_offline_market_data_age_and_instrument_minimums(self):
        stale_headers = {
            "date": format_datetime(self.now - timedelta(hours=12), usegmt=True),
            "age": "0",
        }
        result = parse_market_data_row(
            self.market_payload(),
            isin="IRO3AYAR0001",
            headers=stale_headers,
            now=self.now,
            max_age_seconds=72 * 60 * 60,
            minimum_notional_rial=1_000_000,
        )
        self.assertEqual(1_000_000, result["minimum_notional_rial"])
        with self.assertRaisesRegex(BrokerSnapshotError, "BROKER_QUOTE_STALE_OR_FUTURE"):
            parse_market_data_row(
                self.market_payload(),
                isin="IRO3AYAR0001",
                headers=stale_headers,
                now=self.now,
                max_age_seconds=15,
            )

    def test_held_portfolio_asset_uses_100k_minimum_even_for_base_market(self):
        self.assertEqual(
            1_000_000,
            minimum_notional_for_instrument(
                "equity", "بازار پایه فرابورس", held_in_portfolio=True
            ),
        )
        self.assertEqual(
            50_000_000,
            minimum_notional_for_instrument("equity", "بازار پایه فرابورس"),
        )

    def test_held_portfolio_asset_uses_100k_minimum_for_all_current_holdings(self):
        self.assertEqual(
            1_000_000,
            minimum_notional_for_instrument("equity", held_in_portfolio=True),
        )
        self.assertEqual(
            1_000_000,
            minimum_notional_for_instrument(
                "equity", "بازار پایه فرابورس", held_in_portfolio=True
            ),
        )

    def test_portfolio_holdings_map_exact_symbol_to_unique_isin(self):
        result = parse_portfolio_holding_quantities(
            {"items":[{"symbolName":"صندوق نمونه","asset":12}]},
            [{"symbolIsin":"IRO1FUND0001","symbolName":"صندوق نمونه"}],
        )
        self.assertEqual({"IRO1FUND0001":12}, result)

    def test_portfolio_holdings_reject_ambiguous_symbol_mapping(self):
        with self.assertRaisesRegex(BrokerSnapshotError, "PORTFOLIO_SYMBOL_TO_ISIN_NOT_UNIQUE"):
            parse_portfolio_holding_quantities(
                {"items":[{"symbolName":"نمونه","asset":12}]},
                [
                    {"symbolIsin":"IRO1FUND0001","symbolName":"نمونه"},
                    {"symbolIsin":"IRO1FUND0002","symbolName":"نمونه"},
                ],
            )

    def test_offline_market_data_can_be_older_than_any_wall_clock_ttl(self):
        stale_headers = {
            "date": format_datetime(self.now - timedelta(days=10), usegmt=True),
            "age": "0",
        }
        result = parse_market_data_row(
            self.market_payload(),
            isin="IRO3AYAR0001",
            headers=stale_headers,
            now=self.now,
            max_age_seconds=None,
            minimum_notional_rial=1_000_000,
        )
        self.assertEqual(10 * 24 * 60 * 60, result["quote_age_seconds"])

    def test_market_class_specific_minimum_notional(self):
        self.assertEqual(1_000_000, minimum_notional_for_instrument("gold_silver"))
        self.assertEqual(
            1_000_000,
            minimum_notional_for_instrument("fixed_income", "صندوق درآمد ثابت"),
        )
        self.assertEqual(5_000_000, minimum_notional_for_instrument("fixed_income", "اوراق خزانه"))
        self.assertEqual(1_000_000, minimum_notional_for_instrument("equity", "صندوق سهامی قابل معامله"))
        self.assertEqual(5_000_000, minimum_notional_for_instrument("equity"))
        self.assertEqual(
            50_000_000,
            minimum_notional_for_instrument("equity", "بازار پایه فرابورس"),
        )

    def test_duplicate_or_unknown_instrument_rows_block(self):
        with self.assertRaisesRegex(BrokerSnapshotError, "BROKER_MARKETDATA_INSTRUMENT_NOT_UNIQUE"):
            parse_market_data_row(
                self.market_payload() * 2,
                isin="IRO3AYAR0001",
                headers=self.headers,
                now=self.now,
            )

    def test_online_order_book_normalizes_open_and_terminal_rows(self):
        payload = {
            "orders": [
                {
                    "orderId": "ord-1", "symbolName": "عیار",
                    "symbolIsin": "IRO3AYAR0001", "side": 0,
                    "orderState": 0, "quantity": 5, "filledQuantity": 2,
                    "price": 100000, "createDateTime": self.now.isoformat(),
                },
                {
                    "orderId": "ord-2", "symbolName": "نماد",
                    "symbolIsin": "IRO3OTHR0001", "side": 1,
                    "orderState": 1, "quantity": 1, "price": 200000,
                    "createDateTime": (self.now - timedelta(days=1)).isoformat(),
                },
            ]
        }
        result = parse_online_orders(payload, now=self.now)
        self.assertTrue(result["verified"])
        self.assertEqual(1, result["open_count"])
        self.assertEqual(1, result["daily_count"])
        self.assertEqual("OPEN", result["rows"][0]["state"])
        self.assertEqual(5, result["rows"][0]["quantity"])
        self.assertEqual(2, result["rows"][0]["filled_quantity"])
        self.assertEqual(3, result["rows"][0]["remaining_quantity"])
        self.assertEqual("FILLED", result["rows"][1]["state"])

    def test_unknown_order_row_fails_closed(self):
        with self.assertRaisesRegex(BrokerSnapshotError, "ONLINE_ORDER_BOOK_HAS_UNPARSEABLE_ROWS"):
            parse_online_orders({
                "orders": [{
                    "orderId": "ord-1", "symbolName": "عیار",
                    "symbolIsin": "IRO3AYAR0001", "side": 0,
                    "orderState": "maybe", "quantity": 2, "price": 100000,
                    "createDateTime": self.now.isoformat(),
                }]
            }, now=self.now)

    def test_offline_order_book_requires_full_identity_and_values(self):
        result = parse_offline_orders([{
            "draft_id": "draft-1", "symbol_isin": "IRO3AYAR0001",
            "side": "0", "price": 100000, "volume": 5, "volume_done": 2,
        }])
        self.assertEqual(1, result["open_count"])
        self.assertEqual("OPEN", result["rows"][0]["state"])
        self.assertEqual(3, result["rows"][0]["remaining_quantity"])
        with self.assertRaisesRegex(BrokerSnapshotError, "OFFLINE_ORDER_BOOK_IDENTITY_UNCERTAIN"):
            parse_offline_orders([{"draft_id": "draft-2", "side": "0"}])


class BrokerAuthorizationCaptureTests(unittest.TestCase):
    class Request:
        def __init__(self, url, authorization):
            self.url = url
            self.headers = {"authorization": authorization}

    def test_context_listener_captures_broker_bearer_only_in_memory(self):
        token = "x" * 650
        session = MofidBrokerSession("user", "password")
        session._capture_authorization(
            self.Request(
                "https://api-mts.orbis.easytrader.ir/easy/api/money",
                "Bearer " + token,
            )
        )
        self.assertEqual(token, session._token)

    def test_context_listener_ignores_other_hosts_and_short_values(self):
        session = MofidBrokerSession("user", "password")
        session._capture_authorization(
            self.Request("https://example.com/api", "Bearer " + "x" * 650)
        )
        self.assertIsNone(session._token)
        session._capture_authorization(
            self.Request(
                "https://api-mts.orbis.easytrader.ir/api",
                "Bearer short",
            )
        )
        self.assertIsNone(session._token)


if __name__ == "__main__":
    unittest.main()

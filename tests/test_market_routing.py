import unittest

from mofid.market_routing import (
    build_easytrader_symbol_index,
    map_smart_money_observations,
    map_tsetmc_universe_to_broker,
    normalise_ticker_name,
)


class MarketRoutingTests(unittest.TestCase):
    def test_persian_name_normalisation_is_conservative(self):
        self.assertEqual(normalise_ticker_name("فولاد "), normalise_ticker_name("فولاد"))
        self.assertEqual(normalise_ticker_name("کگل"), normalise_ticker_name("كگل"))
        self.assertNotEqual(normalise_ticker_name("فولاد"), normalise_ticker_name("فولادح"))

    def test_unique_active_exact_match_gets_isin(self):
        observations = [{"symbol": "فولاد", "ins_code": "123", "signal_state": "ACCUMULATION_WATCH"}]
        catalogue = [{"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True}]
        mapped = map_smart_money_observations(observations, catalogue)
        self.assertEqual(mapped[0]["broker_mapping_status"], "EXACT_ACTIVE_MATCH")
        self.assertEqual(mapped[0]["broker_isin"], "IRO1FOLD0001")

    def test_no_fuzzy_match_is_ever_used(self):
        observations = [{"symbol": "فولادح"}]
        catalogue = [{"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True}]
        mapped = map_smart_money_observations(observations, catalogue)
        self.assertEqual(mapped[0]["broker_mapping_status"], "NO_EXACT_MATCH")
        self.assertIsNone(mapped[0]["broker_isin"])

    def test_session_catalogue_shape_is_active_is_supported(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [{"name": "فولاد", "isin": "IRO1FOLD0001", "is_active": True}],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "EXACT_ACTIVE_MATCH")
        self.assertEqual(mapped[0]["broker_isin"], "IRO1FOLD0001")

    def test_inactive_catalogue_symbol_is_not_order_routable(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [{"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": False}],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "MATCH_NOT_ACTIVE")
        self.assertIsNone(mapped[0]["broker_isin"])

    def test_duplicate_name_is_blocked_even_if_one_entry_is_active(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [
                {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
                {"name": "فولاد ", "isin": "IRO1FOLD0002", "isActive": False},
            ],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "AMBIGUOUS_CATALOGUE_NAME")
        self.assertIsNone(mapped[0]["broker_isin"])

    def test_multiple_active_duplicates_are_blocked(self):
        mapped = map_smart_money_observations(
            [{"symbol": "فولاد"}],
            [
                {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
                {"name": "فولاد", "isin": "IRO1FOLD0002", "isActive": True},
            ],
        )
        self.assertEqual(mapped[0]["broker_mapping_status"], "AMBIGUOUS_ACTIVE_MATCH")

    def test_index_does_not_index_empty_names_or_isins(self):
        self.assertEqual(build_easytrader_symbol_index([
            {"name": "", "isin": "A", "isActive": True},
            {"name": "فولاد", "isin": "", "isActive": True},
        ]), {})


    def test_tsetmc_market_watch_maps_only_exact_unique_active_symbols(self):
        rows = [
            {"lVal18AFC": "فولاد", "insCode": "123456", "qTotCap": 900},
            {"lVal18AFC": "كگل", "insCode": "234567", "qTotCap": 700},
            {"lVal18AFC": "فولادح", "insCode": "345678", "qTotCap": 600},
        ]
        catalogue = [
            {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True, "market_class": "equity"},
            {"name": "کگل", "isin": "IRO1KGOL0001", "isActive": True, "market_class": "equity"},
        ]
        mapped = map_tsetmc_universe_to_broker(rows, catalogue)
        self.assertEqual([item["isin"] for item in mapped], ["IRO1FOLD0001", "IRO1KGOL0001"])
        self.assertEqual(mapped[0]["tsetmc_ins_code"], "123456")
        self.assertEqual(mapped[1]["tsetmc_ins_code"], "234567")

    def test_tsetmc_crosswalk_blocks_ambiguous_or_inactive_broker_names(self):
        rows = [
            {"symbol": "فولاد", "ins_code": "123456", "traded_value": 900},
            {"symbol": "کگل", "ins_code": "234567", "traded_value": 700},
        ]
        catalogue = [
            {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
            {"name": "فولاد ", "isin": "IRO1FOLD0002", "isActive": False},
            {"name": "کگل", "isin": "IRO1KGOL0001", "isActive": False},
        ]
        self.assertEqual(map_tsetmc_universe_to_broker(rows, catalogue), [])

    def test_tsetmc_crosswalk_deduplicates_codes_and_respects_limit(self):
        rows = [
            {"symbol": "فولاد", "ins_code": "123456", "traded_value": 900},
            {"symbol": "فولاد", "ins_code": "123456", "traded_value": 800},
            {"symbol": "کگل", "ins_code": "234567", "traded_value": 700},
        ]
        catalogue = [
            {"name": "فولاد", "isin": "IRO1FOLD0001", "isActive": True},
            {"name": "کگل", "isin": "IRO1KGOL0001", "isActive": True},
        ]
        mapped = map_tsetmc_universe_to_broker(rows, catalogue, limit=1)
        self.assertEqual(len(mapped), 1)
        self.assertEqual(mapped[0]["symbol"], "فولاد")

if __name__ == "__main__":
    unittest.main()

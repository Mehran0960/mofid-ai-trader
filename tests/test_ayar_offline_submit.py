import unittest

from mofid.ayar_offline_draft import _read_ayar_order_constraints, size_ayar_draft
from mofid.ayar_offline_submit import submit_ayar_offline_order_once
from mofid.order_execution import OrderSubmissionUncertain
from mofid.order_form_probe import (
    BUY_PANEL,
    BUY_SUBMIT,
    FORM_SYMBOL,
    PRICE_INPUT,
    QUANTITY_INPUT,
    SEARCH_ITEMS,
    SEARCH_MENU,
    SEARCH_INPUT,
)
from mofid.ui_offline_order_submission import (
    OfflineOrderPreparationError,
    _parse_ui_positive_integer,
    fill_offline_quantity_without_price_change,
    open_offline_order_form_with_prefilled_price,
)

ISIN = "IR0TEST00001"
SYMBOL = "عیار"


class FakeResponse:
    status = 200

    def json(self):
        return {
            "marketData": [{
                "symbolIsin": ISIN,
                "lowAllowedPrice": 600000,
                "highAllowedPrice": 700000,
                "minValidBuyVolume": 1,
                "maxValidBuyVolume": 1000,
                "priceTickSize": 100,
                # The order-limit helper must not treat a market quote field
                # as the user's order price.
                "bestBuyPrice": 999999,
                "lastTradedPrice": 888888,
            }]
        }


class FakeRequest:
    def __init__(self):
        self.last_url = None

    def post(self, url, **kwargs):
        self.last_url = url
        return FakeResponse()


class FakeContext:
    def __init__(self):
        self.request = FakeRequest()


class FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector
        self.first = self

    def nth(self, index):
        return self

    def count(self):
        return 1

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def wait_for(self, state=None, timeout=None):
        return None

    def inner_text(self, timeout=None):
        if self.selector == FORM_SYMBOL:
            return self.page.symbol_name
        if self.selector == "button.order-form-buy-tab":
            return "آفلاین"
        if self.selector == SEARCH_ITEMS:
            return self.page.symbol_name
        return ""

    def get_attribute(self, name):
        if self.selector == SEARCH_ITEMS and name == "data-cy":
            return "search-item-name-" + self.page.symbol_name
        if self.selector == "button.order-form-buy-tab":
            if name == "type":
                return "button"
            if name == "class":
                return (
                    "order-form-buy-tab active"
                    if self.page.offline_active else "order-form-buy-tab"
                )
        return None

    def click(self, timeout=None):
        self.page.events.append(("click", self.selector))
        if self.selector == "button.order-form-buy-tab":
            self.page.offline_active = True

    def fill(self, value):
        self.page.events.append(("fill", self.selector, str(value)))
        self.page.values[self.selector] = str(value)

    def input_value(self):
        return self.page.values.get(self.selector, "")


class FakePage:
    def __init__(self, price="۶۵۳٬۵۰۰"):
        self.url = "https://d.easytrader.ir/"
        self.symbol_name = SYMBOL
        self.events = []
        self.offline_active = False
        self.values = {PRICE_INPUT: price, QUANTITY_INPUT: ""}

    def locator(self, selector):
        return FakeLocator(self, selector)

    def wait_for_timeout(self, ms):
        self.events.append(("wait", ms))


LIMITS = {
    "low_allowed_price": 600000,
    "high_allowed_price": 700000,
    "min_quantity": 1,
    "max_quantity": 1000,
    "price_tick_size": 100,
}


class AyarOfflineSubmitTests(unittest.TestCase):
    def test_ui_price_parser_accepts_persian_digits_and_separators(self):
        self.assertEqual(_parse_ui_positive_integer(
            "۶۵۳٬۵۰۰", error_code="BAD"
        ), 653500)
        self.assertEqual(_parse_ui_positive_integer(
            "653,500", error_code="BAD"
        ), 653500)

    def test_ui_price_parser_rejects_empty_zero_and_ambiguous_decimal(self):
        for value in ("", "۰", "653500.0", "not-a-price"):
            with self.subTest(value=value):
                with self.assertRaises(OfflineOrderPreparationError):
                    _parse_ui_positive_integer(value, error_code="BAD")

    def test_order_limits_reader_does_not_return_quote_price(self):
        context = FakeContext()
        result = _read_ayar_order_constraints(context, "x" * 100, ISIN)
        self.assertEqual(result, LIMITS)
        self.assertTrue(context.request.last_url.endswith("/symbols/api/marketdata/v2"))
        self.assertNotIn("preferred_price_rial", result)
        self.assertNotIn("best_buy_price", result)

    def test_size_uses_prefilled_rial_price_and_one_percent_buffer(self):
        quantity, notional, required = size_ayar_draft(
            budget_toman=200_000,
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=1000,
            price_tick_size=100,
        )
        self.assertEqual((quantity, notional, required), (3, 1_960_500, 1_980_105))

    def test_open_and_fill_never_overwrite_broker_prefilled_price(self):
        page = FakePage()
        selector, price = open_offline_order_form_with_prefilled_price(
            page, side="BUY", symbol_name=SYMBOL
        )
        self.assertEqual(selector, BUY_SUBMIT)
        self.assertEqual(price, 653500)
        self.assertFalse(any(
            event[0] == "fill" and event[1] == PRICE_INPUT
            for event in page.events
        ))

        selector = fill_offline_quantity_without_price_change(
            page, price_rial=price, quantity_value=3,
            low_allowed_price=600000, high_allowed_price=700000,
            min_quantity=1, max_quantity=1000, price_tick_size=100,
        )
        self.assertEqual(selector, BUY_SUBMIT)
        self.assertEqual(page.values[PRICE_INPUT], "۶۵۳٬۵۰۰")
        self.assertEqual(page.values[QUANTITY_INPUT], "3")
        self.assertFalse(any(
            event[0] == "fill" and event[1] == PRICE_INPUT
            for event in page.events
        ))

    def test_submit_once_registers_and_reconciles_exactly_one_new_draft(self):
        page = FakePage()
        result = submit_ayar_offline_order_once(
            page,
            isin=ISIN,
            symbol_name=SYMBOL,
            budget_toman=200_000,
            buying_power_rial=3_000_000,
            constraints=LIMITS,
            before_rows=[],
            pre_submit_validate=lambda price, quantity, required: (
                price == 653500 and quantity == 3 and required == 1980105
            ),
            reconcile=lambda: [{
                "draft_id": "new-draft-1",
                "symbol_isin": ISIN,
                "side": "0",
                "volume": 3,
                "price": 653500,
            }],
        )
        self.assertEqual(result.draft_id, "new-draft-1")
        self.assertEqual((result.price_rial, result.quantity), (653500, 3))
        self.assertEqual(sum(event == ("click", BUY_SUBMIT) for event in page.events), 1)
        self.assertFalse(any(
            event[0] == "fill" and event[1] == PRICE_INPUT
            for event in page.events
        ))

    def test_duplicate_order_blocks_before_any_submit_click(self):
        page = FakePage()
        with self.assertRaisesRegex(RuntimeError, "ACTIVE_AYAR_BUY_ORDER"):
            submit_ayar_offline_order_once(
                page,
                isin=ISIN,
                symbol_name=SYMBOL,
                budget_toman=200_000,
                buying_power_rial=3_000_000,
                constraints=LIMITS,
                before_rows=[{
                    "draft_id": "old-draft",
                    "symbol_isin": ISIN,
                    "side": "0",
                }],
                pre_submit_validate=lambda *args: True,
                reconcile=lambda: [],
            )
        self.assertFalse(any(event == ("click", BUY_SUBMIT) for event in page.events))

    def test_failed_pre_submit_validation_blocks_final_click(self):
        page = FakePage()
        with self.assertRaisesRegex(RuntimeError, "PRE_SUBMIT_REVALIDATION"):
            submit_ayar_offline_order_once(
                page,
                isin=ISIN,
                symbol_name=SYMBOL,
                budget_toman=200_000,
                buying_power_rial=3_000_000,
                constraints=LIMITS,
                before_rows=[],
                pre_submit_validate=lambda *args: False,
                reconcile=lambda: [],
            )
        self.assertFalse(any(event == ("click", BUY_SUBMIT) for event in page.events))

    def test_uncertain_reconciliation_raises_and_never_retries(self):
        page = FakePage()
        with self.assertRaises(OrderSubmissionUncertain):
            submit_ayar_offline_order_once(
                page,
                isin=ISIN,
                symbol_name=SYMBOL,
                budget_toman=200_000,
                buying_power_rial=3_000_000,
                constraints=LIMITS,
                before_rows=[],
                pre_submit_validate=lambda *args: True,
                reconcile=lambda: [],
            )
        self.assertEqual(sum(event == ("click", BUY_SUBMIT) for event in page.events), 1)


if __name__ == "__main__":
    unittest.main()

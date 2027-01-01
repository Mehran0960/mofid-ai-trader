import unittest

from mofid.order_execution import OrderDecision, OrderDraft
from mofid.order_form_probe import (
    BUY_PANEL,
    BUY_SUBMIT,
    FORM_SYMBOL,
    PRICE_INPUT,
    QUANTITY_INPUT,
    SEARCH_ITEMS,
    SELL_PANEL,
    SELL_SUBMIT,
)
from mofid.ui_order_execution import (
    UiOrderPreparationError,
    prepare_ui_order,
)


def sample_draft(**overrides):
    values = dict(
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
        requested_quantity=100,
        is_active=True,
    )
    values.update(overrides)
    return OrderDraft(**values)


def allowed_decision():
    return OrderDecision(
        allowed=True,
        reason="BUY_RISK_GATES_PASSED",
        quantity=100,
        notional_rial=1_000_000,
        max_loss_rial=50_000,
    )


class FakeLocator:
    def __init__(self, page, selector, index=0):
        self.page = page
        self.selector = selector
        self.index = index

    @property
    def first(self):
        return self

    def nth(self, index):
        return FakeLocator(self.page, self.selector, index)

    def count(self):
        if self.selector == SEARCH_ITEMS:
            return 1 if self.page.search_item_exists else 0
        return 1

    def is_visible(self):
        return self.selector != "missing"

    def is_enabled(self):
        return self.selector not in (BUY_SUBMIT, SELL_SUBMIT) or self.page.submit_enabled

    def wait_for(self, state=None, timeout=None):
        return None

    def get_attribute(self, name):
        if self.selector == SEARCH_ITEMS and name == "data-cy":
            return f"search-item-name-{self.page.search_symbol}"
        if self.selector.startswith("button.order-form-") and name == "class":
            return "active"
        return None

    def click(self, timeout=None):
        self.page.clicks.append(self.selector)

    def fill(self, value):
        self.page.fill_calls.append(self.selector)
        self.page.values[self.selector] = str(value)

    def input_value(self):
        return self.page.values.get(self.selector, "")

    def inner_text(self, timeout=None):
        if self.selector == FORM_SYMBOL:
            return self.page.header
        if self.selector.startswith("button.order-form-"):
            return "عادی"
        return ""


class FakeKeyboard:
    def __init__(self):
        self.pressed = []

    def press(self, key):
        self.pressed.append(key)


class FakePage:
    def __init__(self, host="d.easytrader.ir"):
        self.url = f"https://{host}/"
        self.header = "نمونه"
        self.search_symbol = "نمونه"
        self.search_item_exists = True
        self.submit_enabled = True
        self.clicks = []
        self.values = {PRICE_INPUT: "10000"}
        self.fill_calls = []
        self.keyboard = FakeKeyboard()

    def locator(self, selector):
        return FakeLocator(self, selector)

    def wait_for_timeout(self, ms):
        return None


class UiOrderPreparationTests(unittest.TestCase):
    def test_populates_and_verifies_form_without_clicking_submit(self):
        page = FakePage()
        result = prepare_ui_order(page, sample_draft(), allowed_decision())

        self.assertEqual(result.status, "FORM_POPULATED_NOT_SUBMITTED")
        self.assertEqual(result.price, 10_000)
        self.assertEqual(result.quantity, 100)
        self.assertFalse(result.submitted)
        self.assertNotIn(BUY_SUBMIT, page.clicks)
        self.assertNotIn(SELL_SUBMIT, page.clicks)
        self.assertEqual(page.values[PRICE_INPUT], "10000")
        self.assertEqual(page.values[QUANTITY_INPUT], "100")


    def test_preserves_broker_prefilled_online_price_when_requested(self):
        page = FakePage()
        result = prepare_ui_order(
            page, sample_draft(), allowed_decision(),
            preserve_prefilled_price=True,
        )
        self.assertEqual(result.status, "FORM_POPULATED_NOT_SUBMITTED")
        self.assertEqual(page.values[PRICE_INPUT], "10000")
        self.assertNotIn(PRICE_INPUT, page.fill_calls)
        self.assertIn(QUANTITY_INPUT, page.fill_calls)

    def test_prefilled_online_price_mismatch_blocks_without_overwriting(self):
        page = FakePage()
        page.values[PRICE_INPUT] = "9999"
        with self.assertRaisesRegex(UiOrderPreparationError, "PRICE_FIELD_VALUE_MISMATCH"):
            prepare_ui_order(
                page, sample_draft(), allowed_decision(),
                preserve_prefilled_price=True,
            )
        self.assertNotIn(PRICE_INPUT, page.fill_calls)

    def test_risk_block_stops_before_touching_browser(self):
        page = FakePage()
        blocked = OrderDecision(False, "STALE_DATA")
        with self.assertRaises(UiOrderPreparationError):
            prepare_ui_order(page, sample_draft(), blocked)
        self.assertEqual(page.clicks, [])

    def test_unexpected_host_fails_closed(self):
        page = FakePage(host="example.com")
        with self.assertRaises(UiOrderPreparationError):
            prepare_ui_order(page, sample_draft(), allowed_decision())
        self.assertEqual(page.clicks, [])

    def test_exact_symbol_must_be_found(self):
        page = FakePage()
        page.search_symbol = "نمونه دیگر"
        with self.assertRaises(UiOrderPreparationError):
            prepare_ui_order(page, sample_draft(), allowed_decision())

    def test_ticket_header_must_match_requested_symbol(self):
        page = FakePage()
        page.header = "نماد دیگری"
        with self.assertRaises(UiOrderPreparationError):
            prepare_ui_order(page, sample_draft(), allowed_decision())

    def test_disabled_submit_control_blocks_preparation(self):
        page = FakePage()
        page.submit_enabled = False
        with self.assertRaises(UiOrderPreparationError):
            prepare_ui_order(page, sample_draft(), allowed_decision())


if __name__ == "__main__":
    unittest.main()

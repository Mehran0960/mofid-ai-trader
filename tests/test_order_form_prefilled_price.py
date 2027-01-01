import unittest

from mofid.order_form_probe import (
    BUY_PANEL, FORM_SYMBOL, PRICE_INPUT, QUANTITY_INPUT,
    SEARCH_ITEMS, SEARCH_INPUT, SEARCH_MENU,
)
from mofid.ui_offline_order_submission import (
    open_offline_order_form_with_prefilled_price,
    open_online_order_form_with_prefilled_price,
)


class Element:
    def __init__(self, page, selector, *, label="", value="", data_cy="", element_type="button"):
        self.page = page
        self.selector = selector
        self.label = label
        self.value = str(value)
        self.data_cy = data_cy
        self.element_type = element_type
        self.first = self

    def count(self):
        return 1

    def nth(self, _index):
        return self

    def is_visible(self):
        return True

    def is_enabled(self):
        return True

    def wait_for(self, **_kwargs):
        return None

    def inner_text(self, **_kwargs):
        if self.selector == FORM_SYMBOL:
            return self.page.symbol
        if self.selector.startswith("button.order-form-"):
            return self.label
        return self.label

    def get_attribute(self, name):
        if name == "data-cy":
            return self.data_cy
        if name == "type":
            return self.element_type
        if name == "class" and self.selector.startswith("button.order-form-"):
            return "active" if self.page.active_mode == self.label else ""
        return None

    def click(self, **_kwargs):
        if self.selector.startswith("button.order-form-"):
            self.page.active_mode = self.label

    def fill(self, value):
        self.value = str(value)

    def input_value(self):
        return self.value


class Locator:
    def __init__(self, items):
        self.items = items
        self.first = items[0] if items else None

    def count(self):
        return len(self.items)

    def nth(self, index):
        return self.items[index]

    def wait_for(self, **kwargs):
        return self.first.wait_for(**kwargs)

    def fill(self, value):
        return self.first.fill(value)

    def input_value(self):
        return self.first.input_value()


class FakeKeyboard:
    def press(self, _key):
        return None


class FakePage:
    url = "https://d.easytrader.ir/"

    def __init__(self, mode):
        self.symbol = "صنم"
        self.active_mode = "عادی"
        self.keyboard = FakeKeyboard()
        self.controls = {
            SEARCH_MENU: [Element(self, SEARCH_MENU)],
            SEARCH_INPUT: [Element(self, SEARCH_INPUT)],
            SEARCH_ITEMS: [Element(
                self, SEARCH_ITEMS, label="صنم", data_cy="search-item-name-صنم"
            )],
            BUY_PANEL: [Element(self, BUY_PANEL)],
            FORM_SYMBOL: [Element(self, FORM_SYMBOL)],
            PRICE_INPUT: [Element(self, PRICE_INPUT, value="123456")],
            QUANTITY_INPUT: [Element(self, QUANTITY_INPUT, value="")],
            "button.order-form-buy-tab": [
                Element(self, "button.order-form-buy-tab", label=mode),
                Element(self, "button.order-form-buy-tab", label="آفلاین" if mode == "عادی" else "عادی"),
            ],
        }

    def locator(self, selector):
        return Locator(self.controls.get(selector, []))

    def wait_for_timeout(self, _milliseconds):
        return None


class PrefilledOrderPriceTests(unittest.TestCase):
    def test_offline_helper_selects_offline_mode_and_reads_price(self):
        page = FakePage("آفلاین")
        page.active_mode = "عادی"
        submit, price = open_offline_order_form_with_prefilled_price(
            page, side="BUY", symbol_name="صنم"
        )
        self.assertEqual("[data-cy=\"oms-order-form-submit-button-buy\"]", submit)
        self.assertEqual(123456, price)
        self.assertEqual("آفلاین", page.active_mode)
        self.assertEqual("", page.locator(QUANTITY_INPUT).first.input_value())

    def test_online_helper_selects_ordinary_mode_and_reads_price(self):
        page = FakePage("عادی")
        page.active_mode = "آفلاین"
        submit, price = open_online_order_form_with_prefilled_price(
            page, side="BUY", symbol_name="صنم"
        )
        self.assertEqual("[data-cy=\"oms-order-form-submit-button-buy\"]", submit)
        self.assertEqual(123456, price)
        self.assertEqual("عادی", page.active_mode)
        self.assertEqual("", page.locator(QUANTITY_INPUT).first.input_value())


if __name__ == "__main__":
    unittest.main()

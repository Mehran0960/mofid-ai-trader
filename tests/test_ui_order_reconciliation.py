import unittest

from mofid.ui_order_reconciliation import (
    classify_order_status,
    map_order_rows,
    normalise_label,
    parse_number,
)


CATALOGUE = [
    {"name":"فولاد","isin":"IRO1FOLD0001","isActive":True},
    {"name":"کگل","isin":"IRO1KGOL0001","isActive":True},
]


class UiOrderReconciliationTests(unittest.TestCase):
    def test_persian_labels_and_digits_are_normalized(self):
        self.assertEqual(normalise_label("شمارهٔ سفارش"), normalise_label("شماره سفارش"))
        self.assertEqual(parse_number("۱٬۲۳۴"), 1234)
        self.assertEqual(parse_number("١٢٣٤"), 1234)

    def test_partial_order_is_open_and_unknown_status_fails_closed(self):
        self.assertEqual(classify_order_status("بخشی انجام شده"), "OPEN")
        self.assertEqual(classify_order_status("در انتظار ارسال"), "OPEN")
        self.assertEqual(classify_order_status("لغو شده"), "TERMINAL")
        self.assertEqual(classify_order_status("وضعیت نامعلوم"), "UNKNOWN")

    def test_parses_order_rows_and_exact_maps_ticker_to_isin(self):
        headers=["شماره سفارش","نماد","نوع سفارش","وضعیت","تعداد","قیمت","تعداد انجام شده"]
        rows=[
            ["A-100","فولاد","خرید","بخشی انجام شده","100","12000","40"],
            ["A-101","کگل","فروش","لغو شده","50","22000","0"],
        ]
        result=map_order_rows(headers,rows,CATALOGUE)
        self.assertEqual(result["status"],"ORDER_BOOK_READY")
        self.assertEqual(result["open_count"],1)
        self.assertEqual(result["terminal_count"],1)
        self.assertEqual(result["rows"][0]["isin"],"IRO1FOLD0001")
        self.assertEqual(result["rows"][0]["filled_quantity"],40)

    def test_duplicate_order_id_is_treated_as_unknown(self):
        headers=["Order ID","Symbol","Side","Status","Quantity","Price"]
        rows=[
            ["X1","فولاد","BUY","Open","10","100"],
            ["X1","کگل","SELL","Open","5","200"],
        ]
        result=map_order_rows(headers,rows,CATALOGUE)
        self.assertEqual(result["status"],"ORDER_BOOK_UNCERTAIN")
        self.assertEqual(result["unknown_count"],1)

    def test_unknown_side_or_unrecognized_status_blocks_ready_state(self):
        headers=["شماره سفارش","نماد","سمت","وضعیت","تعداد","قیمت"]
        result=map_order_rows(
            headers,[["X2","فولاد","نامشخص","وضعیت نامعلوم","10","100"]],
            CATALOGUE,
        )
        self.assertEqual(result["status"],"ORDER_BOOK_UNCERTAIN")
        self.assertEqual(result["unknown_count"],1)

    def test_missing_columns_does_not_return_rows_as_ready(self):
        result=map_order_rows(
            ["نماد","وضعیت"],[["فولاد","فعال"]],CATALOGUE
        )
        self.assertEqual(result["status"],"ORDER_BOOK_SCHEMA_UNVERIFIED")
        self.assertEqual(result["rows"],[])


    def test_unmapped_symbol_or_unknown_side_blocks_ready_state(self):
        headers=["شماره سفارش","نماد","سمت","وضعیت","تعداد","قیمت"]
        result=map_order_rows(
            headers,[["X3","نماد ناشناخته","خرید","فعال","10","100"]],
            CATALOGUE,
        )
        self.assertEqual(result["status"],"ORDER_BOOK_UNCERTAIN")
        self.assertEqual(result["unknown_count"],1)
        result=map_order_rows(
            headers,[["X4","فولاد","نامشخص","فعال","10","100"]],
            CATALOGUE,
        )
        self.assertEqual(result["status"],"ORDER_BOOK_UNCERTAIN")
        self.assertEqual(result["unknown_count"],1)

    def test_zero_quantity_or_price_is_not_a_valid_order_row(self):
        headers=["شماره سفارش","نماد","سمت","وضعیت","تعداد","قیمت"]
        for qty,price in (("0","100"),("10","0")):
            result=map_order_rows(
                headers,[["X5","فولاد","خرید","فعال",qty,price]],
                CATALOGUE,
            )
            self.assertEqual(result["status"],"ORDER_BOOK_UNCERTAIN")
            self.assertEqual(result["unknown_count"],1)

    def test_ambiguous_buy_and_sell_side_is_not_guessed(self):
        headers=["شماره سفارش","نماد","سمت","وضعیت","تعداد","قیمت"]
        result=map_order_rows(
            headers,[["X6","فولاد","خرید / فروش","فعال","10","100"]],
            CATALOGUE,
        )
        self.assertEqual(result["status"],"ORDER_BOOK_UNCERTAIN")
        self.assertEqual(result["rows"][0]["side"],"UNKNOWN")

if __name__ == "__main__":
    unittest.main()

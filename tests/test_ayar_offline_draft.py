import unittest

from mofid.ayar_offline_draft import MAX_BUDGET_TOMAN, size_ayar_draft


class AyarOfflineDraftTests(unittest.TestCase):
    def test_sizes_within_200k_toman_including_one_percent_buffer(self):
        quantity, notional, required = size_ayar_draft(
            budget_toman=200_000,
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=10_000,
            price_tick_size=100,
        )
        self.assertEqual(quantity, 3)
        self.assertEqual(notional, 1_960_500)
        self.assertEqual(required, 1_980_105)
        self.assertLessEqual(required, 200_000 * 10)

    def test_caps_quantity_at_broker_maximum(self):
        quantity, notional, required = size_ayar_draft(
            budget_toman=200_000,
            price_rial=10_000,
            buying_power_rial=3_000_000,
            low_allowed_price=9_000,
            high_allowed_price=11_000,
            min_quantity=1,
            max_quantity=5,
            price_tick_size=100,
        )
        self.assertEqual((quantity, notional, required), (5, 50_000, 50_500))

    def test_rejects_minimum_order_above_budget(self):
        with self.assertRaisesRegex(ValueError, "MINIMUM_ORDER"):
            size_ayar_draft(
                budget_toman=200_000,
                price_rial=653_500,
                buying_power_rial=3_000_000,
                low_allowed_price=600_000,
                high_allowed_price=700_000,
                min_quantity=4,
                max_quantity=10_000,
                price_tick_size=100,
            )

    def test_fails_closed_on_budget_price_tick_or_cash(self):
        common = dict(
            price_rial=653_500,
            buying_power_rial=3_000_000,
            low_allowed_price=600_000,
            high_allowed_price=700_000,
            min_quantity=1,
            max_quantity=10_000,
            price_tick_size=100,
        )
        with self.assertRaisesRegex(ValueError, "BUDGET_OVER_CAP"):
            size_ayar_draft(budget_toman=MAX_BUDGET_TOMAN + 1, **common)
        with self.assertRaisesRegex(ValueError, "PRICE_OUTSIDE"):
            size_ayar_draft(
                budget_toman=200_000,
                **dict(common, price_rial=750_000),
            )
        with self.assertRaisesRegex(ValueError, "TICK_SIZE"):
            size_ayar_draft(
                budget_toman=200_000,
                **dict(common, price_rial=653_550),
            )
        with self.assertRaisesRegex(ValueError, "INSUFFICIENT"):
            size_ayar_draft(
                budget_toman=200_000,
                **dict(common, buying_power_rial=1_900_000),
            )


if __name__ == "__main__":
    unittest.main()

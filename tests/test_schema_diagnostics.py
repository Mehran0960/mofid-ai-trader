import unittest

from mofid.schema_diagnostics import summarise_field_names


class SchemaDiagnosticsTests(unittest.TestCase):
    def test_summarises_names_only_and_never_row_values(self):
        rows = [
            {"symbolIsin": "SECRET_ISIN", "maxPrice": 12345, "minPrice": 1000},
            {"maxVolume": 999999, "symbolIsin": "OTHER_SECRET", "bad key": "x"},
        ]
        result = summarise_field_names(rows)
        self.assertEqual(result, ["maxPrice", "maxVolume", "minPrice", "symbolIsin"])
        self.assertNotIn("SECRET_ISIN", result)
        self.assertNotIn("12345", result)
        self.assertNotIn("999999", result)

    def test_field_names_are_sorted_deduplicated_and_bounded(self):
        rows = [{"zeta": 1, "alpha": 2, "Beta_2": 3, "bad key": 4}]
        self.assertEqual(summarise_field_names(rows), ["Beta_2", "alpha", "zeta"])
        self.assertEqual(summarise_field_names(rows, max_fields=2), ["Beta_2", "alpha"])
        self.assertEqual(summarise_field_names(rows, max_rows=0), [])

    def test_non_mapping_rows_and_non_string_keys_are_ignored(self):
        rows = [None, "row", {1: "ignored", "validName": "also ignored"}]
        self.assertEqual(summarise_field_names(rows), ["validName"])

    def test_invalid_inputs_fail_closed(self):
        self.assertEqual(summarise_field_names(None), [])
        self.assertEqual(summarise_field_names("not a row list"), [])
        self.assertEqual(summarise_field_names([], max_fields=0), [])


if __name__ == "__main__":
    unittest.main()

import unittest

from mofid.weekly_ayar_dca import KNOWN_MODES, _normalise, inspect_modes


class _FakeTab:
    def __init__(self, page, label):
        self.page = page
        self.label = label

    def inner_text(self, timeout=None):
        return self.label

    def get_attribute(self, name):
        if name == "class":
            return "order-form-buy-tab tab-button active" if self.page.active == self.label else "order-form-buy-tab tab-button"
        return None

    def click(self, timeout=None):
        self.page.active = self.label


class _FakeField:
    first = None

    def __init__(self, visible=True):
        self.visible = visible
        self.first = self

    def count(self):
        return 1

    def is_visible(self):
        return self.visible


class _FakePage:
    def __init__(self, labels=KNOWN_MODES):
        self.labels = list(labels)
        self.active = self.labels[0]
        self.clicks = []

    def locator(self, selector):
        if selector == "button.order-form-buy-tab.tab-button":
            return _FakeTabs(self)
        return _FakeField()

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script):
        return []


class _FakeTabs:
    def __init__(self, page):
        self.page = page

    def count(self):
        return len(self.page.labels)

    def nth(self, index):
        return _FakeTab(self.page, self.page.labels[index])


class WeeklyAyarDcaProbeTests(unittest.TestCase):
    def test_normalise_handles_persian_arabic_letters_and_zero_width(self):
        self.assertEqual(_normalise("عـیــار\u200c"), "عـیــار")
        self.assertEqual(_normalise("ي\u200fك"), "یک")

    def test_probe_discovers_exact_three_modes_without_submit(self):
        page = _FakePage()
        result = inspect_modes(page, "عیار")
        self.assertEqual(set(result["modes"]), set(KNOWN_MODES))
        self.assertFalse(result["submission_clicked"])
        self.assertFalse(result["order_mutations"])
        self.assertTrue(all(mode["active"] for mode in result["modes"].values()))

    def test_probe_fails_closed_when_mode_missing(self):
        page = _FakePage(labels=("عادی", "آفلاین"))
        with self.assertRaisesRegex(RuntimeError, "EXPECTED_THREE_BUY_MODES"):
            inspect_modes(page, "عیار")

    def test_probe_fails_closed_when_labels_are_ambiguous(self):
        page = _FakePage(labels=("عادی", "عادی", "آفلاین"))
        with self.assertRaisesRegex(RuntimeError, "BUY_MODE_LABELS_AMBIGUOUS"):
            inspect_modes(page, "عیار")


if __name__ == "__main__":
    unittest.main()

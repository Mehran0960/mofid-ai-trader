import unittest
from datetime import datetime, timezone

from mofid.external_signal_consensus import build_signal_consensus

NOW = int(datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)


def signal(source_id, group_id, side="LONG", published="2026-11-28T11:00:00.000Z"):
    return {
        "schemaVersion": 1,
        "signalId": source_id + "-signal",
        "sourceId": source_id,
        "independenceGroupId": group_id,
        "sourceDisplayName": source_id,
        "market": "crypto_spot",
        "instrument": {
            "symbol": "BTCUSDT",
            "quoteUnit": "USDT",
            "productType": "spot",
            "venue": "TABDEAL",
        },
        "side": side,
        "timeframe": "4h",
        "publishedAt": published,
        "firstSeenAt": published.replace("11:00:00", "11:00:03"),
        "expiresAt": "2026-11-28T18:00:00.000Z",
        "parser": {"confidence": 0.99},
        "researchEligible": True,
        "executionEligible": False,
    }


class ExternalSignalConsensusTests(unittest.TestCase):
    def test_counts_independent_publisher_groups_not_cross_posted_channels(self):
        report = build_signal_consensus([
            signal("alpha.telegram", "analyst.alpha"),
            signal("alpha.x", "analyst.alpha"),
            signal("beta.telegram", "analyst.beta"),
            signal("gamma.site", "analyst.gamma"),
            signal("delta.telegram", "analyst.delta", "SHORT"),
        ], now_ms=NOW)
        long = next(x for x in report["candidates"] if x["side"] == "LONG")
        self.assertEqual(long["independentSourceCount"], 3)
        self.assertEqual(long["opposingIndependentSourceCount"], 1)
        self.assertEqual(long["supportRatio"], 0.75)
        self.assertTrue(long["consensusQualified"])
        self.assertEqual(len([x for x in long["sources"] if x["independenceGroupId"] == "analyst.alpha"]), 1)
        self.assertFalse(long["executionEligible"])
        self.assertFalse(report["safety"]["liveTradingEnabled"])

    def test_conflicting_calls_from_one_group_are_excluded(self):
        report = build_signal_consensus([
            signal("alpha.telegram", "analyst.alpha"),
            signal("alpha.x", "analyst.alpha", "SHORT"),
            signal("beta.telegram", "analyst.beta"),
            signal("gamma.site", "analyst.gamma"),
            signal("delta.blog", "analyst.delta", "SHORT"),
        ], now_ms=NOW)
        long = next(x for x in report["candidates"] if x["side"] == "LONG")
        self.assertEqual(report["diagnostics"]["conflictingSourceGroups"], 1)
        self.assertEqual(long["independentSourceCount"], 2)
        self.assertFalse(long["consensusQualified"])

    def test_stale_expired_and_low_confidence_signals_do_not_vote(self):
        fresh = signal("alpha.telegram", "analyst.alpha")
        expired = signal("beta.telegram", "analyst.beta")
        expired["expiresAt"] = "2026-11-28T11:59:00.000Z"
        stale = signal("gamma.site", "analyst.gamma", published="2026-11-27T00:00:00.000Z")
        low = signal("delta.blog", "analyst.delta")
        low["parser"]["confidence"] = 0.7
        report = build_signal_consensus([fresh, expired, stale, low], now_ms=NOW)
        self.assertEqual(report["diagnostics"]["accepted"], 1)
        self.assertEqual(report["diagnostics"]["expired"], 1)
        self.assertEqual(report["diagnostics"]["stale"], 1)
        self.assertEqual(report["diagnostics"]["lowConfidence"], 1)
        self.assertFalse(report["safety"]["orderAuthorized"])

    def test_missing_independence_identity_is_rejected(self):
        row = signal("alpha.telegram", "analyst.alpha")
        row["independenceGroupId"] = ""
        report = build_signal_consensus([row], now_ms=NOW)
        self.assertEqual(report["diagnostics"]["invalidIdentity"], 1)
        self.assertEqual(report["candidates"], [])

    def test_spot_and_derivatives_do_not_mix(self):
        spot = signal("alpha.telegram", "analyst.alpha")
        futures = signal("beta.telegram", "analyst.beta")
        futures["instrument"]["productType"] = "derivatives"
        futures["market"] = "crypto_derivatives"
        futures["instrument"]["venue"] = "TABDEAL_PRO"
        futures["side"] = "LONG"
        report = build_signal_consensus([spot, futures], now_ms=NOW)
        self.assertEqual(len(report["candidates"]), 2)
        self.assertEqual({x["instrument"]["productType"] for x in report["candidates"]}, {"spot", "derivatives"})


if __name__ == "__main__":
    unittest.main()

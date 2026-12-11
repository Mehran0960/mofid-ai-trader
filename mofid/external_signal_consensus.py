"""Research-only consensus across independent, authorized external signal sources.

This module consumes normalized signal records. It does not collect source content,
make broker requests, qualify orders, or authorize Paper/live execution.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import re
from typing import Any, Mapping, Sequence

SIGNAL_SCHEMA_VERSION = 1
SUPPORTED_MARKETS = {
    "crypto_spot", "crypto_derivatives", "equities", "etfs", "gold_funds",
    "commodities", "fx", "physical_gold", "fixed_income",
}
DEFAULT_MINIMUM_INDEPENDENT_SOURCES = 3
DEFAULT_MINIMUM_SUPPORT_RATIO = 0.67
DEFAULT_MAXIMUM_PUBLICATION_AGE_MS = 6 * 60 * 60_000
DEFAULT_MINIMUM_PARSER_CONFIDENCE = 0.95
_GROUP_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,63}$")


def _parse_instant(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})", text):
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return int(parsed.timestamp() * 1000)


def build_signal_consensus(
    signals: Sequence[Mapping[str, Any]],
    *,
    now_ms: int,
    minimum_independent_sources: int = DEFAULT_MINIMUM_INDEPENDENT_SOURCES,
    minimum_support_ratio: float = DEFAULT_MINIMUM_SUPPORT_RATIO,
    maximum_publication_age_ms: int = DEFAULT_MAXIMUM_PUBLICATION_AGE_MS,
    minimum_parser_confidence: float = DEFAULT_MINIMUM_PARSER_CONFIDENCE,
) -> dict[str, Any]:
    """Build timestamped LONG/SHORT research clusters, deduplicated by publisher group."""
    if not isinstance(signals, Sequence) or isinstance(signals, (str, bytes)):
        raise ValueError("signals_must_be_a_sequence")
    if isinstance(now_ms, bool) or not isinstance(now_ms, int) or now_ms <= 0:
        raise ValueError("signal_consensus_clock_invalid")
    if isinstance(minimum_independent_sources, bool) or not isinstance(minimum_independent_sources, int) or minimum_independent_sources < 2:
        raise ValueError("signal_consensus_minimum_sources_invalid")
    if not isinstance(minimum_support_ratio, (int, float)) or not 0.5 < float(minimum_support_ratio) <= 1:
        raise ValueError("signal_consensus_support_ratio_invalid")
    if isinstance(maximum_publication_age_ms, bool) or not isinstance(maximum_publication_age_ms, int) or maximum_publication_age_ms < 60_000:
        raise ValueError("signal_consensus_maximum_age_invalid")
    if not isinstance(minimum_parser_confidence, (int, float)) or not 0 <= float(minimum_parser_confidence) <= 1:
        raise ValueError("signal_consensus_parser_confidence_invalid")

    diagnostics = {
        "received": len(signals), "accepted": 0, "rejected": 0, "stale": 0,
        "expired": 0, "lowConfidence": 0, "invalidIdentity": 0,
        "conflictingSourceGroups": 0,
    }
    clusters: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}

    for signal in signals:
        if not isinstance(signal, Mapping):
            diagnostics["rejected"] += 1
            continue
        instrument = signal.get("instrument")
        parser = signal.get("parser")
        market = str(signal.get("market") or "")
        side = str(signal.get("side") or "")
        if (
            signal.get("schemaVersion") != SIGNAL_SCHEMA_VERSION
            or signal.get("researchEligible") is not True
            or signal.get("executionEligible") is not False
            or market not in SUPPORTED_MARKETS
            or not isinstance(instrument, Mapping)
            or not isinstance(parser, Mapping)
            or side not in {"LONG", "SHORT"}
        ):
            diagnostics["rejected"] += 1
            continue

        symbol = str(instrument.get("symbol") or "").strip().upper()
        quote_unit = str(instrument.get("quoteUnit") or "").strip().upper()
        product_type = str(instrument.get("productType") or "").strip().lower()
        timeframe = str(signal.get("timeframe") or "").strip().lower()
        group_id = str(signal.get("independenceGroupId") or "").strip().lower()
        if (
            not symbol or len(symbol) > 48
            or not quote_unit or len(quote_unit) > 24
            or not product_type or len(product_type) > 32
            or not re.fullmatch(r"(\d+[mhdw]|intraday|swing|position)", timeframe, re.IGNORECASE)
            or not _GROUP_PATTERN.fullmatch(group_id)
        ):
            diagnostics["invalidIdentity"] += 1
            diagnostics["rejected"] += 1
            continue

        published_ms = _parse_instant(signal.get("publishedAt"))
        captured_ms = _parse_instant(signal.get("firstSeenAt"))
        expires_ms = _parse_instant(signal.get("expiresAt"))
        if (
            published_ms is None or captured_ms is None or expires_ms is None
            or published_ms > now_ms + 60_000
            or captured_ms > now_ms + 60_000
            or captured_ms < published_ms - 5 * 60_000
        ):
            diagnostics["rejected"] += 1
            continue
        if now_ms - published_ms > maximum_publication_age_ms:
            diagnostics["stale"] += 1
            diagnostics["rejected"] += 1
            continue
        if expires_ms <= now_ms:
            diagnostics["expired"] += 1
            diagnostics["rejected"] += 1
            continue
        try:
            confidence = float(parser.get("confidence"))
        except (TypeError, ValueError, OverflowError):
            confidence = float("nan")
        if not confidence == confidence or confidence < float(minimum_parser_confidence) or confidence > 1:
            diagnostics["lowConfidence"] += 1
            diagnostics["rejected"] += 1
            continue

        key = (market, symbol, quote_unit, product_type, timeframe)
        cluster = clusters.setdefault(key, {
            "market": market,
            "instrument": {
                "symbol": symbol,
                "quoteUnit": quote_unit,
                "productType": product_type,
            },
            "timeframe": signal.get("timeframe"),
            "groups": {},
        })
        group = cluster["groups"].setdefault(group_id, {"LONG": None, "SHORT": None})
        previous = group[side]
        if previous is None or published_ms > previous["_publishedMs"]:
            # Private calculation field is removed before producing the report.
            group[side] = {
                "independenceGroupId": group_id,
                "sourceId": signal.get("sourceId"),
                "sourceDisplayName": signal.get("sourceDisplayName"),
                "signalId": signal.get("signalId"),
                "publishedAt": signal.get("publishedAt"),
                "firstSeenAt": signal.get("firstSeenAt"),
                "captureLagMs": signal.get("captureLagMs"),
                "_publishedMs": published_ms,
            }
        diagnostics["accepted"] += 1

    candidates: list[dict[str, Any]] = []
    for cluster in clusters.values():
        supporters = {"LONG": [], "SHORT": []}
        conflicting = 0
        for group in cluster["groups"].values():
            if group["LONG"] and group["SHORT"]:
                conflicting += 1
                continue
            vote = group["LONG"] or group["SHORT"]
            if vote:
                vote = {k: v for k, v in vote.items() if not k.startswith("_")}
                supporters["LONG" if group["LONG"] else "SHORT"].append(vote)
        diagnostics["conflictingSourceGroups"] += conflicting
        total = len(supporters["LONG"]) + len(supporters["SHORT"])
        for side in ("LONG", "SHORT"):
            votes = supporters[side]
            if not votes:
                continue
            opposing = len(supporters["SHORT" if side == "LONG" else "LONG"])
            ratio = len(votes) / total if total else 0
            candidates.append({
                "market": cluster["market"],
                "instrument": cluster["instrument"],
                "timeframe": cluster["timeframe"],
                "side": side,
                "independentSourceCount": len(votes),
                "opposingIndependentSourceCount": opposing,
                "totalIndependentSourceCount": total,
                "conflictingSourceGroupCount": conflicting,
                "supportRatio": round(ratio, 4),
                "consensusQualified": (
                    len(votes) >= minimum_independent_sources
                    and ratio >= float(minimum_support_ratio)
                ),
                "sources": votes,
                "researchOnly": True,
                "paperEligible": False,
                "executionEligible": False,
                "liveTradingEnabled": False,
                "orderAuthorized": False,
                "caveats": [
                    "source_consensus_is_not_a_success_probability",
                    "source_independence_depends_on_verified_provider_identity",
                    "source_track_record_must_be_measured_forward_net_of_costs",
                    "asset_specific_market_liquidity_and_execution_checks_required",
                ],
            })

    candidates.sort(key=lambda row: (
        not row["consensusQualified"],
        -row["independentSourceCount"],
        -row["supportRatio"],
        row["instrument"]["symbol"],
        row["side"],
    ))
    generated_at = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {
        "schemaVersion": SIGNAL_SCHEMA_VERSION,
        "generatedAt": generated_at,
        "status": "RESEARCH_CONSENSUS_AVAILABLE" if any(x["consensusQualified"] for x in candidates)
                  else "NO_QUALIFIED_RESEARCH_CONSENSUS",
        "policy": {
            "minimumIndependentSources": minimum_independent_sources,
            "minimumSupportRatio": float(minimum_support_ratio),
            "maximumPublicationAgeMs": maximum_publication_age_ms,
            "minimumParserConfidence": float(minimum_parser_confidence),
        },
        "diagnostics": diagnostics,
        "candidates": candidates,
        "safety": {
            "researchOnly": True,
            "paperEligible": False,
            "executionEligible": False,
            "liveTradingEnabled": False,
            "orderAuthorized": False,
        },
    }

"""Single, side-effect-free front door for online/offline Mofid order intents.

No browser, network, broker write, or account mutation is performed here.
A passing plan is only prepared for a future, separately approved release.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import re


ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{10}$")
IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9:_-]{16,128}$")
CHANNELS = frozenset({"online", "offline"})
SIDES = frozenset({"BUY", "SELL"})
OFFLINE_MARKET_STATES = frozenset({
    "OPEN", "CLOSED", "PREOPEN", "CLOSING_AUCTION", "INSTRUMENT_SPECIFIC"
})


@dataclass(frozen=True)
class OrderIntent:
    intent_id: str
    idempotency_key: str
    channel: str
    side: str
    symbol: str
    isin: str
    limit_price: int
    quantity: int
    created_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class ExecutionEvidence:
    """Timestamped, broker-derived evidence supplied by future read-only adapters."""

    broker_authenticated: bool
    instrument_verified: bool
    instrument_active: bool
    channel_supported: bool
    online_order_book_verified: bool
    offline_order_book_verified: bool
    market_state: str
    quote_observed_at: datetime | None
    max_quote_age_seconds: int
    low_allowed_price: int
    high_allowed_price: int
    price_tick_size: int
    min_quantity: int
    max_quantity: int
    minimum_notional_rial: int
    required_cash_rial: int
    available_cash_rial: int
    available_sell_quantity: int
    risk_approved: bool
    kill_switch_active: bool = True
    existing_order_isins: tuple[str, ...] = ()
    used_idempotency_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionPlan:
    status: str
    channel: str
    intent_id: str
    reason_codes: tuple[str, ...]
    can_submit: bool = False
    live_submission_enabled: bool = False


def _aware(value: datetime | None) -> bool:
    return (
        isinstance(value, datetime)
        and value.tzinfo is not None
        and value.utcoffset() is not None
    )


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def evaluate_order_intent(
    intent: OrderIntent,
    evidence: ExecutionEvidence,
    *,
    now: datetime | None = None,
) -> ExecutionPlan:
    """Validate one intent; never submit, amend, cancel, or touch a broker ticket.

    Online and offline share identity, risk, quote, price, lot, cash/holding,
    idempotency and cross-channel duplicate controls. The only intentional
    session difference is that online requires continuous trading to be OPEN;
    offline requires positive proof that the broker's offline ticket is supported.
    """
    current = now or datetime.now(timezone.utc)
    reasons: list[str] = []

    channel = str(intent.channel or "").strip().lower()
    side = str(intent.side or "").strip().upper()
    isin = str(intent.isin or "").strip().upper()
    symbol = str(intent.symbol or "").strip()

    if not _aware(current) or not _aware(intent.created_at) or not _aware(intent.expires_at):
        reasons.append("TIMEZONE_AWARE_TIMESTAMPS_REQUIRED")
    else:
        now_utc = current.astimezone(timezone.utc)
        created_utc = intent.created_at.astimezone(timezone.utc)
        expires_utc = intent.expires_at.astimezone(timezone.utc)
        if created_utc > now_utc:
            reasons.append("INTENT_CREATED_IN_FUTURE")
        if expires_utc <= now_utc:
            reasons.append("INTENT_EXPIRED")
        if expires_utc <= created_utc:
            reasons.append("INVALID_INTENT_EXPIRY")

    if channel not in CHANNELS:
        reasons.append("INVALID_ORDER_CHANNEL")
    if side not in SIDES:
        reasons.append("INVALID_ORDER_SIDE")
    if not str(intent.intent_id or "").strip() or len(str(intent.intent_id).strip()) < 8:
        reasons.append("INVALID_INTENT_ID")
    if not IDEMPOTENCY_RE.fullmatch(str(intent.idempotency_key or "")):
        reasons.append("INVALID_IDEMPOTENCY_KEY")
    if intent.idempotency_key in evidence.used_idempotency_keys:
        reasons.append("DUPLICATE_IDEMPOTENCY_KEY")
    if not symbol:
        reasons.append("SYMBOL_NAME_REQUIRED")
    if not ISIN_RE.fullmatch(isin):
        reasons.append("BROKER_ISIN_INVALID")
    if not _positive_int(intent.limit_price):
        reasons.append("LIMIT_PRICE_INVALID")
    if not _positive_int(intent.quantity):
        reasons.append("QUANTITY_INVALID")

    if evidence.broker_authenticated is not True:
        reasons.append("BROKER_AUTHENTICATION_NOT_VERIFIED")
    if evidence.instrument_verified is not True or evidence.instrument_active is not True:
        reasons.append("ACTIVE_BROKER_INSTRUMENT_NOT_VERIFIED")
    if evidence.channel_supported is not True:
        reasons.append("ORDER_CHANNEL_NOT_VERIFIED")
    if evidence.online_order_book_verified is not True or evidence.offline_order_book_verified is not True:
        reasons.append("BOTH_ORDER_BOOKS_MUST_BE_VERIFIED")
    if isin and any(str(value).strip().upper() == isin for value in evidence.existing_order_isins):
        reasons.append("EXISTING_ORDER_FOR_SYMBOL_BLOCKS_BOTH_CHANNELS")
    if evidence.kill_switch_active is not False:
        reasons.append("GLOBAL_KILL_SWITCH_ACTIVE")
    if evidence.risk_approved is not True:
        reasons.append("RISK_APPROVAL_MISSING")

    market_state = str(evidence.market_state or "").strip().upper()
    if channel == "online" and market_state != "OPEN":
        reasons.append("ONLINE_CONTINUOUS_SESSION_NOT_OPEN")
    elif channel == "offline" and market_state not in OFFLINE_MARKET_STATES:
        reasons.append("OFFLINE_MARKET_STATE_INVALID")

    if not _aware(evidence.quote_observed_at):
        reasons.append("QUOTE_TIMESTAMP_UNAVAILABLE")
    elif _aware(current):
        age = (
            current.astimezone(timezone.utc)
            - evidence.quote_observed_at.astimezone(timezone.utc)
        ).total_seconds()
        if age < 0:
            reasons.append("QUOTE_TIMESTAMP_IN_FUTURE")
        elif evidence.max_quote_age_seconds <= 0 or age > evidence.max_quote_age_seconds:
            reasons.append("QUOTE_TOO_OLD")

    if (
        not _positive_int(evidence.low_allowed_price)
        or not _positive_int(evidence.high_allowed_price)
        or evidence.high_allowed_price < evidence.low_allowed_price
        or not _positive_int(intent.limit_price)
        or not evidence.low_allowed_price <= intent.limit_price <= evidence.high_allowed_price
    ):
        reasons.append("PRICE_OUTSIDE_VERIFIED_BROKER_LIMITS")
    if (
        not _positive_int(evidence.price_tick_size)
        or (
            _positive_int(intent.limit_price)
            and evidence.price_tick_size > 0
            and intent.limit_price % evidence.price_tick_size != 0
        )
    ):
        reasons.append("PRICE_TICK_SIZE_INVALID_OR_MISMATCH")
    if (
        not _positive_int(evidence.min_quantity)
        or not _positive_int(evidence.max_quantity)
        or evidence.max_quantity < evidence.min_quantity
        or not _positive_int(intent.quantity)
        or not evidence.min_quantity <= intent.quantity <= evidence.max_quantity
    ):
        reasons.append("QUANTITY_OUTSIDE_VERIFIED_BROKER_LIMITS")
    if not _positive_int(evidence.minimum_notional_rial):
        reasons.append("BROKER_MINIMUM_NOTIONAL_UNAVAILABLE")
    elif _positive_int(intent.limit_price) and _positive_int(intent.quantity):
        if intent.limit_price * intent.quantity < evidence.minimum_notional_rial:
            reasons.append("BROKER_MINIMUM_NOTIONAL_NOT_MET")

    if side == "BUY":
        if (
            not _positive_int(evidence.required_cash_rial)
            or not isinstance(evidence.available_cash_rial, int)
            or isinstance(evidence.available_cash_rial, bool)
            or evidence.available_cash_rial < evidence.required_cash_rial
        ):
            reasons.append("AVAILABLE_CASH_BELOW_REQUIRED_CASH")
    elif side == "SELL":
        if (
            not isinstance(evidence.available_sell_quantity, int)
            or isinstance(evidence.available_sell_quantity, bool)
            or evidence.available_sell_quantity < 0
            or _positive_int(intent.quantity) and evidence.available_sell_quantity < intent.quantity
        ):
            reasons.append("SELL_QUANTITY_EXCEEDS_VERIFIED_AVAILABLE_HOLDING")

    if reasons:
        return ExecutionPlan(
            status="BLOCKED",
            channel=channel if channel in CHANNELS else "unknown",
            intent_id=str(intent.intent_id or ""),
            reason_codes=tuple(dict.fromkeys(reasons)),
        )

    # This is deliberately the strongest status available in this release:
    # there is no broker write operation behind this engine.
    return ExecutionPlan(
        status="PREPARED_NOT_SUBMITTED",
        channel=channel,
        intent_id=intent.intent_id,
        reason_codes=("LIVE_SUBMISSION_LOCKED_PENDING_POLICY_AND_ADAPTER_REVIEW",),
        can_submit=False,
        live_submission_enabled=False,
    )

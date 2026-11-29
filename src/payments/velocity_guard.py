"""Deterministic one-hour velocity limits for digital payments.

The limits are illustrative demo values, not approved risk policy. The check is
stateless: the caller supplies the account's approved transaction amounts from
the trailing hour, and must serialise evaluation and recording per account so
that concurrent payments cannot each spend the same headroom.

No account identifier or other PII is accepted. Rejected input is never echoed
into the decision payload or the log.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, TypedDict

logger = logging.getLogger(__name__)

POLICY_VERSION = "velocity-demo-1"
CENT = Decimal("0.01")
# Input sanity bound, far above any tier limit. It keeps cent arithmetic exact.
MAX_AMOUNT_USD = Decimal("1000000000000")

Amount = int | float | Decimal
Decision = Literal["APPROVE", "REJECT"]
ReasonCode = Literal[
    "WITHIN_LIMITS",
    "VELOCITY_COUNT_EXCEEDED",
    "VELOCITY_AMOUNT_EXCEEDED",
    "INVALID_ACCOUNT_TIER",
    "INVALID_AMOUNT",
    "INVALID_HISTORY",
]


@dataclass(frozen=True)
class TierLimits:
    """Limits over a rolling hour, including the payment being evaluated."""

    max_amount_usd: Decimal
    max_txn_count: int


TIER_LIMITS: dict[str, TierLimits] = {
    "standard": TierLimits(Decimal("2500.00"), 5),
    "premium": TierLimits(Decimal("10000.00"), 15),
}


class VelocityDecision(TypedDict):
    """Audit record for one evaluation. Money is a two-decimal string."""

    decision: Decision
    reason_code: ReasonCode
    # Headroom after an approval, or unchanged headroom after a velocity
    # rejection. None when the input could not be evaluated.
    remaining_1h_limit_usd: str | None
    account_tier: str | None
    recent_txn_count_1h: int | None
    policy_version: str


def _parse_amount(value: object) -> Decimal | None:
    """Return a positive whole-cent amount, or ``None`` if ``value`` is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    # repr gives the shortest decimal form of a float: 0.1 parses as 0.1.
    amount = Decimal(repr(float(value))) if isinstance(value, float) else Decimal(value)
    if not amount.is_finite() or not 0 < amount <= MAX_AMOUNT_USD:
        return None
    if amount != amount.quantize(CENT):
        return None
    return amount


def _decide(
    decision: Decision,
    reason_code: ReasonCode,
    *,
    remaining: Decimal | None = None,
    account_tier: str | None = None,
    count: int | None = None,
) -> VelocityDecision:
    logger.info(
        "payment_velocity decision=%s reason_code=%s policy_version=%s",
        decision,
        reason_code,
        POLICY_VERSION,
    )
    return VelocityDecision(
        decision=decision,
        reason_code=reason_code,
        remaining_1h_limit_usd=None if remaining is None else f"{remaining:.2f}",
        account_tier=account_tier,
        recent_txn_count_1h=count,
        policy_version=POLICY_VERSION,
    )


def evaluate_payment_velocity(
    txn_amount_usd: Amount,
    recent_txns_1h: Sequence[Amount],
    account_tier: str,
) -> VelocityDecision:
    """Approve or reject a payment against its tier's one-hour limits.

    Args:
        txn_amount_usd: Amount of the payment being evaluated, in whole cents.
        recent_txns_1h: List or tuple of approved amounts from the trailing hour.
        account_tier: ``"standard"`` or ``"premium"`` (exact match).

    Returns:
        A decision payload. Invalid input is rejected (fail closed), not raised.
        Reaching a limit exactly is allowed; exceeding it is not. When both
        limits are breached, the count breach is reported.
    """
    limits = TIER_LIMITS.get(account_tier) if isinstance(account_tier, str) else None
    if limits is None:
        return _decide("REJECT", "INVALID_ACCOUNT_TIER")

    amount = _parse_amount(txn_amount_usd)
    if amount is None:
        return _decide("REJECT", "INVALID_AMOUNT", account_tier=account_tier)

    if not isinstance(recent_txns_1h, (list, tuple)):
        return _decide("REJECT", "INVALID_HISTORY", account_tier=account_tier)
    history: list[Decimal] = []
    for item in recent_txns_1h:
        parsed = _parse_amount(item)
        if parsed is None:
            return _decide("REJECT", "INVALID_HISTORY", account_tier=account_tier)
        history.append(parsed)

    count = len(history)
    headroom = max(limits.max_amount_usd - sum(history, Decimal(0)), Decimal(0))

    if count >= limits.max_txn_count:
        reason: ReasonCode = "VELOCITY_COUNT_EXCEEDED"
    elif amount > headroom:
        reason = "VELOCITY_AMOUNT_EXCEEDED"
    else:
        return _decide(
            "APPROVE",
            "WITHIN_LIMITS",
            remaining=headroom - amount,
            account_tier=account_tier,
            count=count,
        )
    return _decide(
        "REJECT", reason, remaining=headroom, account_tier=account_tier, count=count
    )

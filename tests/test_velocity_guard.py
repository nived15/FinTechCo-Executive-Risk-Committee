"""Tests for the payment velocity guard."""

from __future__ import annotations

import json
import logging
from decimal import Decimal

import pytest

from src.payments import evaluate_payment_velocity
from src.payments.velocity_guard import POLICY_VERSION, TIER_LIMITS

TIERS = sorted(TIER_LIMITS)


# ------------------------------------------------------------------------ approval


def test_normal_approval_returns_full_audit_payload() -> None:
    assert evaluate_payment_velocity(100.0, [250.0, 50.0], "standard") == {
        "decision": "APPROVE",
        "reason_code": "WITHIN_LIMITS",
        "remaining_1h_limit_usd": "2100.00",
        "account_tier": "standard",
        "recent_txn_count_1h": 2,
        "policy_version": POLICY_VERSION,
    }


@pytest.mark.parametrize("amount", [1, 19.99, Decimal("19.99"), Decimal("19.990")])
def test_accepts_numeric_types(amount: int | float | Decimal) -> None:
    assert evaluate_payment_velocity(amount, (), "standard")["decision"] == "APPROVE"


def test_payload_is_json_serialisable_and_deterministic() -> None:
    first = evaluate_payment_velocity(10, [20], "premium")
    assert first == evaluate_payment_velocity(10, [20], "premium")
    assert json.loads(json.dumps(first)) == first


def test_history_is_not_mutated() -> None:
    history = [100.0, 200.0]
    evaluate_payment_velocity(50, history, "standard")
    assert history == [100.0, 200.0]


# ----------------------------------------------------------------- velocity breach


def test_amount_breach_rejects_and_keeps_headroom() -> None:
    result = evaluate_payment_velocity(600, [2000], "standard")
    assert result["decision"] == "REJECT"
    assert result["reason_code"] == "VELOCITY_AMOUNT_EXCEEDED"
    assert result["remaining_1h_limit_usd"] == "500.00"


def test_count_breach_rejects_even_when_amount_is_small() -> None:
    result = evaluate_payment_velocity(1, [1] * 5, "standard")
    assert result["decision"] == "REJECT"
    assert result["reason_code"] == "VELOCITY_COUNT_EXCEEDED"
    assert result["remaining_1h_limit_usd"] == "2495.00"


def test_count_breach_takes_precedence_over_amount_breach() -> None:
    result = evaluate_payment_velocity(5000, [500] * 5, "standard")
    assert result["reason_code"] == "VELOCITY_COUNT_EXCEEDED"


def test_headroom_never_goes_negative() -> None:
    result = evaluate_payment_velocity(1, [4000], "standard")
    assert result["reason_code"] == "VELOCITY_AMOUNT_EXCEEDED"
    assert result["remaining_1h_limit_usd"] == "0.00"


def test_premium_allows_what_standard_rejects() -> None:
    assert evaluate_payment_velocity(3000, [], "standard")["decision"] == "REJECT"
    assert evaluate_payment_velocity(3000, [], "premium")["decision"] == "APPROVE"


# ---------------------------------------------------------------- tier boundaries


def test_tier_limits_are_pinned() -> None:
    assert {
        tier: (limits.max_amount_usd, limits.max_txn_count)
        for tier, limits in TIER_LIMITS.items()
    } == {
        "standard": (Decimal("2500.00"), 5),
        "premium": (Decimal("10000.00"), 15),
    }


@pytest.mark.parametrize("tier", TIERS)
def test_reaching_amount_limit_exactly_is_approved(tier: str) -> None:
    limit = TIER_LIMITS[tier].max_amount_usd
    result = evaluate_payment_velocity(limit - 100, [100], tier)
    assert result["decision"] == "APPROVE"
    assert result["remaining_1h_limit_usd"] == "0.00"


@pytest.mark.parametrize("tier", TIERS)
def test_one_cent_over_amount_limit_is_rejected(tier: str) -> None:
    limit = TIER_LIMITS[tier].max_amount_usd
    result = evaluate_payment_velocity(limit - 100 + Decimal("0.01"), [100], tier)
    assert result["reason_code"] == "VELOCITY_AMOUNT_EXCEEDED"
    assert result["remaining_1h_limit_usd"] == f"{limit - 100:.2f}"


@pytest.mark.parametrize("tier", TIERS)
def test_last_allowed_transaction_count(tier: str) -> None:
    max_count = TIER_LIMITS[tier].max_txn_count
    allowed = evaluate_payment_velocity(1, [1] * (max_count - 1), tier)
    blocked = evaluate_payment_velocity(1, [1] * max_count, tier)
    assert allowed["decision"] == "APPROVE"
    assert blocked["reason_code"] == "VELOCITY_COUNT_EXCEEDED"


def test_float_cents_do_not_drift_at_the_boundary() -> None:
    # In binary floating point, 2499.70 + 0.10 + 0.20 is not exactly 2500.
    result = evaluate_payment_velocity(0.20, [2499.70, 0.10], "standard")
    assert result["decision"] == "APPROVE"
    assert result["remaining_1h_limit_usd"] == "0.00"


# ---------------------------------------------------------------------- validation


INVALID_AMOUNTS = [
    0,
    -0.01,
    -500,
    0.001,
    float("nan"),
    float("inf"),
    float("-inf"),
    Decimal("NaN"),
    Decimal("sNaN"),
    Decimal("1e999999"),
    10**30,
    True,
    None,
    "100",
]


@pytest.mark.parametrize("amount", INVALID_AMOUNTS)
def test_invalid_amount_is_rejected(amount: object) -> None:
    result = evaluate_payment_velocity(amount, [], "standard")
    assert result["decision"] == "REJECT"
    assert result["reason_code"] == "INVALID_AMOUNT"
    assert result["remaining_1h_limit_usd"] is None


@pytest.mark.parametrize("bad_item", INVALID_AMOUNTS)
def test_invalid_history_entry_is_rejected(bad_item: object) -> None:
    result = evaluate_payment_velocity(10, [20, bad_item], "standard")
    assert result["decision"] == "REJECT"
    assert result["reason_code"] == "INVALID_HISTORY"
    assert result["remaining_1h_limit_usd"] is None


@pytest.mark.parametrize("history", [None, "100", b"100", 100, {100: 1}])
def test_invalid_history_container_is_rejected(history: object) -> None:
    result = evaluate_payment_velocity(10, history, "standard")
    assert result["reason_code"] == "INVALID_HISTORY"


@pytest.mark.parametrize("tier", ["gold", "", "Premium", " standard", None, ["premium"]])
def test_unknown_tier_is_rejected(tier: object) -> None:
    result = evaluate_payment_velocity(10, [], tier)
    assert result["decision"] == "REJECT"
    assert result["reason_code"] == "INVALID_ACCOUNT_TIER"
    assert result["account_tier"] is None


# ------------------------------------------------------------------------- privacy


@pytest.mark.parametrize("position", ["amount", "history", "tier"])
def test_rejected_input_is_never_echoed_or_logged(
    position: str, caplog: pytest.LogCaptureFixture
) -> None:
    marker = "synthetic.person@example.com"
    arguments: dict[str, object] = {
        "txn_amount_usd": 10,
        "recent_txns_1h": [],
        "account_tier": "standard",
    }
    key = {
        "amount": "txn_amount_usd",
        "history": "recent_txns_1h",
        "tier": "account_tier",
    }[position]
    arguments[key] = [marker] if position == "history" else marker

    with caplog.at_level(logging.DEBUG):
        result = evaluate_payment_velocity(**arguments)

    assert result["decision"] == "REJECT"
    assert marker not in json.dumps(result)
    assert marker not in caplog.text


def test_log_line_carries_only_audit_codes(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        evaluate_payment_velocity(1234.56, [78.9], "standard")
    assert [record.getMessage() for record in caplog.records] == [
        "payment_velocity decision=APPROVE reason_code=WITHIN_LIMITS "
        f"policy_version={POLICY_VERSION}"
    ]

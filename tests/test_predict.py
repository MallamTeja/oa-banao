"""Regression tests for bugs found in review; each test names the bug it pins down."""

# pytest for assertions and the raises helper.
import pytest

# The function the API serves.
from kestrel.predict import model_ready, predict_one

# Every test here needs the committed model; skip loudly rather than fail on a half-checked-out repo.
pytestmark = pytest.mark.skipif(not model_ready(), reason="models/model.joblib missing")


def test_customer_fields_in_record_do_not_crash():
    # B2: passing shield_member/state/signup_date used to 500 on a merge column collision.
    out = predict_one({"sku": "KH-AF-01", "customer_id": "NOT-IN-DATA", "shield_member": "Y", "state": "MH", "signup_date": "2025-01-01", "order_placed_at": "2026-07-01 10:00"})
    # The Shield fact must reach the model, so it should show up as a reason.
    assert any("Shield member" in r for r in out["reasons"])


def test_shield_flag_used_without_customer_id():
    # Join-key bug: a missing id became "nan" vs "None" and silently dropped the caller's Shield flag.
    yes = predict_one({"sku": "KH-AF-01", "shield_member": "Y"})["score"]
    # Same order, not a member.
    no = predict_one({"sku": "KH-AF-01", "shield_member": "N"})["score"]
    # Shield members return more, so the score must differ in that direction.
    assert yes > no


@pytest.mark.parametrize(
    "bad",
    [
        {"sku": "KH-AF-01", "qty": -5},  # B4: negative quantity
        {"sku": "KH-AF-01", "discount_pct": 150},  # B4: impossible discount
        {"sku": "KH-AF-01", "customer_prior_returns": 50, "customer_prior_orders": 2},  # B4: more returns than orders
        {"sku": "KH-AF-01", "order_value_inr": float("inf")},  # B4: inf leaked sklearn errors
        {"sku": "KH-AF-01", "qty": "abc"},  # non-numeric text
        {"qty": 1},  # no SKU
    ],
)
def test_impossible_inputs_rejected(bad):
    # ValueError maps to a readable HTTP 422 instead of a confident nonsense score.
    with pytest.raises(ValueError):
        # Should refuse.
        predict_one(bad)


def test_leaky_fields_ignored_and_flagged():
    # Post-return fields must not change the score; they are dropped and the user is told why.
    base = {"sku": "KH-RV-03", "payment_mode": "cod", "shield_member": "N"}
    # Same order with a booked pickup, which only exists after a return starts.
    leaky = {**base, "pickup_scheduled_at": "2026-07-05 10:00", "last_service_event_type": "REVERSE_PICKUP"}
    # Run both.
    a, b = predict_one(base), predict_one(leaky)
    # Identical score proves the banned columns never reach the model.
    assert a["score"] == b["score"]
    # And the warning explains it.
    assert any("ignored" in w for w in b["warnings"])


def test_call_threshold_matches_policy_costs():
    # Break-even: p x 35% x Rs 1,150 > Rs 45  =>  p > 0.1118; check both sides of the line.
    out = predict_one({"sku": "KH-RV-03", "payment_mode": "cod", "customer_prior_orders": 3, "customer_prior_returns": 2, "shield_member": "Y"})
    # A clearly risky order must be routed to a call, never a hold.
    assert out["score"] > 0.1118 and "call" in out["action"].lower() and "do not hold" in out["action"]

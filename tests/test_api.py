"""API tests that pass both before and after the model is trained."""

# pytest fixtures reset limiter state between tests.
import pytest

# TestClient runs the app in-process, so no server or port is needed.
from fastapi.testclient import TestClient

# Module import lets tests reach and reset the limiter store.
import app.main as main

# Import the real app object so tests cover the same routes uvicorn serves.
from app.main import NOT_TRAINED, app

# One shared client; the autouse fixture below clears the only per-request state (rate limiter).
client = TestClient(app)


# Autouse so every test starts with a fresh rate budget and none can starve another.
@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    # Clear before the test so earlier hits never count against it.
    main._hits.clear()
    # Run the test.
    yield
    # Clear after too so a limit-exhausting test leaves nothing behind.
    main._hits.clear()


# The prefilled example from the brief, so the test and the UI exercise the same record.
EXAMPLE = {
    "order_id": "KO2610504",
    "order_placed_at": "2026-07-01 00:51",
    "customer_id": "KC105196",
    "sku": "KH-IC-03",
    "sales_channel": "web",
    "payment_mode": "prepaid_upi",
    "discount_pct": 13,
    "qty": 1,
    "order_value_inr": 3521.76,
    "promised_delivery_days": 7,
    "delivery_pincode": "440378",
    "is_gift": "N",
    "customer_prior_orders": 2,
    "customer_prior_returns": 1,
    "delivery_note": "Office address, weekdays only",
    "last_service_event_type": "NONE",
    "source": "crm",
}


def test_health_ok():
    # Health must answer even when the model is missing.
    r = client.get("/health")
    # 200 proves the service itself is up.
    assert r.status_code == 200
    # Fixed status value is what monitors key on.
    assert r.json()["status"] == "ok"
    # model_loaded must be a real bool, not a truthy string.
    assert isinstance(r.json()["model_loaded"], bool)


def test_index_serves_html():
    # Root is the ops screen; staff land here first.
    r = client.get("/")
    # Page must load.
    assert r.status_code == 200
    # Content type check catches serving the file as text/plain or JSON.
    assert "text/html" in r.headers["content-type"]
    # The submit button proves the right page shipped, not an empty file.
    assert "Check risk" in r.text


def test_predict_rejects_non_object():
    # A JSON array is valid JSON but not one order record.
    r = client.post("/predict", json=[EXAMPLE])
    # Must be refused as bad input, not crash.
    assert r.status_code == 422


def test_predict_example():
    # Same request whether or not the model exists yet.
    r = client.post("/predict", json=EXAMPLE)
    # Untrained: must fail politely with the exact fix instruction.
    if r.status_code == 503:
        # Message tells the operator what command to run.
        assert r.json() == {"detail": NOT_TRAINED}
        # Nothing more to check without a model.
        return
    # Trained: only success is acceptable.
    assert r.status_code == 200, r.text
    # Body under test once the model exists.
    body = r.json()
    # The UI renders these three; missing any breaks the screen.
    assert {"score", "action", "reasons"} <= body.keys()
    # Score is a probability.
    assert 0.0 <= body["score"] <= 1.0
    # Reasons are rendered as a bullet list.
    assert isinstance(body["reasons"], list)


def test_predict_without_model_is_polite_503(monkeypatch):
    # Force the "model missing" path so CI exercises it even though the model is committed.
    monkeypatch.setattr("app.main._load_model", lambda: None)
    # Any valid record will do; the model layer is never reached.
    r = client.post("/predict", json={"sku": "KH-AF-01"})
    # 503 = try again later, with the exact recovery instruction and no stack trace.
    assert r.status_code == 503 and r.json() == {"detail": NOT_TRAINED}


def test_predict_rejects_oversized_body():
    # 17 KB note pushes the body past the 16 KB cap.
    r = client.post("/predict", json={**EXAMPLE, "delivery_note": "x" * 17_000})
    # Refused before the model runs, with the readable message.
    assert r.status_code == 413 and r.json() == {"detail": "Order too large. Send one order (max 16 KB)."}


def test_predict_rejects_oversized_body_without_content_length():
    # A generator body is sent chunked, so there is no Content-Length to trust.
    r = client.post("/predict", content=iter([b"{" + b" " * 17_000 + b"}"]), headers={"content-type": "application/json"})
    # Actual-length check must still catch it.
    assert r.status_code == 413


def test_predict_rate_limited(monkeypatch):
    # Shrink the limit so the test sends 3 requests, not 61.
    monkeypatch.setattr(main, "RATE_LIMIT", 2)
    # Within budget: whatever the model state, not a 429.
    for _ in range(2):
        # Each allowed call must reach the endpoint.
        assert client.post("/predict", json=EXAMPLE).status_code != 429
    # Third call exceeds the budget.
    r = client.post("/predict", json=EXAMPLE)
    # Standard over-limit status and message.
    assert r.status_code == 429 and r.json() == {"detail": "Too many requests. Wait a minute and try again."}
    # Clients need a whole positive number of seconds to back off.
    assert int(r.headers["Retry-After"]) >= 1


def test_rate_limit_is_per_ip(monkeypatch):
    # Budget of one makes the second call from the same IP fail.
    monkeypatch.setattr(main, "RATE_LIMIT", 1)
    # First client uses its only request.
    client.post("/predict", json=EXAMPLE, headers={"x-forwarded-for": "1.1.1.1"})
    # A different forwarded client still has its own budget.
    assert client.post("/predict", json=EXAMPLE, headers={"x-forwarded-for": "2.2.2.2, 10.0.0.1"}).status_code != 429


def test_health_never_rate_limited(monkeypatch):
    # Even a zero budget must not touch monitoring.
    monkeypatch.setattr(main, "RATE_LIMIT", 0)
    # Several probes in a row, as a monitor would send.
    for _ in range(3):
        # Health stays 200 regardless of the predict limiter.
        assert client.get("/health").status_code == 200

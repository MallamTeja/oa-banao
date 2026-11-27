"""HTTP service for the Kestrel returns-risk model: one form page plus a JSON predict endpoint."""

# logging so unexpected 500s leave a traceback for engineers.
import logging

# ceil turns a fractional wait into the whole seconds Retry-After requires.
import math

# One lock guards the limiter store; FastAPI runs sync endpoints on a thread pool.
import threading

# Monotonic clock: wall-clock jumps (NTP) must not reset or extend a client's window.
import time

# deque gives O(1) drop-oldest for each client's sliding window.
from collections import deque

# Path keeps lookups independent of the working directory.
from pathlib import Path

# FastAPI gives request validation and JSON errors without hand-written parsing.
from fastapi import Body, FastAPI, HTTPException, Request

# FileResponse streams the single HTML page; no template engine is needed for one static file.
from fastapi.responses import FileResponse, JSONResponse

# One message reused by every "model unavailable" path so ops staff always see the same fix.
NOT_TRAINED = "Model file models/model.joblib is missing. Restore it from git, or put the data pack in data/ and run: python -m kestrel.train"
# Resolved once at import so each GET / is a plain file send.
INDEX_HTML = Path(__file__).parent / "static" / "index.html"

# Title shows up in the auto docs at /docs, useful for reviewers poking the API.
app = FastAPI(title="Kestrel returns-risk")

# One order is ~1 KB; 16 KB leaves headroom while stopping someone parking megabytes on the scorer.
MAX_BODY_BYTES = 16 * 1024
# Generous for a human using the form, tight enough to blunt a scripted scraper; module-level so tests can shrink it.
RATE_LIMIT = 60
# Window length in seconds that RATE_LIMIT applies to.
RATE_WINDOW_S = 60.0
# Cap on tracked IPs so a flood of distinct addresses cannot grow memory without bound.
MAX_TRACKED_IPS = 10_000
# ponytail: per-instance in-memory limiter; Vercel Fluid can run several instances, so the real global
# ceiling is RATE_LIMIT x instances. Upgrade path: Vercel Firewall rate-limit rules, or a shared store (Redis/KV).
_hits: dict[str, deque] = {}
# Guards _hits; requests run concurrently on worker threads.
_hits_lock = threading.Lock()


def _client_ip(request: Request) -> str:
    """First x-forwarded-for hop (Vercel sets it to the real client), else the socket peer."""
    # Behind Vercel the socket peer is the proxy, so the forwarded header is the only per-client key.
    forwarded = request.headers.get("x-forwarded-for")
    # Left-most entry is the original client; later entries are proxies.
    if forwarded:
        # Strip spaces that some proxies add after commas.
        return forwarded.split(",")[0].strip()
    # Local runs and tests have no proxy; request.client can be None under some ASGI servers.
    return request.client.host if request.client else "unknown"


def _retry_after(ip: str) -> int | None:
    """Record one hit for ip; return seconds to wait if over the limit, else None."""
    # Read once so every comparison in this call uses the same instant.
    now = time.monotonic()
    # Lock the whole read-modify-write so two threads cannot both slip under the limit.
    with _hits_lock:
        # Purge only when over the cap, so the common path stays O(1).
        if len(_hits) > MAX_TRACKED_IPS:
            # Drop IPs whose newest hit has aged out; they hold no live budget.
            for stale in [k for k, q in _hits.items() if not q or now - q[-1] >= RATE_WINDOW_S]:
                # Delete outside iteration of the dict itself (list copy above).
                del _hits[stale]
            # Still over cap means a distinct-IP flood; fail open rather than grow memory.
            if len(_hits) > MAX_TRACKED_IPS:
                # Resetting is cheaper than an LRU and only forgives one window of history.
                _hits.clear()
        # New clients start with an empty window.
        q = _hits.setdefault(ip, deque())
        # Slide the window: forget hits older than RATE_WINDOW_S.
        while q and now - q[0] >= RATE_WINDOW_S:
            # Oldest first, so stop at the first in-window hit.
            q.popleft()
        # Over budget: do not record, so a client hammering us cannot extend its own lockout forever.
        if len(q) >= RATE_LIMIT:
            # Wait until the oldest hit leaves the window; at least 1 s so clients never retry instantly.
            return max(1, math.ceil(q[0] + RATE_WINDOW_S - now))
        # Under budget: count this request.
        q.append(now)
    # None tells the caller to proceed.
    return None


# Middleware runs before FastAPI parses JSON, so abusive requests are refused before any work is done.
@app.middleware("http")
async def guard_predict(request: Request, call_next):
    # Only the scorer is expensive; / and /health must stay reachable for staff and monitors.
    if request.method != "POST" or request.url.path != "/predict":
        # Untouched pass-through for every other route.
        return await call_next(request)
    # Rate check first: it is cheap and does not read the body.
    wait = _retry_after(_client_ip(request))
    # Over the limit: tell the client exactly how long to back off.
    if wait is not None:
        # 429 + Retry-After is the standard signal well-behaved clients honour.
        return JSONResponse(
            {"detail": "Too many requests. Wait a minute and try again."},
            status_code=429,
            headers={"Retry-After": str(wait)},
        )
    # Header check lets us refuse an honest oversized upload without reading it.
    declared = request.headers.get("content-length", "")
    # Non-digit values are ignored here; the actual-length check below still applies.
    if declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        # 413 is the HTTP status for "payload too large".
        return _too_large()
    # Header can lie or be absent (chunked), so measure the real bytes; Vercel caps bodies at 4.5 MB upstream.
    if len(await request.body()) > MAX_BODY_BYTES:
        # Same answer as the header path so clients see one behaviour.
        return _too_large()
    # Starlette caches the body we read, so the endpoint can still parse it.
    return await call_next(request)


def _too_large() -> JSONResponse:
    """One 413 response shared by both size checks."""
    # Message tells ops staff what to change, not just that it failed.
    return JSONResponse({"detail": "Order too large. Send one order (max 16 KB)."}, status_code=413)


def _load_model():
    """Return (predict_one, model_ready) or None; imported per call so a model trained after startup is picked up."""
    # Lazy import: kestrel may not exist yet, and the app must still boot and serve the UI.
    try:
        # Imported inside the function so a missing package degrades to 503 instead of crashing startup.
        from kestrel.predict import model_ready, predict_one
    # Any import-time failure (missing module, missing dependency) means "not ready", not "server error".
    except Exception:
        # None signals the caller to answer 503.
        return None
    # Hand both callables back so the caller decides what to do with readiness.
    return predict_one, model_ready


# Serves the ops screen at the root so staff only need the base URL.
@app.get("/", include_in_schema=False)
def index():
    # Plain file response; the page is self-contained with no assets to route.
    return FileResponse(INDEX_HTML, media_type="text/html")


# Liveness plus model status, so a monitor can tell "up" apart from "up but untrained".
@app.get("/health")
def health():
    # Reuse the same lazy loader so /health and /predict never disagree.
    loaded = _load_model()
    # model_ready may itself fail if the model file is corrupt; treat that as not loaded.
    try:
        # True only when kestrel imports and reports the model file present.
        ready = bool(loaded and loaded[1]())
    # A broken model must not turn the health check into a 500.
    except Exception:
        # Report not-loaded instead of crashing the health probe.
        ready = False
    # Shape fixed by the contract the UI and tests rely on.
    return {"status": "ok", "model_loaded": ready}


# Body(...) typed as dict makes FastAPI reject arrays, strings and bad JSON with 422 for us.
@app.post("/predict")
def predict(record: dict = Body(...)):
    # Load per request so training the model does not require a server restart.
    loaded = _load_model()
    # Missing kestrel package or missing model file both get the same polite 503.
    if loaded is None or not loaded[1]():
        # 503 tells the client "try again later", which matches an untrained model.
        raise HTTPException(status_code=503, detail=NOT_TRAINED)
    # Unpack only after the readiness check so we never call predict on a missing model.
    predict_one = loaded[0]
    # Map predictable failures to readable HTTP errors instead of stack traces.
    try:
        # The model layer owns feature logic; this endpoint only transports the result.
        return predict_one(record)
    # Contract: ValueError carries a human message about bad input.
    except ValueError as exc:
        # 422 = the request was understood but the order data is not usable.
        raise HTTPException(status_code=422, detail=str(exc)) from None
    # Model file vanished between the check and the call (e.g. retraining mid-request).
    except FileNotFoundError:
        # Same polite 503 as the pre-check path.
        raise HTTPException(status_code=503, detail=NOT_TRAINED) from None
    # Anything else is our bug; never leak internals to ops staff.
    except Exception:
        # Record the traceback server-side so an on-call engineer can debug what ops staff never see.
        # order_id is user input: strip CR/LF and cap length so it cannot forge extra log lines (CodeQL py/log-injection).
        safe_id = str(record.get("order_id", "")).replace("\r", "").replace("\n", "")[:64]
        # Traceback goes to server logs only.
        logging.getLogger("kestrel.api").exception("predict failed for order %s", safe_id)
        # Generic message keeps the UI friendly; details belong in server logs.
        raise HTTPException(status_code=500, detail="Could not score this order. Please check the fields and try again.") from None

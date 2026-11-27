# Vercel's Python runtime looks for an ASGI `app` in a root entrypoint; re-export the real one so there is a single app.
from app.main import app  # noqa: F401

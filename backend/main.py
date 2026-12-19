"""FastAPI backend: the bridge between the React frontend and PostgreSQL.

Run (from the backend folder, with the virtual environment active):
    uvicorn main:app --reload
Interactive API docs: http://127.0.0.1:8000/docs  (local only; off when APP_ENV=production)
"""

import asyncio
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import security
from db import close_pools, fetch_all, pool
from routers import ask, auth, berths, customs, documents, home, map, port_calls
from services import geofence, nl_query

log = logging.getLogger("geofence")

_geofence_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _geofence_task
    pool.open()      # open DB connections when the server starts
    # load the LLM into GPU memory in the background so the first question is fast
    if security.AI_ENABLED:
        threading.Thread(target=nl_query.warm_up, daemon=True).start()
    # start geofence arrival-detection loop
    _geofence_task = asyncio.create_task(geofence.run_loop())
    log.info("Geofence task started (interval=%ss).", geofence.GEOFENCE_INTERVAL_SEC)
    yield
    # shutdown
    if _geofence_task and not _geofence_task.done():
        _geofence_task.cancel()
        try:
            await _geofence_task
        except asyncio.CancelledError:
            pass
    close_pools()    # and close them when it stops


# The hosted version hides the interactive docs: they list every endpoint and
# let anyone try them, which helps an attacker more than a visitor.
_docs = {} if not security.IS_PROD else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="Port Logistics API", lifespan=lifespan, **_docs)


@app.middleware("http")
async def general_rate_limit(request: Request, call_next):
    """Hosted only: at most API_PER_IP_PER_MIN requests per minute from one IP
    (the AI endpoints and login have stricter limits of their own)."""
    if security.RATE_LIMITS and request.url.path.startswith("/api/") and request.method != "OPTIONS":
        wait = security.too_many(f"api:{security.client_ip(request)}", security.API_PER_IP_PER_MIN, 60)
        if wait:
            return JSONResponse({"detail": f"Too many requests. Please wait {wait} s and try again."},
                                status_code=429, headers={"Retry-After": str(wait)})
    return await call_next(request)


# The React dev server runs on another port (5173), which browsers treat as a
# different site.  CORS tells the browser it may call this API from there.
# Hosted: only the frontend's own address (ALLOWED_ORIGINS), so another web
# site cannot use a visitor's browser to call this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=security.ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", security.STEP_UP_HEADER],
)
# (added last = outermost layer, so even a 429 from the limiter above carries
# the CORS headers and the browser can read its message)

app.include_router(auth.router)
app.include_router(port_calls.router)
app.include_router(berths.router)
app.include_router(customs.router)
app.include_router(ask.router)
app.include_router(documents.router)
app.include_router(home.router)
app.include_router(map.router)


@app.get("/api/health")
def health():
    """Quick check that the API is up and can reach the database."""
    fetch_all("SELECT 1")
    return {"status": "ok"}

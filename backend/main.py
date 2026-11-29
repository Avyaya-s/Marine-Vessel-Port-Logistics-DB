"""FastAPI backend: the bridge between the React frontend and PostgreSQL.

Run (from the backend folder, with the virtual environment active):
    uvicorn main:app --reload
Interactive API docs: http://127.0.0.1:8000/docs
"""

import asyncio
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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


app = FastAPI(title="Port Logistics API", lifespan=lifespan)

# The React dev server runs on another port (5173), which browsers treat as a
# different site.  CORS tells the browser it may call this API from there.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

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

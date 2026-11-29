"""backend/services/geofence.py – Arrival detection via MongoDB geofence.

Periodically queries ship_location for vessels inside the anchorage polygon
and writes ata to port_call; the set_call_status trigger then sets call_status.

Shared helper mark_arrived() is also called by the manual /set-arrived endpoint.
"""

import asyncio
import logging
import os
import sys
from datetime import timezone
from pathlib import Path

from dotenv import load_dotenv

# ── env ──────────────────────────────────────────────────────────────────────
# Support running from the backend/ folder or the project root.
_env_path = Path(__file__).parent.parent / ".env"
load_dotenv(_env_path)

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB  = os.environ.get("MONGO_DB",  "port_logistics_live")
GEOFENCE_INTERVAL_SEC = int(os.environ.get("GEOFENCE_INTERVAL_SEC", 60))

# .env port values for consistency check
_ENV_LON = float(os.environ.get("PORT_LON", 80.2985))
_ENV_LAT = float(os.environ.get("PORT_LAT", 13.0836))

# ── Polygon: import from data/port_config.py (do not duplicate) ──────────────
_repo_root = Path(__file__).resolve().parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from data.port_config import ANCHORAGE_POLYGON, PORT_LON, PORT_LAT  # noqa: E402

log = logging.getLogger("geofence")
if not log.handlers and not logging.getLogger().handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s: %(name)s: %(message)s"))
    log.addHandler(_h)
log.setLevel(logging.INFO)

# Warn once if .env values differ from port_config constants
if abs(_ENV_LON - PORT_LON) > 1e-4 or abs(_ENV_LAT - PORT_LAT) > 1e-4:
    log.warning(
        "Geofence: .env PORT_LON/PORT_LAT (%s, %s) differ from port_config (%s, %s).",
        _ENV_LON, _ENV_LAT, PORT_LON, PORT_LAT,
    )

# ── Database pool (imported lazily so the module can be imported without pool open) ──
from db import pool  # noqa: E402


# ─────────────────────────────────────────────────────────────────────────────
# Shared helper
# ─────────────────────────────────────────────────────────────────────────────

def mark_arrived(conn, call_id: int, ata, source: str) -> bool:
    """UPDATE port_call SET ata where ata IS NULL AND status=Expected.

    Returns True if exactly one row was updated.  The set_call_status trigger
    fires automatically and sets call_status = 'Waiting'.  Never set any other
    column here.
    """
    cur = conn.execute(
        """
        UPDATE port_call
           SET ata = %s
         WHERE call_id = %s
           AND ata IS NULL
           AND call_status = 'Expected'
        """,
        (ata, call_id),
    )
    if cur.rowcount == 1:
        log.info("ARRIVAL call_id=%s ata=%s source=%s", call_id, ata, source)
        return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
# Sync detection function
# ─────────────────────────────────────────────────────────────────────────────

def detect_arrivals() -> list[dict]:
    """Query Mongo for in-polygon pings; write ata to PostgreSQL for matches.

    Returns a list of {call_id, ata} dicts for each arrival written.
    """
    from pymongo import MongoClient, ASCENDING  # local import: Mongo may be down

    written = []

    # ── 1. Load Expected calls from PostgreSQL ───────────────────────────────
    with pool.connection() as conn:
        all_rows = conn.execute(
            """
            SELECT pc.call_id, pc.imo_number, v.mmsi, pc.eta
              FROM port_call pc
              JOIN vessel v ON v.imo_number = pc.imo_number
             WHERE pc.call_status = 'Expected'
               AND pc.ata IS NULL
               AND v.mmsi IS NOT NULL
             ORDER BY pc.eta ASC, pc.call_id ASC
            """
        ).fetchall()

    # Evaluate ONLY the earliest-eta Expected call per vessel (imo_number).
    seen_imos: set[str] = set()
    rows = []
    for r in all_rows:
        if r["imo_number"] not in seen_imos:
            seen_imos.add(r["imo_number"])
            rows.append(r)

    if not rows:
        return written

    # Skip vessels that already have an open visit (ata IS NOT NULL AND atd IS NULL,
    # i.e. Waiting or Berthed).  A second Expected call of the same vessel must not
    # be promoted while the vessel is still on its current visit.
    with pool.connection() as conn:
        open_imos = {
            r["imo_number"]
            for r in conn.execute(
                """
                SELECT DISTINCT imo_number
                  FROM port_call
                 WHERE ata IS NOT NULL
                   AND atd IS NULL
                """
            ).fetchall()
        }
    rows = [r for r in rows if r["imo_number"] not in open_imos]

    if not rows:
        return written

    # Skip vessels that already have an open visit (ata IS NOT NULL AND atd IS NULL,
    # i.e. Waiting or Berthed).  A second Expected call of the same vessel must not
    # be promoted while the vessel is still on its current visit.
    with pool.connection() as conn:
        open_imos = {
            r["imo_number"]
            for r in conn.execute(
                """
                SELECT DISTINCT imo_number
                  FROM port_call
                 WHERE ata IS NOT NULL
                   AND atd IS NULL
                """
            ).fetchall()
        }
    rows = [r for r in rows if r["imo_number"] not in open_imos]

    if not rows:
        return written

    # ── 2. Connect to MongoDB ────────────────────────────────────────────────
    mongo_url = os.environ.get("MONGO_URL", MONGO_URL)
    mongo_db_name = os.environ.get("MONGO_DB", MONGO_DB)
    client = MongoClient(mongo_url, serverSelectionTimeoutMS=2000)
    try:
        client.admin.command("ping")
    except Exception as exc:
        log.error("detect_arrivals: MongoDB unreachable (%s): %s", mongo_url, exc)
        client.close()
        return written

    sl = client[mongo_db_name]["ship_location"]

    for row in rows:
        call_id = row["call_id"]
        mmsi    = row["mmsi"]
        eta     = row["eta"]  # timezone-aware (TIMESTAMPTZ from psycopg)

        try:
            # Convert eta to naive UTC to match MongoDB ts storage
            eta_utc = (
                eta.astimezone(timezone.utc).replace(tzinfo=None)
                if eta.tzinfo else eta
            )
            from datetime import datetime, timedelta
            now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
            # Match pings near the call's ETA window (±2 days) or recent live pings
            # (last 24h, e.g. demo_arrival) so an Expected call never steals an
            # unrelated future call's historical anchorage pings.
            ts_filter = {
                "$or": [
                    {"ts": {"$gte": eta_utc - timedelta(days=2),
                            "$lte": eta_utc + timedelta(days=2)}},
                    {"ts": {"$gte": now_naive - timedelta(hours=24)}},
                ]
            }

            # Find the EARLIEST ping inside the polygon
            doc = sl.find_one(
                {
                    "mmsi": str(mmsi),
                    **ts_filter,
                    "loc":  {"$geoWithin": {"$geometry": ANCHORAGE_POLYGON}},
                },
                sort=[("ts", ASCENDING)],
            )

            if doc is None:
                continue

            # Make ts timezone-aware UTC (Mongo returns naive UTC datetimes)
            raw_ts = doc["ts"]
            if raw_ts.tzinfo is None:
                ping_ts = raw_ts.replace(tzinfo=timezone.utc)
            else:
                ping_ts = raw_ts.astimezone(timezone.utc)

            # ── 3. Write ata, commit per call ────────────────────────────────
            with pool.connection() as conn:
                ok = mark_arrived(conn, call_id, ping_ts, source="geofence")
                if ok:
                    written.append({"call_id": call_id, "ata": ping_ts})

        except Exception as exc:
            log.exception("detect_arrivals: error on call_id=%s: %s", call_id, exc)
            # continue to next call; do not let one failure stop others

    client.close()
    return written


# ─────────────────────────────────────────────────────────────────────────────
# Async loop
# ─────────────────────────────────────────────────────────────────────────────

async def run_loop() -> None:
    """Run detect_arrivals() every GEOFENCE_INTERVAL_SEC seconds."""
    log.info("Geofence loop started (interval=%ss).", GEOFENCE_INTERVAL_SEC)
    while True:
        try:
            arrived = await asyncio.to_thread(detect_arrivals)
            if arrived:
                log.info("Geofence: %d arrival(s) detected this cycle.", len(arrived))
        except asyncio.CancelledError:
            log.info("Geofence loop cancelled.")
            raise
        except Exception as exc:
            log.error("Geofence loop error: %s", exc)
        await asyncio.sleep(GEOFENCE_INTERVAL_SEC)

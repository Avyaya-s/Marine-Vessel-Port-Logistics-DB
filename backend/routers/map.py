"""Live map: the SQL-NoSQL join.

  PostgreSQL  which ships matter right now (calls not yet departed), with
              vessel names, call status and agent  (port_call ⋈ vessel ⋈ company)
  MongoDB     where each of those ships is: its latest AIS position from the
              ship_location time-series collection
  join key    MMSI (vessel.mmsi = ship_location.mmsi)

Agents see only their own company's ships, like every other endpoint.
"""

import sys
from datetime import timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pymongo.errors import PyMongoError

from auth import ANY, require
from db import fetch_all
from mongo import mongo_db
from routers.port_calls import agent_company

# shared port geometry (anchorage centre, radius, polygon) lives in data/port_config.py
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "data"))
from port_config import (ANCHORAGE_POLYGON, ANCHORAGE_RADIUS_KM, PORT_LAT,  # noqa: E402
                         PORT_LON, haversine_km)

router = APIRouter(prefix="/api/map", tags=["live map"])

# one row per ship: its most relevant open call (berthed, then waiting, then
# the next expected arrival).  A ship can have two future calls.
VESSELS_SQL = """
    SELECT DISTINCT ON (v.mmsi)
           v.mmsi, v.imo_number, v.vessel_name, v.vessel_type, v.flag, v.loa, v.draft,
           p.call_id, p.call_status, p.eta, p.predicted_eta, p.ata, p.atb,
           p.berth_number, p.berth_start, c.company_name AS agent
    FROM port_call p
    JOIN vessel  v USING (imo_number)
    JOIN company c ON c.company_id = p.agent_id
    WHERE p.call_status <> 'Departed'
      AND (%(co)s::int IS NULL OR p.agent_id = %(co)s::int)
    ORDER BY v.mmsi,
             array_position(ARRAY['Berthed','Waiting','Expected'], p.call_status::text),
             p.eta
"""


def _utc(ts):
    """Mongo returns naive UTC datetimes; label them as UTC for the browser."""
    return ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts


def _mongo_error(e: Exception):
    raise HTTPException(503, f"MongoDB is not reachable ({type(e).__name__}). Is the MongoDB service running?")


@router.get("/vessels")
def vessels(user: dict = Depends(require(*ANY))):
    """Latest AIS position of every ship with an open port call."""
    ships = fetch_all(VESSELS_SQL, {"co": agent_company(user)})
    mmsis = [s["mmsi"] for s in ships]
    try:
        latest = {d["_id"]: d for d in mongo_db["ship_location"].aggregate([
            {"$match": {"mmsi": {"$in": mmsis}}},
            {"$sort": {"mmsi": 1, "ts": -1}},
            {"$group": {"_id": "$mmsi", "ts": {"$first": "$ts"}, "loc": {"$first": "$loc"},
                        "speed": {"$first": "$speed"}, "course": {"$first": "$course"},
                        "heading": {"$first": "$heading"}, "nav_status": {"$first": "$nav_status"}}},
        ])}
    except PyMongoError as e:
        _mongo_error(e)

    out = []
    for s in ships:
        p = latest.get(s["mmsi"])
        if p is None:
            out.append({**s, "position": None})
            continue
        lon, lat = p["loc"]["coordinates"]
        dist = haversine_km(PORT_LAT, PORT_LON, lat, lon)
        out.append({**s, "position": {
            "lat": lat, "lon": lon, "ts": _utc(p["ts"]), "speed": p["speed"], "course": p["course"],
            "heading": p["heading"], "nav_status": p["nav_status"],
            "dist_km": round(dist, 1), "in_anchorage": dist <= ANCHORAGE_RADIUS_KM,
        }})
    return {
        "anchorage": {"polygon": ANCHORAGE_POLYGON, "center": [PORT_LAT, PORT_LON], "radius_km": ANCHORAGE_RADIUS_KM},
        "vessels": out,
    }


@router.get("/track/{mmsi}")
def track(mmsi: str, hours: int = Query(24, ge=1, le=168), user: dict = Depends(require(*ANY))):
    """The ship's recent track: AIS positions over the `hours` before its last report."""
    allowed = fetch_all(VESSELS_SQL, {"co": agent_company(user)})
    if mmsi not in {s["mmsi"] for s in allowed}:
        raise HTTPException(404, "No open port call for this ship")   # also hides other agents' ships
    col = mongo_db["ship_location"]
    try:
        last = col.find_one({"mmsi": mmsi}, sort=[("ts", -1)], projection={"ts": 1})
        if last is None:
            return []
        docs = col.find({"mmsi": mmsi, "ts": {"$gte": last["ts"] - timedelta(hours=hours)}},
                        projection={"_id": 0, "ts": 1, "loc": 1, "speed": 1}).sort("ts", 1).limit(1000)
        return [{"ts": _utc(d["ts"]), "lat": d["loc"]["coordinates"][1], "lon": d["loc"]["coordinates"][0],
                 "speed": d["speed"]} for d in docs]
    except PyMongoError as e:
        _mongo_error(e)

"""
data/mongo_setup.py
===================
Create MongoDB time-series collections for the Marine Port Logistics project.
Idempotent: safe to run multiple times; never drops data.

Collections created
-------------------
ship_location
  time-series: timeField="ts", metaField="mmsi", granularity="minutes"
  Intended fields per document:
    mmsi        str   – 9-digit vessel radio ID (links to vessel.mmsi in PG)
    ts          datetime (UTC) – AIS ping timestamp
    loc         GeoJSON Point {"type": "Point", "coordinates": [lon, lat]}
    speed       float  – knots over ground
    course      float  – degrees (0-360)
    heading     int    – degrees (0-359)
    nav_status  int    – AIS navigational status code

weather_log
  time-series: timeField="ts", metaField="zone", granularity="hours"
  Intended fields per document:
    zone        str    – geographic zone identifier (e.g. "Chennai")
    ts          datetime (UTC) – observation timestamp
    wind_speed  float  – m/s
    wave_height float  – metres
    visibility  float  – km
    condition   str    – weather description

Usage
-----
    python data/mongo_setup.py          # from project root
    MONGO_URL=... python data/mongo_setup.py
"""

import os
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Load .env from backend/ (python-dotenv is already installed)
# ---------------------------------------------------------------------------
try:
    from dotenv import load_dotenv
    _env = Path(__file__).parent.parent / "backend" / ".env"
    load_dotenv(_env)
except ImportError:
    # Fallback: parse manually
    _env = Path(__file__).parent.parent / "backend" / ".env"
    if _env.exists():
        for _line in _env.read_text(encoding="utf-8").splitlines():
            _line = _line.strip()
            if _line and not _line.startswith("#") and "=" in _line:
                _k, _, _v = _line.partition("=")
                os.environ.setdefault(_k.strip(), _v.strip())

MONGO_URL: str = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB: str = os.environ.get("MONGO_DB", "port_logistics_live")

try:
    from pymongo import MongoClient, GEOSPHERE
    from pymongo.errors import OperationFailure
except ImportError:
    sys.exit("pymongo is not installed. Run: pip install 'pymongo>=4.9'")

# ---------------------------------------------------------------------------
# Ping first
# ---------------------------------------------------------------------------
client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=3000)
try:
    client.admin.command("ping")
except Exception:
    print(f"MongoDB not reachable at {MONGO_URL}")
    sys.exit(1)

db = client[MONGO_DB]
existing = set(db.list_collection_names())

# ---------------------------------------------------------------------------
# ship_location
# ---------------------------------------------------------------------------
if "ship_location" not in existing:
    db.create_collection(
        "ship_location",
        timeseries={
            "timeField": "ts",
            "metaField": "mmsi",
            "granularity": "minutes",
        },
    )

# 2dsphere index on "loc".
# MongoDB 5.0+ supports 2dsphere on time-series collections when the field is
# in the data (not meta/time) part of the document.
try:
    db["ship_location"].create_index([("loc", GEOSPHERE)], name="loc_2dsphere")
    _idx_note = "(2dsphere index created)"
except OperationFailure as e:
    # Report the exact error from MongoDB, then continue without the index.
    print(
        f"WARNING: 2dsphere index on ship_location.loc could not be created.\n"
        f"  MongoDB error: {e.details.get('errmsg', str(e))}\n"
        f"  Geofence queries will not work until this is resolved."
    )
    _idx_note = "(2dsphere index FAILED – see warning above)"

print(f"ship_location OK · weather_log ", end="", flush=True)

# ---------------------------------------------------------------------------
# weather_log
# ---------------------------------------------------------------------------
if "weather_log" not in existing:
    db.create_collection(
        "weather_log",
        timeseries={
            "timeField": "ts",
            "metaField": "zone",
            "granularity": "hours",
        },
    )

print("OK")

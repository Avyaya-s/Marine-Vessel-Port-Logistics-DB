"""data/demo_arrival.py – Insert demo AIS pings to trigger the geofence.

Usage:
    python data/demo_arrival.py --call-id N          # insert 12 approaching pings
    python data/demo_arrival.py --undo --call-id N   # delete demo pings; NULL ata

Document shape matches ais_replay.py:
  {mmsi (str), ts (naive UTC datetime), loc (GeoJSON Point), speed, course,
   heading, nav_status, demo (bool: True)}
"""

import argparse
import os
import random
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

from dotenv import load_dotenv

# ── env ──────────────────────────────────────────────────────────────────────
load_dotenv(Path(__file__).parent.parent / "backend" / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]
MONGO_URL    = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB     = os.environ.get("MONGO_DB",  "port_logistics_live")

# ── port_config ───────────────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))
from port_config import (
    PORT_LAT, PORT_LON, ANCHORAGE_POLYGON,
    destination_point, point_in_anchorage,
    sea_bearing, course_from_sea,
)

SEED = 42
STEP_MIN = 10
STEP_SEC = STEP_MIN * 60
N_PINGS  = 12          # total pings (approach + inside)
START_DIST_KM = 25.0   # start ~25 km from port


def build_pings(mmsi: str, now_utc: datetime) -> list[dict]:
    """Return 12 pings, last ones inside the anchorage.

    The first in-polygon ping ts = now_utc - 1 minute.
    All earlier pings are outside the polygon (asserted).
    """
    rng = random.Random(SEED)

    # Inbound bearing: pick one that keeps pings outside until near end
    inbound_bearing = course_from_sea(rng)       # approach from the sea side only
    # Destination anchor point: seaward side of the port, strictly inside
    anc_lat, anc_lon = destination_point(PORT_LAT, PORT_LON,
                                          sea_bearing(rng), rng.uniform(0.8, 2.0))
    if not point_in_anchorage(anc_lon, anc_lat):
        anc_lat, anc_lon = PORT_LAT, PORT_LON

    # ts of the first in-polygon ping: now - 1 min
    first_in_poly_ts = now_utc - timedelta(minutes=1)

    # Build backwards from first_in_poly_ts, then prepend earlier outside pings
    # The last ping in the returned list is the most recent (now_utc-1min or later)

    # We want 12 pings spaced 10 min apart; the LAST ping is inside.
    # To have several inside (anchor pings after entry), put entry at ping index 10 (0-based)
    # → pings 0-9 outside, ping 10 = first in-polygon, ping 11 = second inside.

    pings = []
    # Work backwards from the first in-polygon ts
    for step in range(N_PINGS - 1, -1, -1):
        # step 0 = oldest, step N_PINGS-1 = most recent
        # first_in_poly is at index N_PINGS - 2 (second to last)
        offset_from_entry = step - (N_PINGS - 2)   # negative = before entry
        ts = first_in_poly_ts + timedelta(seconds=offset_from_entry * STEP_SEC)

        if offset_from_entry < 0:
            # Outside: approach from START_DIST_KM
            steps_before = -(offset_from_entry)
            # Place along reverse bearing at increasing distance
            dist_km = max(0.5, steps_before * 3.0)  # ~3 km per 10-min step at sea
            lat, lon = destination_point(PORT_LAT, PORT_LON,
                                          (inbound_bearing + 180) % 360,
                                          min(dist_km, START_DIST_KM))
            # Ensure outside
            if point_in_anchorage(lon, lat):
                lat, lon = destination_point(lat, lon,
                                              (inbound_bearing + 180) % 360,
                                              5.5)
            assert not point_in_anchorage(lon, lat), \
                f"Pre-entry ping #{step} inside anchorage: ({lat:.4f},{lon:.4f})"
            spd  = round(10 + rng.random() * 8, 1)
            nav  = 0
        else:
            # Inside anchorage
            lat, lon = anc_lat, anc_lon
            spd  = round(rng.random(), 1)
            nav  = 1

        course = int(inbound_bearing) % 360
        pings.append({
            "mmsi":       str(mmsi),
            "ts":         ts.replace(tzinfo=None),   # store as naive UTC (matches ais_replay)
            "loc":        {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
            "speed":      spd,
            "course":     course,
            "heading":    (course + rng.randint(-3, 3)) % 360,
            "nav_status": nav,
            "demo":       True,
        })

    # pings are in ts-ascending order after the reverse iteration above?
    # Actually we inserted in reverse order (step N_PINGS-1 first in loop),
    # so we need to sort:
    pings.sort(key=lambda d: d["ts"])
    return pings, first_in_poly_ts


# ── main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Insert demo AIS pings to trigger geofence arrival detection."
    )
    parser.add_argument("--call-id", type=int, required=True,
                        help="Port call ID (must be Expected with ata NULL)")
    parser.add_argument("--undo", action="store_true",
                        help="Remove demo pings and NULL the ata for this call")
    args = parser.parse_args()

    import psycopg
    from psycopg.rows import dict_row
    from pymongo import MongoClient

    conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)

    # ── look up the call ──────────────────────────────────────────────────────
    row = conn.execute(
        """
        SELECT pc.call_id, pc.imo_number, pc.call_status, pc.ata, pc.eta, v.mmsi
          FROM port_call pc
          JOIN vessel v ON v.imo_number = pc.imo_number
         WHERE pc.call_id = %s
        """,
        (args.call_id,),
    ).fetchone()

    if row is None:
        print(f"ERROR: port call {args.call_id} not found.")
        conn.close()
        sys.exit(1)

    imo_number = row["imo_number"]
    mmsi = row["mmsi"]

    if args.undo:
        # ── 1. Read first in-polygon demo ping ts BEFORE deleting ────────────
        mongo = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
        sl = mongo[MONGO_DB]["ship_location"]
        first_doc = sl.find_one(
            {
                "mmsi": str(mmsi),
                "demo": True,
                "loc":  {"$geoWithin": {"$geometry": ANCHORAGE_POLYGON}},
            },
            sort=[("ts", 1)],
        )

        # ── 2. Reset ata = NULL for matching calls of this vessel ────────────
        reset_ids = []
        try:
            if first_doc is not None:
                raw_ts = first_doc["ts"]
                ping_ts = (
                    raw_ts.replace(tzinfo=timezone.utc)
                    if raw_ts.tzinfo is None else raw_ts.astimezone(timezone.utc)
                )
                ping_ms = ping_ts.replace(microsecond=(ping_ts.microsecond // 1000) * 1000)
                reset_rows = conn.execute(
                    """
                    UPDATE port_call
                       SET ata = NULL
                     WHERE imo_number = %s
                       AND ata IS NOT NULL
                       AND ABS(EXTRACT(EPOCH FROM (ata - %s))) < 1.0
                    RETURNING call_id
                    """,
                    (imo_number, ping_ms),
                ).fetchall()
            else:
                reset_rows = conn.execute(
                    "UPDATE port_call SET ata = NULL WHERE call_id = %s AND ata IS NOT NULL RETURNING call_id",
                    (args.call_id,),
                ).fetchall()
            conn.commit()
            reset_ids = [r["call_id"] for r in reset_rows]
            print(f"Reset ata=NULL for call_ids={reset_ids}.")
        except Exception as e:
            print(f"ERROR NULLing ata: {e}")
            mongo.close()
            conn.close()
            sys.exit(1)

        # ── 3. Delete demo pings ─────────────────────────────────────────────
        result = sl.delete_many({"mmsi": str(mmsi), "demo": True})
        print(f"Deleted {result.deleted_count} demo pings for mmsi={mmsi}.")
        mongo.close()
        conn.close()
        return

    # ── insert pings ──────────────────────────────────────────────────────────
    if row["call_status"] != "Expected" or row["ata"] is not None:
        print(f"ERROR: call {args.call_id} is not Expected with ata NULL "
              f"(status={row['call_status']}, ata={row['ata']}).")
        conn.close()
        sys.exit(1)

    if not mmsi:
        print(f"ERROR: vessel for call {args.call_id} has no mmsi.")
        conn.close()
        sys.exit(1)

    earliest = conn.execute(
        """
        SELECT call_id
          FROM port_call
         WHERE imo_number = %s
           AND call_status = 'Expected'
           AND ata IS NULL
         ORDER BY eta ASC, call_id ASC
         LIMIT 1
        """,
        (imo_number,),
    ).fetchone()
    if earliest and earliest["call_id"] != args.call_id:
        print(f"ERROR: call {args.call_id} is not the earliest-eta Expected call for imo {imo_number}; "
              f"earliest Expected call is call_id={earliest['call_id']}.")
        conn.close()
        sys.exit(1)

    conn.close()

    now_utc = datetime.now(timezone.utc)
    pings, first_in_poly_ts = build_pings(mmsi, now_utc)

    mongo = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
    mongo[MONGO_DB]["ship_location"].insert_many(pings)
    mongo.close()

    print(f"Inserted {len(pings)} demo pings for mmsi={mmsi}.")
    print(f"First in-polygon ts (UTC): {first_in_poly_ts.isoformat()}")


if __name__ == "__main__":
    main()

"""
data/ais_replay.py – Generate synthetic AIS track data and load into MongoDB ship_location.

Usage:
    python data/ais_replay.py              # replay mode (historical timestamps)
    python data/ais_replay.py --live       # shift timestamps so last ping = now UTC
    python data/ais_replay.py --reset      # delete all ship_location docs then replay

Idempotent: deletes existing docs for the loaded vessel MMSIs before inserting.

Collections written: ship_location (time-series, timeField=ts, metaField=mmsi)
Document shape:
  {
    mmsi: str (9 digits),
    ts: datetime (UTC, timezone-aware),
    loc: {type: "Point", coordinates: [lon, lat]},
    speed: float (knots),
    course: int (0-359),
    heading: int (0-359),
    nav_status: int  # 0=under way, 1=at anchor
  }
"""
import sys
import random
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

from dotenv import load_dotenv
import os
import psycopg
from pymongo import MongoClient

# ── Env / config ─────────────────────────────────────────────────────────────
load_dotenv(Path(__file__).parent.parent / "backend" / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "port_logistics_live")

# "Now" constant matches generate_data.py so output is reproducible
NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
NOW_UTC = NOW.astimezone(timezone.utc)

# ── Port geometry ─────────────────────────────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))
from port_config import (
    PORT_LON, PORT_LAT, ANCHORAGE_RADIUS_KM,
    haversine_km, destination_point, point_in_anchorage,
    sea_bearing, course_from_sea,
)

SEED = 42
rng = random.Random(SEED)

STEP_MIN = 10          # minutes between pings
STEP_SEC = STEP_MIN * 60
TRACK_HOURS = 12       # max look-back before ata
NEAR_THRESHOLD_KM = 30 # speed transition zone

BATCH_SIZE = 5000


# ── Helpers ───────────────────────────────────────────────────────────────────

def _random_speed(dist_km: float) -> float:
    """Speed in knots depending on distance from port."""
    if dist_km < NEAR_THRESHOLD_KM:
        return rng.uniform(2.0, 5.0)
    return rng.uniform(10.0, 18.0)


def _ensure_outside(lat: float, lon: float, outward_bearing: float) -> tuple:
    """If point is inside anchorage, push it outward along outward_bearing until outside."""
    while point_in_anchorage(lon, lat):
        d = haversine_km(PORT_LAT, PORT_LON, lat, lon)
        push_km = max(0.6, ANCHORAGE_RADIUS_KM - d + 0.6)
        lat, lon = destination_point(lat, lon, outward_bearing, push_km)
    return lat, lon


def _jitter_inside(base_lat: float, base_lon: float, radius_km: float = 1.0) -> tuple:
    """Random point inside the anchorage polygon, near base point."""
    for _ in range(20):
        bear = rng.uniform(0, 360)
        dist = rng.uniform(0, radius_km)
        lat2, lon2 = destination_point(base_lat, base_lon, bear, dist)
        if point_in_anchorage(lon2, lat2):
            return lat2, lon2
    return base_lat, base_lon


def build_inbound_track(ata: datetime, inbound_bearing: float,
                         anchor_lat: float, anchor_lon: float) -> list:
    """
    Build track backwards from ata. Returns list of dicts ordered by ts ascending.
    The ping at ts==ata is the first ping INSIDE the polygon.
    All earlier pings are OUTSIDE.
    """
    pings = []
    cur_lat, cur_lon = anchor_lat, anchor_lon
    cur_ts = ata

    # Ping AT ata – inside polygon
    assert point_in_anchorage(cur_lon, cur_lat), \
        f"Anchor point ({cur_lat:.4f},{cur_lon:.4f}) not inside anchorage!"

    dist_to_port = haversine_km(PORT_LAT, PORT_LON, cur_lat, cur_lon)
    spd = _random_speed(dist_to_port)
    course = int(inbound_bearing) % 360
    pings.append({
        "ts": cur_ts.astimezone(timezone.utc),
        "lat": cur_lat, "lon": cur_lon,
        "speed": round(spd, 1), "course": course,
        "heading": (course + rng.randint(-3, 3)) % 360,
        "nav_status": 0,
    })

    steps_back = int(TRACK_HOURS * 60 / STEP_MIN)
    for _ in range(steps_back):
        cur_ts = cur_ts - timedelta(seconds=STEP_SEC)
        dist_to_port = haversine_km(PORT_LAT, PORT_LON, cur_lat, cur_lon)
        spd = _random_speed(dist_to_port)
        step_km = spd * 1.852 * (STEP_MIN / 60)
        # Move BACKWARDS = go in direction (inbound_bearing + 180)
        reverse_bear = (inbound_bearing + 180) % 360
        new_lat, new_lon = destination_point(cur_lat, cur_lon, reverse_bear, step_km)
        new_lat, new_lon = _ensure_outside(new_lat, new_lon, reverse_bear)
        assert not point_in_anchorage(new_lon, new_lat), \
            f"Inbound pre-ATA ping still inside anchorage! ({new_lat:.4f},{new_lon:.4f})"
        cur_lat, cur_lon = new_lat, new_lon
        course = int(inbound_bearing) % 360
        pings.append({
            "ts": cur_ts.astimezone(timezone.utc),
            "lat": cur_lat, "lon": cur_lon,
            "speed": round(spd, 1), "course": course,
            "heading": (course + rng.randint(-3, 3)) % 360,
            "nav_status": 0,
        })

    pings.reverse()  # oldest first
    return pings


def build_anchor_track(ata: datetime, atb_or_end: datetime,
                        anchor_lat: float, anchor_lon: float) -> list:
    """Pings from ata to atb_or_end inside anchorage, speed≈0, nav_status=1."""
    pings = []
    cur_ts = ata + timedelta(seconds=STEP_SEC)
    while cur_ts <= atb_or_end:
        lat2, lon2 = _jitter_inside(anchor_lat, anchor_lon, 0.5)
        pings.append({
            "ts": cur_ts.astimezone(timezone.utc),
            "lat": lat2, "lon": lon2,
            "speed": round(rng.uniform(0, 1), 1),
            "course": rng.randint(0, 359),
            "heading": rng.randint(0, 359),
            "nav_status": 1,
        })
        cur_ts += timedelta(seconds=STEP_SEC)
    return pings


def build_expected_track(eta: datetime) -> list:
    """
    For Expected calls (no ata): track ending at NOW, 20-60 km from port,
    all points outside anchorage, nav_status=0.
    """
    bearing_to_port = course_from_sea(rng)          # approach from the sea side only
    dist_from_port = rng.uniform(20, 60)
    # End point of track (closest to port, still outside)
    end_lat, end_lon = destination_point(PORT_LAT, PORT_LON,
                                          (bearing_to_port + 180) % 360, dist_from_port)
    # Make sure it's outside
    if point_in_anchorage(end_lon, end_lat):
        end_lat, end_lon = destination_point(end_lat, end_lon,
                                              (bearing_to_port + 180) % 360,
                                              ANCHORAGE_RADIUS_KM + 1)

    pings = []
    cur_lat, cur_lon = end_lat, end_lon
    cur_ts = NOW_UTC
    steps = int(TRACK_HOURS * 60 / STEP_MIN)
    for _ in range(steps):
        assert not point_in_anchorage(cur_lon, cur_lat), \
            f"Expected call ping inside anchorage! ({cur_lat:.4f},{cur_lon:.4f})"
        spd = rng.uniform(10, 18)
        course = int(bearing_to_port) % 360
        pings.append({
            "ts": cur_ts.astimezone(timezone.utc),
            "lat": cur_lat, "lon": cur_lon,
            "speed": round(spd, 1), "course": course,
            "heading": (course + rng.randint(-3, 3)) % 360,
            "nav_status": 0,
        })
        step_km = spd * 1.852 * (STEP_MIN / 60)
        cur_ts = cur_ts - timedelta(seconds=STEP_SEC)
        new_lat, new_lon = destination_point(cur_lat, cur_lon,
                                              (bearing_to_port + 180) % 360, step_km)
        cur_lat, cur_lon = new_lat, new_lon

    pings.reverse()
    return pings


def pings_to_docs(pings: list, mmsi: str, time_offset: timedelta = None) -> list:
    docs = []
    for p in pings:
        ts = p["ts"]
        if time_offset:
            ts = ts + time_offset
        docs.append({
            "mmsi": mmsi,
            "ts": ts,
            "loc": {"type": "Point", "coordinates": [round(p["lon"], 6), round(p["lat"], 6)]},
            "speed": p["speed"],
            "course": p["course"],
            "heading": p["heading"],
            "nav_status": p["nav_status"],
        })
    return docs


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true",
                        help="Shift timestamps so last ping = now UTC")
    parser.add_argument("--reset", action="store_true",
                        help="Delete ALL ship_location docs before inserting")
    args = parser.parse_args()

    # ── Load from PostgreSQL ──────────────────────────────────────────────────
    print("Connecting to PostgreSQL …")
    with psycopg.connect(DATABASE_URL) as conn:
        vessels = {
            row[0]: row[1]  # imo -> mmsi
            for row in conn.execute(
                "SELECT imo_number, mmsi FROM vessel ORDER BY imo_number"
            )
        }
        calls_raw = list(conn.execute(
            """
            SELECT call_id, imo_number, eta, ata, atb, atd, call_status
            FROM port_call
            ORDER BY imo_number, eta
            """
        ))

    print(f"  {len(vessels)} vessels, {len(calls_raw)} port calls loaded.")

    # ── Connect to MongoDB ────────────────────────────────────────────────────
    client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
    db = client[MONGO_DB]
    col = db["ship_location"]

    if args.reset:
        result = col.delete_many({})
        print(f"  --reset: deleted {result.deleted_count} existing docs.")

    # ── Group calls by vessel ─────────────────────────────────────────────────
    from collections import defaultdict
    vessel_calls = defaultdict(list)
    for row in calls_raw:
        call_id, imo, eta, ata, atb, atd, status = row
        vessel_calls[imo].append({
            "call_id": call_id, "imo": imo,
            "eta": eta, "ata": ata, "atb": atb, "atd": atd, "status": status,
        })

    # ── Build tracks ──────────────────────────────────────────────────────────
    all_docs = []
    expected_count = arrived_count = 0

    for imo, calls in vessel_calls.items():
        mmsi = vessels.get(imo)
        if not mmsi:
            continue

        # Delete existing docs for this MMSI (idempotency)
        if not args.reset:
            col.delete_many({"mmsi": mmsi})

        # Assign anchor point strictly inside (max 2km from centre = well within 5km)
        anc_bear = sea_bearing(rng)             # anchor on the seaward side of the port
        anc_dist = rng.uniform(0.8, 2.0)  # hard cap at 2km to stay clear of boundary
        anc_lat, anc_lon = destination_point(PORT_LAT, PORT_LON, anc_bear, anc_dist)
        # Defensive: if still somehow outside, use port centre
        if not point_in_anchorage(anc_lon, anc_lat):
            anc_lat, anc_lon = PORT_LAT, PORT_LON

        inbound_bearing = course_from_sea(rng)  # arrive from the Bay of Bengal, not over land

        vessel_docs = []
        for c in calls:
            if c["status"] == "Expected":
                pings = build_expected_track(c["eta"])
                expected_count += 1
            else:
                # Has ata
                ata = c["ata"]
                if hasattr(ata, "astimezone"):
                    ata_utc = ata.astimezone(timezone.utc)
                else:
                    ata_utc = ata.replace(tzinfo=timezone.utc)

                atb = c["atb"]
                anchor_end = ata_utc + timedelta(hours=2)
                if atb is not None:
                    atb_utc = atb.astimezone(timezone.utc) if hasattr(atb, "astimezone") else atb.replace(tzinfo=timezone.utc)
                    anchor_end = min(atb_utc, anchor_end)

                inbound_pings = build_inbound_track(ata_utc, inbound_bearing, anc_lat, anc_lon)
                anchor_pings = build_anchor_track(ata_utc, anchor_end, anc_lat, anc_lon)
                pings = inbound_pings + anchor_pings
                arrived_count += 1

            time_offset = None
            if args.live and pings:
                last_ts = pings[-1]["ts"] if isinstance(pings[-1]["ts"], datetime) else pings[-1]["ts"]
                time_offset = datetime.now(timezone.utc) - last_ts

            vessel_docs.extend(pings_to_docs(pings, mmsi, time_offset))

        all_docs.extend(vessel_docs)

    # ── Insert in batches ─────────────────────────────────────────────────────
    total_inserted = 0
    for i in range(0, len(all_docs), BATCH_SIZE):
        batch = all_docs[i: i + BATCH_SIZE]
        if batch:
            col.insert_many(batch, ordered=False)
            total_inserted += len(batch)

    print(f"  Expected calls: {expected_count}, Arrived calls: {arrived_count}")
    print(f"  Total docs inserted: {total_inserted}")
    print(f"  ship_location count: {col.count_documents({})}")


if __name__ == "__main__":
    main()

"""Quick Phase 3 verification script."""
import os, sys, random
from pathlib import Path
from datetime import timezone, timedelta
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / "backend" / ".env")
sys.path.insert(0, str(Path(__file__).parent))

import psycopg
from pymongo import MongoClient
from port_config import point_in_anchorage

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB  = os.environ.get("MONGO_DB", "port_logistics_live")
DATABASE_URL = os.environ["DATABASE_URL"]

client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
db = client[MONGO_DB]
sl = db["ship_location"]
wl = db["weather_log"]

results = []

# 1. Counts
sl_count = sl.count_documents({})
wl_count = wl.count_documents({})
results.append(("ship_location count >= 10000", sl_count >= 10000, sl_count))
results.append(("weather_log count >= 4000",    wl_count >= 4000,  wl_count))

# 3. MMSI integrity
with psycopg.connect(DATABASE_URL) as conn:
    pg_mmsi = set(r[0] for r in conn.execute("SELECT mmsi FROM vessel"))
    calls_with_ata = list(conn.execute(
        "SELECT call_id, imo_number, ata, mmsi "
        "FROM port_call p JOIN vessel v USING(imo_number) "
        "WHERE ata IS NOT NULL ORDER BY random() LIMIT 5"
    ))
    exp_calls = list(conn.execute(
        "SELECT mmsi, eta FROM port_call p JOIN vessel v USING(imo_number) "
        "WHERE call_status='Expected' LIMIT 5"
    ))
    exp_mmsi = [r[0] for r in exp_calls]

mongo_mmsi = set(d["mmsi"] for d in sl.find({}, {"mmsi": 1, "_id": 0}))
orphans = mongo_mmsi - pg_mmsi
results.append(("No orphan MMSIs in ship_location", len(orphans) == 0, f"{len(orphans)} orphans"))

# 4. First in-polygon ping == ata (within 60s)
pass4 = True
details4 = []
for row in calls_with_ata:
    call_id, imo, ata, mmsi = row
    # psycopg returns timezone-aware datetimes from TIMESTAMPTZ columns
    ata_utc = ata.astimezone(timezone.utc).replace(tzinfo=None)  # strip tz for Mongo query
    docs = list(sl.find(
        {"mmsi": mmsi,
         "ts": {"$gte": ata_utc - timedelta(hours=1),
                "$lte": ata_utc + timedelta(minutes=5)}},
        {"ts": 1, "loc": 1, "_id": 0}
    ).sort("ts", 1))
    in_poly = [d for d in docs
               if point_in_anchorage(d["loc"]["coordinates"][0], d["loc"]["coordinates"][1])]
    if not in_poly:
        details4.append(f"  call {call_id} ({mmsi}): NO in-polygon pings near ata — FAIL")
        pass4 = False
    else:
        # ts stored as naive UTC in MongoDB
        first_ts = in_poly[0]["ts"]  # naive UTC datetime
        diff = abs((first_ts - ata_utc).total_seconds())
        ok = diff <= 60
        details4.append(f"  call {call_id}: diff={diff:.0f}s → {'OK' if ok else 'FAIL'}")
        if not ok:
            pass4 = False
results.append(("First in-polygon ping == ata (5 samples)", pass4, "\n".join(details4)))

# 5. Expected calls: zero in-polygon pings (scoped to each call's time window)
pass5 = True
details5 = []
for mmsi, eta in [(r[0], r[1]) for r in exp_calls]:
    eta_utc = eta.astimezone(timezone.utc).replace(tzinfo=None)
    win_start = eta_utc - timedelta(hours=14)
    win_end   = eta_utc + timedelta(hours=2)
    docs = list(sl.find(
        {"mmsi": mmsi, "ts": {"$gte": win_start, "$lte": win_end}},
        {"loc": 1, "_id": 0}
    ))
    bad = [d for d in docs
           if point_in_anchorage(d["loc"]["coordinates"][0], d["loc"]["coordinates"][1])]
    ok = len(bad) == 0
    details5.append(f"  mmsi={mmsi}: {len(bad)} in-polygon pings → {'OK' if ok else 'FAIL'}")
    if not ok:
        pass5 = False
results.append(("Expected calls: 0 in-polygon pings", pass5, "\n".join(details5)))

# 6. Idempotency check: re-run ais_replay and counts should be unchanged
# (not run here — handled by manual re-run)

print("\n── Phase 3 Verification ──────────────────────────────")
all_pass = True
for label, ok, detail in results:
    status = "PASS" if ok else "FAIL"
    print(f"[{status}] {label}: {detail}")
    if not ok:
        all_pass = False
print(f"\nOverall: {'ALL PASS ✓' if all_pass else 'SOME FAILURES ✗'}")
sys.exit(0 if all_pass else 1)

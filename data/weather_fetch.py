"""
data/weather_fetch.py – Fetch weather data from Open-Meteo and load into MongoDB weather_log.

Usage:
    python data/weather_fetch.py              # fetch real data from Open-Meteo
    python data/weather_fetch.py --synthetic  # generate seeded synthetic data

Idempotent: deletes zone="chennai" docs in the target date range before inserting.

Collections written: weather_log (time-series, timeField=ts, metaField=zone)
Document shape:
  {
    zone: str,              # e.g. "chennai"
    ts: datetime (UTC, timezone-aware),
    wind_speed: float,      # m/s
    wave_height: float,     # metres
    visibility: float,      # metres (optional; None if not available)
    condition: str,         # clear / cloudy / fog / rain / snow / storm
    source: str,            # "open-meteo" or "synthetic"
  }
"""
import sys
import os
import random
import argparse
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv
import psycopg
import math
from pymongo import MongoClient

# ── Env / config ─────────────────────────────────────────────────────────────
load_dotenv(Path(__file__).parent.parent / "backend" / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "port_logistics_live")

sys.path.insert(0, str(Path(__file__).parent))
from port_config import PORT_LAT, PORT_LON, ZONE

SEED = 42
BATCH_SIZE = 2000

# ── WMO weather code → condition ─────────────────────────────────────────────
def _wmo_to_condition(code: int) -> str:
    if code in (0, 1):
        return "clear"
    if code in (2, 3):
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if code in range(51, 68) or code in (80, 81, 82):
        return "rain"
    if code in range(71, 78) or code in (85, 86):
        return "cloudy"
    if code in (95, 96, 99):
        return "storm"
    return "cloudy"


# ── Fetch helpers ─────────────────────────────────────────────────────────────

def _fetch_archive(start_date: str, end_date: str) -> dict:
    """Fetch wind + weather code from ERA5 archive."""
    r = requests.get(
        "https://archive-api.open-meteo.com/v1/archive",
        params={
            "latitude": PORT_LAT,
            "longitude": PORT_LON,
            "hourly": "wind_speed_10m,weather_code,visibility",
            "start_date": start_date,
            "end_date": end_date,
            "timezone": "UTC",
            "wind_speed_unit": "ms",
        },
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _fetch_marine(start_date: str, end_date: str) -> dict:
    """Fetch wave height from marine API."""
    r = requests.get(
        "https://marine-api.open-meteo.com/v1/marine",
        params={
            "latitude": PORT_LAT,
            "longitude": PORT_LON,
            "hourly": "wave_height",
            "start_date": start_date,
            "end_date": end_date,
            "timezone": "UTC",
        },
        timeout=30,
    )
    r.raise_for_status()
    return r.json()


def _chunk_months(start: datetime, end: datetime):
    """Yield (start_str, end_str) pairs in monthly chunks."""
    cur = start
    while cur <= end:
        # End of this chunk = last day of cur's month
        if cur.month == 12:
            next_month = cur.replace(year=cur.year + 1, month=1, day=1)
        else:
            next_month = cur.replace(month=cur.month + 1, day=1)
        chunk_end = min(next_month - timedelta(days=1), end)
        yield cur.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")
        cur = next_month


def fetch_real_data(start_date: datetime, end_date: datetime) -> list:
    """Return list of hourly weather dicts from Open-Meteo."""
    docs = []
    for s, e in _chunk_months(start_date, end_date):
        print(f"  Fetching archive {s} → {e} …")
        try:
            arch = _fetch_archive(s, e)
            mar = _fetch_marine(s, e)
        except requests.HTTPError as exc:
            print(f"  HTTP error for {s}→{e}: {exc}; skipping chunk")
            continue
        time.sleep(0.3)  # polite rate limit

        times = arch["hourly"]["time"]
        wind_speed_list = arch["hourly"].get("wind_speed_10m", [None] * len(times))
        weather_code_list = arch["hourly"].get("weather_code", [None] * len(times))
        visibility_list = arch["hourly"].get("visibility", [None] * len(times))

        # Marine times may differ in length; build lookup dict
        marine_times = mar["hourly"]["time"]
        wave_lookup = dict(zip(marine_times, mar["hourly"].get("wave_height", [])))

        for i, t in enumerate(times):
            ts = datetime.strptime(t, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
            wc = weather_code_list[i]
            condition = _wmo_to_condition(int(wc)) if wc is not None else "cloudy"
            docs.append({
                "zone": ZONE,
                "ts": ts,
                "wind_speed": float(wind_speed_list[i]) if wind_speed_list[i] is not None else 0.0,
                "wave_height": float(wave_lookup.get(t, 0.5) or 0.5),
                "visibility": float(visibility_list[i]) if visibility_list[i] is not None else None,
                "condition": condition,
                "source": "open-meteo",
            })
    return docs


def generate_synthetic_data(start_date: datetime, end_date: datetime) -> list:
    """Generate seeded synthetic hourly weather data."""
    rng = random.Random(SEED)
    docs = []
    cur = start_date.replace(minute=0, second=0, microsecond=0)
    conditions = ["clear", "cloudy", "cloudy", "rain", "fog", "storm", "clear", "clear"]

    while cur <= end_date:
        hour = cur.hour
        # Diurnal variation
        wind_base = 5.0 + 3.0 * abs(math.sin(math.pi * hour / 12))
        wind_noise = rng.gauss(0, 1.0)
        condition = rng.choice(conditions)
        docs.append({
            "zone": ZONE,
            "ts": cur.replace(tzinfo=timezone.utc),
            "wind_speed": round(max(0.0, wind_base + wind_noise), 2),
            "wave_height": round(rng.uniform(0.3, 3.5), 2),
            "visibility": round(rng.uniform(5000, 20000), 0) if condition != "fog" else round(rng.uniform(200, 1000), 0),
            "condition": condition,
            "source": "synthetic",
        })
        cur += timedelta(hours=1)
    return docs


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--synthetic", action="store_true",
                        help="Generate synthetic data instead of fetching from API")
    args = parser.parse_args()

    # ── Get date range from PostgreSQL ────────────────────────────────────────
    print("Connecting to PostgreSQL …")
    with psycopg.connect(DATABASE_URL) as conn:
        row = conn.execute(
            """
            SELECT
                (min(eta)::date - interval '1 day')::date,
                (max(eta)::date + interval '30 days')::date
            FROM port_call
            """
        ).fetchone()
    start_date = datetime(row[0].year, row[0].month, row[0].day)
    end_date = datetime(row[1].year, row[1].month, row[1].day)
    print(f"  Date range: {start_date.date()} → {end_date.date()}")

    # ── Connect to MongoDB ────────────────────────────────────────────────────
    client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
    db = client[MONGO_DB]
    col = db["weather_log"]

    # Idempotent: delete zone docs in this date range
    del_result = col.delete_many({
        "zone": ZONE,
        "ts": {
            "$gte": start_date.replace(tzinfo=timezone.utc),
            "$lte": (end_date + timedelta(days=1)).replace(tzinfo=timezone.utc),
        }
    })
    print(f"  Deleted {del_result.deleted_count} existing {ZONE} docs")

    # ── Fetch or generate ─────────────────────────────────────────────────────
    if args.synthetic:
        print("  Generating synthetic data …")
        docs = generate_synthetic_data(start_date, end_date)
    else:
        print("  Fetching from Open-Meteo …")
        docs = fetch_real_data(start_date, end_date)

        # If archive didn't cover the full range, supplement with synthetic
        if docs:
            last_real_ts = max(d["ts"] for d in docs)
            last_real_dt = last_real_ts.replace(tzinfo=None)
            gap_start = last_real_dt + timedelta(hours=1)
            if gap_start.date() < end_date.date():
                print(f"  Archive ends at {last_real_dt.date()}, supplementing {gap_start.date()} → {end_date.date()} with synthetic …")
                synth = generate_synthetic_data(gap_start, end_date)
                docs.extend(synth)
                print(f"  Added {len(synth)} synthetic docs")

    if not docs:
        print("ERROR: No weather docs generated/fetched. Try --synthetic.")
        sys.exit(1)

    # ── Insert in batches ─────────────────────────────────────────────────────
    total_inserted = 0
    for i in range(0, len(docs), BATCH_SIZE):
        batch = docs[i: i + BATCH_SIZE]
        if batch:
            col.insert_many(batch, ordered=False)
            total_inserted += len(batch)

    print(f"  Total docs inserted: {total_inserted}")
    print(f"  weather_log count: {col.count_documents({})}")


if __name__ == "__main__":
    main()

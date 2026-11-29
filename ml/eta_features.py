"""Feature engineering for the ETA model, shared by the notebook and predict_eta.py.

One sample = one AIS report of a ship that has not yet reached the anchorage:
    "from this position, speed and situation, how many hours until arrival?"

Sources (the SQL-NoSQL integration):
    PostgreSQL  port_call ⋈ vessel   ship size/type, agent ETA, actual arrival (ata),
                                     port congestion (who was waiting / berthed when)
    MongoDB     ship_location        AIS track (position, speed, course)
                weather_log          hourly wind and wave height at the port
"""
import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import psycopg
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "data"))
from port_config import ANCHORAGE_RADIUS_KM, PORT_LAT, PORT_LON  # noqa: E402

load_dotenv(ROOT / "backend" / ".env")
MONGO_URL = os.environ.get("MONGO_URL", "mongodb://localhost:27017")
MONGO_DB = os.environ.get("MONGO_DB", "port_logistics_live")

VESSEL_TYPES = ["Container", "Bulk", "Tanker", "General Cargo", "RoRo"]   # cargo_category domain
NUMERIC = ["dist_edge_km", "speed_kn", "speed_avg_1h", "speed_change_1h", "heading_off_deg",
           "loa", "draft", "wind_speed", "wave_height", "ships_waiting", "ships_berthed",
           "hour_sin", "hour_cos"]
FEATURES = NUMERIC + [f"type_{t}" for t in VESSEL_TYPES]


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"]), MongoClient(MONGO_URL)[MONGO_DB]


# ---------------------------------------------------------------- geometry
def _haversine(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * np.arcsin(np.sqrt(a))


def _bearing_to_port(lat, lon):
    """Initial bearing (degrees) from the ship to the port centre."""
    p1, p2 = np.radians(lat), math.radians(PORT_LAT)
    dl = math.radians(PORT_LON) - np.radians(lon)
    x = np.sin(dl) * math.cos(p2)
    y = np.cos(p1) * math.sin(p2) - np.sin(p1) * math.cos(p2) * np.cos(dl)
    return (np.degrees(np.arctan2(x, y)) + 360) % 360


# ---------------------------------------------------------------- loaders
def load_calls(conn) -> pd.DataFrame:
    cur = conn.execute("""
        SELECT p.call_id, v.mmsi, v.vessel_type, v.loa::float AS loa, v.draft::float AS draft,
               p.eta, p.predicted_eta, p.ata, p.atb, p.atd, p.call_status
        FROM port_call p JOIN vessel v USING (imo_number)""")
    df = pd.DataFrame(cur.fetchall(), columns=[d.name for d in cur.description])
    for c in ("eta", "predicted_eta", "ata", "atb", "atd"):
        df[c] = pd.to_datetime(df[c], utc=True)
    return df


def load_track(db, mmsi: str, start=None, end=None) -> pd.DataFrame:
    q = {"mmsi": mmsi, "demo": {"$ne": True}}          # ignore demo pings (data/demo_arrival.py)
    if start is not None or end is not None:
        q["ts"] = {}
        if start is not None:
            q["ts"]["$gte"] = start.tz_convert("UTC").tz_localize(None)
        if end is not None:
            q["ts"]["$lte"] = end.tz_convert("UTC").tz_localize(None)
    docs = list(db.ship_location.find(q, {"_id": 0, "ts": 1, "loc": 1, "speed": 1, "course": 1}).sort("ts", 1))
    if not docs:
        return pd.DataFrame(columns=["ts", "lat", "lon", "speed", "course"])
    t = pd.DataFrame({"ts": pd.to_datetime([d["ts"] for d in docs], utc=True),
                      "lon": [d["loc"]["coordinates"][0] for d in docs],
                      "lat": [d["loc"]["coordinates"][1] for d in docs],
                      "speed": [float(d["speed"]) for d in docs],
                      "course": [float(d["course"]) for d in docs]})
    return t


def load_weather(db) -> pd.DataFrame:
    w = pd.DataFrame(list(db.weather_log.find({}, {"_id": 0, "ts": 1, "wind_speed": 1, "wave_height": 1})))
    w["ts"] = pd.to_datetime(w["ts"], utc=True)
    return w.sort_values("ts")[["ts", "wind_speed", "wave_height"]]


# ---------------------------------------------------------------- features
def track_features(track: pd.DataFrame) -> pd.DataFrame:
    """Per-ping kinematic features (track must be one ship, sorted by time)."""
    t = track.copy()
    dist = _haversine(t["lat"].values, t["lon"].values, PORT_LAT, PORT_LON)
    t["dist_edge_km"] = np.maximum(dist - ANCHORAGE_RADIUS_KM, 0)
    t["speed_kn"] = t["speed"]
    t["speed_avg_1h"] = t["speed"].rolling(6, min_periods=1).mean()          # pings are 10 min apart
    t["speed_change_1h"] = t["speed"] - t["speed"].shift(6).fillna(t["speed"].iloc[0])
    off = np.abs(t["course"].values - _bearing_to_port(t["lat"].values, t["lon"].values)) % 360
    t["heading_off_deg"] = np.minimum(off, 360 - off)                      # 0 = heading straight in
    hours = t["ts"].dt.hour + t["ts"].dt.minute / 60
    t["hour_sin"], t["hour_cos"] = np.sin(2 * np.pi * hours / 24), np.cos(2 * np.pi * hours / 24)
    return t


def add_context(samples: pd.DataFrame, calls: pd.DataFrame, weather: pd.DataFrame) -> pd.DataFrame:
    """Weather at the time of each sample, and how congested the port was."""
    s = samples.sort_values("ts")
    s = pd.merge_asof(s, weather, on="ts", direction="backward")             # latest reading at or before ts
    s[["wind_speed", "wave_height"]] = s[["wind_speed", "wave_height"]].fillna(weather[["wind_speed", "wave_height"]].median())
    ata = calls["ata"].values.astype("datetime64[ns]")
    atb = calls["atb"].values.astype("datetime64[ns]")
    atd = calls["atd"].values.astype("datetime64[ns]")
    ts = s["ts"].values.astype("datetime64[ns]")[:, None]
    with np.errstate(invalid="ignore"):
        waiting = (ata <= ts) & ((atb > ts) | np.isnat(atb))
        berthed = (atb <= ts) & ((atd > ts) | np.isnat(atd))
    s["ships_waiting"] = (waiting & ~np.isnat(ata)).sum(axis=1)
    s["ships_berthed"] = (berthed & ~np.isnat(atb)).sum(axis=1)
    for vt in VESSEL_TYPES:
        s[f"type_{vt}"] = (s["vessel_type"] == vt).astype(int)
    return s


def training_samples(conn, db) -> pd.DataFrame:
    """Every AIS report before arrival, for every generated call that has arrived.
    Target: hours from the report to the actual arrival (ata)."""
    calls = load_calls(conn)
    weather = load_weather(db)
    arrived = calls[(calls["ata"].notna()) & (calls["call_id"] >= 1000)]    # generated calls (not the hand-made samples)
    parts = []
    for c in arrived.itertuples():
        tr = load_track(db, c.mmsi, start=c.ata - pd.Timedelta(hours=24), end=c.ata)
        tr = tr[tr["ts"] < c.ata]
        if len(tr) < 3:
            continue
        f = track_features(tr)
        f = f[f["dist_edge_km"] > 0]                                       # still outside the geofence
        f = f.assign(call_id=c.call_id, vessel_type=c.vessel_type, loa=c.loa, draft=c.draft,
                     ata=c.ata, eta=c.eta,
                     hours_to_arrival=(c.ata - f["ts"]).dt.total_seconds() / 3600)
        parts.append(f)
    s = pd.concat(parts, ignore_index=True)
    s = add_context(s, calls, weather)
    # baselines, for comparison only (never used as features)
    s["agent_hours"] = (s["eta"] - s["ts"]).dt.total_seconds() / 3600        # what the agent's ETA implies
    s["physics_hours"] = s["dist_edge_km"] / np.maximum(s["speed_kn"] * 1.852, 0.5)   # distance / current speed
    return s.sort_values(["call_id", "ts"]).reset_index(drop=True)


def latest_samples(conn, db, call_status=("Expected",)) -> pd.DataFrame:
    """Features at the latest AIS report of every open call (for prediction)."""
    calls = load_calls(conn)
    weather = load_weather(db)
    open_calls = calls[calls["call_status"].isin(call_status)]
    rows = []
    for c in open_calls.itertuples():
        tr = load_track(db, c.mmsi)
        if len(tr) == 0:
            continue
        f = track_features(tr.tail(12)).tail(1)
        rows.append(f.assign(call_id=c.call_id, vessel_type=c.vessel_type, loa=c.loa, draft=c.draft, eta=c.eta))
    if not rows:
        return pd.DataFrame()
    return add_context(pd.concat(rows, ignore_index=True), calls, weather)

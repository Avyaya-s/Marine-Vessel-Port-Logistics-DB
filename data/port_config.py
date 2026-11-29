"""
data/port_config.py – Shared geographic constants for Chennai port.
Imported by ais_replay.py, weather_fetch.py, and the geofence service.
"""
import math

# ── Port centre (Chennai / Ennore outer anchorage area) ──────────────────────
PORT_LON = 80.2985
PORT_LAT = 13.0836
ZONE = "chennai"
ANCHORAGE_RADIUS_KM = 5.0

# Chennai faces east onto the Bay of Bengal: only bearings in this range, measured
# FROM the port, point out to sea.  Ships must approach from, and anchor on, this
# side, otherwise simulated positions end up inland.
SEA_SECTOR = (30.0, 150.0)


def sea_bearing(rng) -> float:
    """Random bearing from the port that points out to sea."""
    return rng.uniform(*SEA_SECTOR)


def course_from_sea(rng) -> float:
    """Random course of a ship sailing in from the sea towards the port."""
    return (sea_bearing(rng) + 180.0) % 360


# ── Geodetic helpers ─────────────────────────────────────────────────────────

def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km between two (lat, lon) points."""
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def destination_point(lat: float, lon: float, bearing_deg: float, dist_km: float):
    """
    Return (lat2, lon2) reached by travelling dist_km km from (lat, lon)
    on a constant bearing (degrees clockwise from north).
    """
    R = 6371.0
    d = dist_km / R
    bearing = math.radians(bearing_deg)
    phi1 = math.radians(lat)
    lam1 = math.radians(lon)
    phi2 = math.asin(
        math.sin(phi1) * math.cos(d)
        + math.cos(phi1) * math.sin(d) * math.cos(bearing)
    )
    lam2 = lam1 + math.atan2(
        math.sin(bearing) * math.sin(d) * math.cos(phi1),
        math.cos(d) - math.sin(phi1) * math.sin(phi2),
    )
    return math.degrees(phi2), math.degrees(lam2)


def point_in_anchorage(lon: float, lat: float, tol_km: float = 0.01) -> bool:
    """True if the point (lon, lat) is within ANCHORAGE_RADIUS_KM (+tol) of the port centre."""
    return haversine_km(PORT_LAT, PORT_LON, lat, lon) <= ANCHORAGE_RADIUS_KM + tol_km


# ── Anchorage polygon (32-point GeoJSON approximation of the 5 km circle) ───
# Counter-clockwise, [lon, lat], closed ring (first == last).
def _build_anchorage_polygon() -> dict:
    n = 32
    ring = []
    # Counter-clockwise: bearing increases from 0° → 360° maps to E→N→W→S→E
    # In standard math CCW is anti-clockwise, so we go bearing 0→360 step 360/32
    # but in GeoJSON CCW = right-hand rule for exterior ring.
    # Bearing 0=N, 90=E, 180=S, 270=W  → going 0,11.25,22.5... is CW.
    # For CCW in geographic coords (right-hand rule), go in decreasing bearing order.
    for i in range(n):
        bearing = 360.0 - (360.0 / n) * i   # decreasing = CCW
        lat2, lon2 = destination_point(PORT_LAT, PORT_LON, bearing % 360, ANCHORAGE_RADIUS_KM)
        ring.append([round(lon2, 6), round(lat2, 6)])
    ring.append(ring[0])  # close the ring
    return {"type": "Polygon", "coordinates": [ring]}


ANCHORAGE_POLYGON = _build_anchorage_polygon()


if __name__ == "__main__":
    print(f"Port centre : ({PORT_LAT}, {PORT_LON})")
    print(f"Radius      : {ANCHORAGE_RADIUS_KM} km")
    print(f"Polygon pts : {len(ANCHORAGE_POLYGON['coordinates'][0])} (including closing)")
    # Self-check: all 32 non-closing points must be inside the anchorage
    ring = ANCHORAGE_POLYGON["coordinates"][0][:-1]
    fails = [p for p in ring if not point_in_anchorage(p[0], p[1])]
    assert not fails, f"Polygon point(s) outside anchorage: {fails}"
    print("Self-check  : all 32 polygon vertices inside anchorage ✓")
    # Check port centre
    assert point_in_anchorage(PORT_LON, PORT_LAT), "Port centre should be inside anchorage"
    print("Self-check  : port centre inside anchorage ✓")

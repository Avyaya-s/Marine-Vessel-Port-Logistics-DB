"""
data/generate_data.py
=====================
Synthetic data generator for the Marine Port Logistics project.
Writes data/generate_data.sql, then optionally loads it into PostgreSQL.

Usage:
    python data/generate_data.py              # write SQL only
    python data/generate_data.py --load       # write SQL + load into DB

Requirements: faker, psycopg (already in backend requirements)
    pip install faker psycopg[binary]

The script reads the DB password from backend/.env (DATABASE_URL) or the
PGPASSWORD environment variable.  No secrets are hard-coded.

Re-running is safe: generate_data.sql deletes only the rows it inserted
(by prefix matching on PK values) before re-inserting.  Run rebuild.sql
first if you want a fully clean database.
"""

import argparse
import csv
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# 0. Seed – same seed = same output every time
# ---------------------------------------------------------------------------
SEED = 42
random.seed(SEED)
try:
    from faker import Faker
    fake = Faker("en_IN")
    fake.seed_instance(SEED)
    Faker.seed(SEED)
except ImportError:
    sys.exit("Install faker:  pip install faker")

# ---------------------------------------------------------------------------
# 1. Configuration
# ---------------------------------------------------------------------------
# "Now" is fixed so the output is reproducible regardless of when it runs.
NOW = datetime(2026, 11, 28, 12, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))

SCRIPT_DIR = Path(__file__).parent
PROJECT_ROOT = SCRIPT_DIR.parent
OUT_SQL = SCRIPT_DIR / "generate_data.sql"
HS_CSV = SCRIPT_DIR / "hs_codes.csv"

# Berths from sample_data.sql (already loaded by rebuild.sql)
BERTHS = [
    {"berth_number": "B01", "max_loa": 350.00, "max_draft": 15.00, "cargo_type": "Container"},
    {"berth_number": "B02", "max_loa": 300.00, "max_draft": 13.50, "cargo_type": "Container"},
    {"berth_number": "B03", "max_loa": 260.00, "max_draft": 13.00, "cargo_type": "Bulk"},
    {"berth_number": "B04", "max_loa": 280.00, "max_draft": 15.50, "cargo_type": "Tanker"},
    {"berth_number": "B05", "max_loa": 200.00, "max_draft": 10.00, "cargo_type": "General Cargo"},
]

# cargo_category domain values
CARGO_TYPES = ["Container", "Bulk", "Tanker", "General Cargo"]  # skip RoRo (no berth for it)

# Vessel specs per type: (loa_min, loa_max, draft_min, draft_max)
VESSEL_SPECS = {
    "Container":    (200.0, 340.0,  9.5, 14.5),
    "Bulk":         (150.0, 255.0,  9.0, 12.5),
    "Tanker":       (160.0, 270.0, 10.0, 15.0),
    "General Cargo":(120.0, 195.0,  6.0,  9.8),
}

# Origin ports (UN/LOCODE format: 2-letter country + 3 alphanumeric, uppercase)
CLEAN_ORIGINS = [
    "CNSHA", "CNSZX", "CNNGB", "CNQIN", "CNTSN",   # China
    "SGSIN", "MYPKG", "THBKK", "VNHPH", "IDJKT",   # SE Asia
    "NLRTM", "DEHAM", "GBFXT", "BEANR", "FRMRS",   # Europe
    "USLAX", "USNYC", "AUNTL", "JPYOK", "KRPUS",   # Rest of world
]
RISKY_ORIGINS = ["IRNOW", "KPNAM", "IQBSR", "SYLTK"]   # planted risk patterns; valid LOCODE format

# HS chapters that bump risk
RISKY_CHAPTERS = {"87", "93", "29"}

# Typical declared value per kg (INR) for each HS chapter prefix
# Used to compute declared_value and to detect undervaluation
HS_TYPICAL_VALUE_PER_KG = {
    "03": 400,   "04": 120,   "07": 60,    "08": 80,    "09": 300,
    "10": 25,    "12": 50,    "15": 90,    "16": 350,   "17": 40,
    "22": 200,   "25": 15,    "26": 20,    "27": 30,    "30": 800,
    "31": 45,    "33": 1200,  "34": 150,   "39": 180,   "40": 250,
    "44": 60,    "48": 70,    "52": 120,   "61": 400,   "62": 500,
    "63": 180,   "64": 600,   "69": 80,    "72": 60,    "73": 120,
    "74": 500,   "76": 350,   "82": 400,   "84": 1000,  "85": 1500,
    "87": 2000,  "93": 3000,  "94": 600,   "95": 400,
}

# ---------------------------------------------------------------------------
# 2. IMO check-digit algorithm (mirrors is_valid_imo() in schema.sql)
# ---------------------------------------------------------------------------
def compute_imo(digits6: str) -> str:
    """Given 6-digit string, compute the 7th check digit and return 7-digit IMO."""
    total = sum(int(digits6[i]) * (7 - i) for i in range(6))
    check = total % 10
    return digits6 + str(check)


def valid_imo(imo: str) -> bool:
    if len(imo) != 7 or not imo.isdigit():
        return False
    total = sum(int(imo[i]) * (7 - i) for i in range(6))
    return total % 10 == int(imo[6])


def gen_imo(used: set) -> str:
    while True:
        d = f"{random.randint(100000, 999999)}"
        imo = compute_imo(d)
        if imo not in used:
            used.add(imo)
            return imo


def gen_mmsi(used: set) -> str:
    while True:
        m = f"{random.randint(100000000, 999999999)}"
        if m not in used:
            used.add(m)
            return m

# ---------------------------------------------------------------------------
# 3. Container number (ISO 6346): 4 uppercase letters + 7 digits
# ---------------------------------------------------------------------------
CONTAINER_LETTERS = "ABCDEFGHJKLMNPRSTUVWXYZ"  # realistic prefix letters
CONTAINER_PREFIXES = [
    "MSCU", "TGHU", "CMAU", "OOLU", "HLXU", "TCLU", "MAEU", "YMLU",
    "GESU", "ECMU", "TRHU", "FCIU", "CSNU", "SEGU", "APHU", "CAIU",
    "PCIU", "BMOU", "BSIU", "COSU", "INKU", "TEXU", "ZIMU", "GCXU",
]

ISO_TYPES = [
    "22G1", "42G1", "45G1",   # general purpose
    "22R1", "42R1", "45R1",   # reefer
    "22P1", "42P1",            # flat rack
    "L5G1", "L0G1",            # 45-ft
    "2200", "4200",            # general open-top
]

def gen_container(used: set) -> str:
    while True:
        prefix = random.choice(CONTAINER_PREFIXES)
        num = f"{random.randint(1000000, 9999999)}"
        cn = prefix + num
        assert len(cn) == 11 and cn[:4].isalpha() and cn[4:].isdigit()
        if cn not in used:
            used.add(cn)
            return cn

# ---------------------------------------------------------------------------
# 4. Load HS codes
# ---------------------------------------------------------------------------
def load_hs_codes():
    rows = []
    with open(HS_CSV, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({"hs_code": r["hs_code"], "description": r["description"]})
    return rows

# ---------------------------------------------------------------------------
# 5. SQL helpers
# ---------------------------------------------------------------------------
def q(val):
    """Quote a string value for SQL, escaping single quotes."""
    if val is None:
        return "NULL"
    return "'" + str(val).replace("'", "''") + "'"

def qts(dt):
    """Format a datetime with timezone for SQL."""
    if dt is None:
        return "NULL"
    return "'" + dt.strftime("%Y-%m-%d %H:%M:%S%z") + "'"

def qdate(dt):
    if dt is None:
        return "NULL"
    return "'" + dt.strftime("%Y-%m-%d") + "'"

def qnum(val):
    if val is None:
        return "NULL"
    return str(val)

# ---------------------------------------------------------------------------
# 6. Read DB password from backend/.env
# ---------------------------------------------------------------------------
def get_db_dsn():
    env_file = PROJECT_ROOT / "backend" / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("DATABASE_URL="):
                return line[len("DATABASE_URL="):]
    pgpass = os.environ.get("PGPASSWORD", "")
    if pgpass:
        return f"postgresql://postgres:{pgpass}@localhost:5432/port_logistics"
    sys.exit(
        "Cannot find DATABASE_URL in backend/.env and PGPASSWORD is not set.\n"
        "Set PGPASSWORD or fill in backend/.env."
    )

# ---------------------------------------------------------------------------
# 7. Main generation
# ---------------------------------------------------------------------------
def generate():
    rng = random.Random(SEED)
    hs_codes = load_hs_codes()

    # --- Companies with pre-assigned IDs (identity columns; we use OVERRIDING SYSTEM VALUE)
    # Sample_data already has companies 1-10. We start at 101 to avoid collisions.
    CO_START = 101
    agents, shippers, consignees = [], [], []
    co_id = CO_START

    NUM_AGENTS = 7
    NUM_SHIPPERS = 14
    NUM_CONSIGNEES = 14

    # Designate 3 repeat-offender shippers and 3 repeat-offender consignees (planted risk)
    risky_shipper_indices = {0, 3, 7}      # 0-based within the shipper list
    risky_consignee_indices = {1, 5, 11}   # 0-based within the consignee list

    agent_names = [
        "Pacific Rim Shipping Agency", "IndOcean Maritime Services",
        "Peninsular Port Agents", "Eastern Trade Logistics",
        "Trident Shipping Agents", "Gulf of Bengal Agencies",
        "Coastal Express Agents",
    ]
    for i, name in enumerate(agent_names):
        agents.append({"company_id": co_id, "company_name": name,
                        "iec_code": None, "company_type": "agent"})
        co_id += 1

    for i in range(NUM_SHIPPERS):
        is_risky = i in risky_shipper_indices
        name = fake.company() + (" Corp" if rng.random() < 0.5 else " Ltd")
        iec = None if rng.random() < 0.4 else (
            "".join(rng.choices("ABCDEFGHJKLMNPRSTUVWXYZ0123456789", k=10))
        )
        shippers.append({
            "company_id": co_id, "company_name": name,
            "iec_code": iec, "company_type": "shipper",
            "is_risky": is_risky,
        })
        co_id += 1

    for i in range(NUM_CONSIGNEES):
        is_risky = i in risky_consignee_indices
        name = fake.company() + (" Imports" if rng.random() < 0.5 else " Pvt Ltd")
        iec = "".join(rng.choices("ABCDEFGHJKLMNPRSTUVWXYZ0123456789", k=10))
        consignees.append({
            "company_id": co_id, "company_name": name,
            "iec_code": iec, "company_type": "consignee",
            "is_risky": is_risky,
        })
        co_id += 1

    all_companies = agents + shippers + consignees

    # --- Vessels
    used_imos, used_mmsis = set(), set()
    # Reserve sample_data IMOs
    for imo in ["9321483", "9412347", "9527817", "9633070", "9705122", "9876543"]:
        used_imos.add(imo)
    vessels = []
    vessel_names_pool = [
        "MV Krishnaraj", "MV Cauvery Star", "MV Bay Queen", "MV Deccan Pioneer",
        "MV Golden Horizon", "MV Sahyadri Express", "MV Malabar Princess",
        "MV Coromandel Spirit", "MV Konkan Trader", "MV Andaman Chief",
        "MV Lakshadweep Glory", "MV Palk Strait", "MV Godavari Wind",
        "MV Narmada Voyager", "MV Tapti Carrier", "MV Mahanadi Pride",
        "MV Brahmaputra Star", "MV Sutlej Runner", "MV Jhelum Pearl",
        "MV Chenab Star", "MV Ravi Fortune", "MV Beas Mariner",
        "MV Hooghly Trader", "MV Sundarbans Spirit", "MV Chilika Dancer",
        "MV Pulicat Pearl", "MV Vembanad Breeze", "MV Kollam Express",
        "MV Kochi Trader", "MV Mangalore Star", "MV Karwar Bay",
        "MV Paradip Pride", "MV Haldia Runner", "MV Dhamra Wind",
        "MV Mundra Chief", "MV Kandla Spirit", "MV Pipavav Mariner",
        "MV Hazira Voyager", "MV Dahanu Pearl", "MV Jawaharlal Nehru",
        "MV Sardar Patel", "MV Dr Ambedkar", "MV Netaji Subhas",
        "MV Bhagat Singh", "MV Rani Laxmibai",
    ]
    rng.shuffle(vessel_names_pool)

    FLAGS = ["India", "Singapore", "Panama", "Liberia", "Marshall Islands",
             "Malta", "Bahamas", "Cyprus", "Greece", "Norway"]

    for i in range(45):
        vtype = rng.choice(CARGO_TYPES)
        lo, lh, do_, dh = VESSEL_SPECS[vtype]
        loa = round(rng.uniform(lo, lh), 2)
        draft = round(rng.uniform(do_, dh), 2)
        # Clamp so vessel can fit at least one berth
        for b in BERTHS:
            if b["cargo_type"] == vtype:
                loa = min(loa, b["max_loa"])
                draft = min(draft, b["max_draft"])
                break
        vessels.append({
            "imo_number": gen_imo(used_imos),
            "mmsi": gen_mmsi(used_mmsis),
            "vessel_name": vessel_names_pool[i],
            "flag": rng.choice(FLAGS),
            "vessel_type": vtype,
            "loa": loa,
            "draft": draft,
        })

    # --- Port calls
    # We build calls per vessel, staggered over 6 months
    # NOW minus 6 months = start window
    WINDOW_START = NOW - timedelta(days=180)

    # Status distribution targets
    # ~6 Expected (no ATA), ~4 Waiting (ATA only), ~4 Berthed (ATA+ATB), rest Departed
    # We assign status intent per call; for Departed calls allocate_berth will be called
    STATUS_WEIGHTS = ["Departed"] * 226 + ["Berthed"] * 4 + ["Waiting"] * 4 + ["Expected"] * 6
    rng.shuffle(STATUS_WEIGHTS)
    status_iter = iter(STATUS_WEIGHTS)

    calls = []
    call_id = 1001   # start above sample_data (sample has 1-6, we use 1001+)

    # Track per-vessel cursor to avoid overlapping calls for same vessel
    vessel_cursor = {}   # imo -> next available start time

    for vessel in vessels:
        n_calls = rng.randint(4, 6)
        t = WINDOW_START + timedelta(days=rng.randint(0, 10))
        for _ in range(n_calls):
            status_intent = next(status_iter, "Departed")
            agent = rng.choice(agents)

            # ETA: some time after the vessel cursor
            eta_offset = rng.randint(1, 20)   # days between calls
            if vessel["imo_number"] in vessel_cursor:
                t = vessel_cursor[vessel["imo_number"]] + timedelta(days=eta_offset)
            eta = t

            # Actual times
            if status_intent == "Expected":
                ata = atb = atd = None
                atd_end = eta + timedelta(days=rng.randint(2, 5))  # estimated end for cursor
            elif status_intent == "Waiting":
                ata = eta + timedelta(hours=rng.uniform(-3, 6))
                atb = atd = None
                atd_end = ata + timedelta(hours=rng.randint(24, 72))
            elif status_intent == "Berthed":
                ata = eta + timedelta(hours=rng.uniform(-3, 6))
                atb = ata + timedelta(hours=rng.uniform(2, 24))
                atd = None
                atd_end = atb + timedelta(hours=rng.randint(12, 72))
            else:  # Departed
                ata = eta + timedelta(hours=rng.uniform(-3, 6))
                atb = ata + timedelta(hours=rng.uniform(2, 24))
                atd = atb + timedelta(hours=rng.randint(12, 72))
                atd_end = atd + timedelta(hours=2)

            # Advance cursor
            vessel_cursor[vessel["imo_number"]] = atd_end

            # Filing date = eta date - 1 day
            filing_date = (eta - timedelta(days=1)).date()

            calls.append({
                "call_id": call_id,
                "imo_number": vessel["imo_number"],
                "agent_id": agent["company_id"],
                "eta": eta,
                "ata": ata,
                "atb": atb,
                "atd": atd,
                "status_intent": status_intent,
                "filing_date": filing_date,
            })
            call_id += 1
            t = atd_end

    # Trim to 240 calls
    if len(calls) > 240:
        calls = calls[:240]

    # --- Manifests
    manifests = []
    manifest_counter = {"IGM": 2000, "EGM": 2000}
    for call in calls:
        # Departed and Berthed calls get manifests; Waiting/Expected maybe
        if call["status_intent"] in ("Expected", "Waiting") and rng.random() < 0.4:
            continue
        types = ["IGM"]
        if rng.random() < 0.4:
            types.append("EGM")
        for mtype in types:
            manifest_counter[mtype] += 1
            mno = f"{mtype}-2026-{manifest_counter[mtype]:04d}"
            manifests.append({
                "manifest_no": mno,
                "call_id": call["call_id"],
                "manifest_type": mtype,
                "filing_date": call["filing_date"],
            })

    # Build call_id -> manifests map
    call_manifests = {}
    for m in manifests:
        call_manifests.setdefault(m["call_id"], []).append(m)

    # --- Shipments, containers, customs_filings, inspections
    shipments = []
    containers_list = []
    sc_links = []
    filings = []
    inspections = []

    used_containers = set()
    # Reserve sample_data containers
    for cn in ["MSCU1234565", "MSCU7654321", "TGHU3456789", "CMAU9988776",
               "OOLU5544332", "HLXU1122334", "TCLU6677889"]:
        used_containers.add(cn)

    ship_counter = 2000
    filing_counter = 2000
    insp_officers = ["A. Khan", "R. Menon", "S. Iyer", "P. Nair", "V. Kumar",
                     "M. Singh", "D. Sharma", "L. Pillai", "A. Reddy", "K. Patel"]

    # Risky vs clean shipper/consignee pools
    risky_shippers = [s for s in shippers if s.get("is_risky")]
    clean_shippers = [s for s in shippers if not s.get("is_risky")]
    risky_consignees = [c for c in consignees if c.get("is_risky")]
    clean_consignees = [c for c in consignees if not c.get("is_risky")]
    risky_shipper_ids = {s["company_id"] for s in risky_shippers}
    risky_consignee_ids = {c["company_id"] for c in risky_consignees}
    risky_hs = [h for h in hs_codes if h["hs_code"][:2] in RISKY_CHAPTERS]

    for manifest in manifests:
        mtype = manifest["manifest_type"]
        # 1-3 shipments per manifest
        n_ship = rng.randint(1, 3)
        for _ in range(n_ship):
            ship_counter += 1
            shipment_no = f"BL-SYN-{ship_counter}"

            # Target ~12% risky before noise -> ~10% after 10% label noise
            is_risky = rng.random() < 0.12

            if is_risky:
                shipper = rng.choice(risky_shippers) if rng.random() < 0.65 else rng.choice(shippers)
                consignee = rng.choice(risky_consignees) if rng.random() < 0.65 else rng.choice(consignees)
                hs = rng.choice(risky_hs) if (risky_hs and rng.random() < 0.35) else rng.choice(hs_codes)
                origin_port = rng.choice(RISKY_ORIGINS) if rng.random() < 0.65 else rng.choice(CLEAN_ORIGINS)
            else:
                shipper = rng.choice(clean_shippers) if rng.random() < 0.92 else rng.choice(risky_shippers)
                consignee = rng.choice(clean_consignees) if rng.random() < 0.92 else rng.choice(risky_consignees)
                hs = rng.choice(hs_codes)
                origin_port = rng.choice(CLEAN_ORIGINS) if rng.random() < 0.97 else rng.choice(RISKY_ORIGINS)

            hs_code = hs["hs_code"]
            description = hs["description"]
            chapter = hs_code[:2]

            is_risky_shipper = shipper["company_id"] in risky_shipper_ids
            is_risky_consignee = consignee["company_id"] in risky_consignee_ids
            is_risky_chapter = chapter in RISKY_CHAPTERS
            is_risky_origin = origin_port in RISKY_ORIGINS

            # Cargo quantity and weight
            cargo_quantity = rng.randint(10, 5000)
            typical_vpkg = HS_TYPICAL_VALUE_PER_KG.get(chapter, 200)
            gross_weight = round(rng.uniform(500, 80000), 2)

            # Declared value
            if is_risky:
                # Undervalue: 30-60% of typical
                declared_value = round(gross_weight * typical_vpkg * rng.uniform(0.30, 0.60), 2)
            else:
                # Normal: 85-120% of typical
                declared_value = round(gross_weight * typical_vpkg * rng.uniform(0.85, 1.20), 2)
            declared_value = max(declared_value, 1000.0)

            # Containers: bulk cargo (chapter 10, 12, 26, 27) may have no containers
            is_bulk_cargo = chapter in {"10", "12", "26", "27", "15"}
            n_containers = 0 if (is_bulk_cargo and rng.random() < 0.6) else rng.randint(2, 5)

            new_containers = []
            for _ in range(n_containers):
                cn = gen_container(used_containers)
                iso = rng.choice(ISO_TYPES)
                containers_list.append({"container_no": cn, "iso_type": iso})
                new_containers.append(cn)

            # container_status based on call status
            call = next((c for c in calls if c["call_id"] == manifest["call_id"]), None)
            if call and call["status_intent"] == "Departed":
                cstatus = "Discharged" if mtype == "IGM" else "Loaded"
            elif call and call["status_intent"] == "Berthed":
                cstatus = "Loaded"
            else:
                cstatus = "Loaded"

            for cn in new_containers:
                seal_no = "SL" + "".join(str(rng.randint(0, 9)) for _ in range(7))
                sc_links.append({
                    "shipment_no": shipment_no,
                    "container_no": cn,
                    "seal_no": seal_no,
                    "container_status": cstatus,
                })

            shipments.append({
                "shipment_no": shipment_no,
                "manifest_no": manifest["manifest_no"],
                "shipper_id": shipper["company_id"],
                "consignee_id": consignee["company_id"],
                "cargo_description": description,
                "origin_port": origin_port,
                "hs_code": hs_code,
                "cargo_quantity": cargo_quantity,
                "gross_weight": gross_weight,
                "is_risky": is_risky,
                "new_containers": new_containers,
                "manifest_type": mtype,
                "call_status": call["status_intent"] if call else "Departed",
            })

            # --- Customs filing
            filing_counter += 1
            filing_no = f"{'BE' if mtype == 'IGM' else 'SB'}-2026-{filing_counter:06d}"
            filing_type = "Bill of Entry" if mtype == "IGM" else "Shipping Bill"
            filing_date = manifest["filing_date"]

            # Compute risk score
            if is_risky:
                risk = 0.45
                if is_risky_shipper:
                    risk += rng.uniform(0.15, 0.25)
                if is_risky_consignee:
                    risk += rng.uniform(0.15, 0.25)
                if is_risky_chapter:
                    risk += rng.uniform(0.10, 0.20)
                if is_risky_origin:
                    risk += rng.uniform(0.15, 0.25)
                if declared_value < gross_weight * typical_vpkg * 0.65:
                    risk += rng.uniform(0.20, 0.30)
            else:
                risk = rng.uniform(0.05, 0.30)

            # Add noise: flip ~10% of risky to look clean, ~2% of clean to look risky
            noise = rng.random()
            if is_risky and noise < 0.10:
                risk = rng.uniform(0.05, 0.30)   # risky filing looks clean
                is_risky = False
            elif (not is_risky) and noise > 0.98:
                risk = rng.uniform(0.72, 0.90)   # clean filing looks risky

            risk = round(min(max(risk, 0.0), 1.0), 3)

            # Filing status and duty
            # Departed calls: mix of Cleared / Held / Under Review
            # Waiting/Berthed/Expected: Filed or Under Review
            call_st = call["status_intent"] if call else "Departed"
            if call_st == "Departed":
                if is_risky:
                    filing_status = "Held"
                    duty_amount = None
                elif rng.random() < 0.70:
                    filing_status = "Cleared"
                    duty = round(declared_value * rng.uniform(0.05, 0.20), 2)
                    duty_amount = duty
                else:
                    filing_status = "Under Review"
                    duty_amount = None
            elif call_st == "Berthed":
                filing_status = rng.choice(["Filed", "Under Review"])
                duty_amount = None
            else:
                filing_status = "Filed"
                duty_amount = None

            filings.append({
                "filing_no": filing_no,
                "shipment_no": shipment_no,
                "filing_type": filing_type,
                "filing_date": filing_date,
                "declared_value": declared_value,
                "duty_amount": duty_amount,
                "filing_status": filing_status,
                "risk_score": risk,
                "is_risky": is_risky,
                "new_containers": new_containers,
                "manifest_type": mtype,
            })

    # --- Inspections (direct inserts, not via procedure, to match the status we set)
    for filing in filings:
        status = filing["filing_status"]
        is_risky = filing["is_risky"]
        mtype = filing["manifest_type"]

        # Decide how many inspections (0-2)
        if status == "Filed":
            n_insp = 0
        elif status == "Under Review":
            n_insp = rng.randint(0, 1)
        elif status == "Held":
            n_insp = rng.randint(1, 2)
        elif status == "Cleared":
            n_insp = rng.randint(0, 1)
        else:
            n_insp = 0

        for insp_no in range(1, n_insp + 1):
            # Result must be consistent with final filing status
            if status == "Held":
                result = "Discrepancy" if insp_no == n_insp else rng.choice(["Pending", "Clear"])
            elif status == "Cleared":
                result = "Clear" if insp_no == n_insp else rng.choice(["Pending", "Clear"])
            else:  # Under Review
                result = rng.choice(["Pending", "Clear"])

            insp_date = filing["filing_date"] + timedelta(days=insp_no)
            officer = rng.choice(insp_officers)
            remarks = None
            if result == "Discrepancy":
                remarks = "Declared value significantly below market rate for this HS code."
            elif result == "Clear":
                remarks = "Contents match packing list and invoice."

            inspections.append({
                "filing_no": filing["filing_no"],
                "inspection_no": insp_no,
                "inspection_date": insp_date,
                "officer_name": officer,
                "result": result,
                "remarks": remarks,
            })

        # For cleared filings: containers need to be Discharged/Released for clear_customs to work
        # We already set cstatus above for the main shipment_container rows.
        # For cleared Bill of Entry: update container_status to 'Released' (simulate clear_customs)
        if status == "Cleared" and mtype == "IGM":
            for link in sc_links:
                if link["shipment_no"] == filing["shipment_no"]:
                    link["container_status"] = "Released"

    return {
        "companies": all_companies,
        "vessels": vessels,
        "calls": calls,
        "manifests": manifests,
        "shipments": shipments,
        "containers": containers_list,
        "sc_links": sc_links,
        "filings": filings,
        "inspections": inspections,
    }

# ---------------------------------------------------------------------------
# 8. Write SQL
# ---------------------------------------------------------------------------
def write_sql(data: dict, path: Path):
    lines = []

    def w(*args):
        lines.append(" ".join(str(a) for a in args))

    w("-- ================================================================")
    w("-- generate_data.sql  (auto-generated by data/generate_data.py)")
    w("-- DO NOT EDIT BY HAND.  Regenerate with: python data/generate_data.py")
    w("-- ================================================================")
    w()
    w("BEGIN;")
    w()
    w("-- ----------------------------------------------------------------")
    w("-- 0. Remove previously generated rows (safe to re-run)")
    w("--    Sample-data rows use company_id 1-10, call_id 1-6, etc.")
    w("--    Generated rows start at 101 / 1001 / 2000 etc.")
    w("-- ----------------------------------------------------------------")
    w("DELETE FROM inspection         WHERE filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%';")
    w("DELETE FROM customs_filing     WHERE filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%';")
    w("DELETE FROM shipment_container WHERE shipment_no LIKE 'BL-SYN-%';")
    w("DELETE FROM container          WHERE container_no NOT IN ('MSCU1234565','MSCU7654321','TGHU3456789','CMAU9988776','OOLU5544332','HLXU1122334','TCLU6677889');")
    w("DELETE FROM shipment           WHERE shipment_no LIKE 'BL-SYN-%';")
    w("DELETE FROM shipping_manifest  WHERE manifest_no LIKE 'IGM-2026-2%' OR manifest_no LIKE 'EGM-2026-2%';")
    w("DELETE FROM port_call          WHERE call_id >= 1001;")
    w("DELETE FROM company            WHERE company_id >= 101;")
    w("DELETE FROM vessel             WHERE imo_number NOT IN ('9321483','9412347','9527817','9633070','9705122','9876543');")
    w()

    # Companies
    w("-- ----------------------------------------------------------------")
    w("-- 1. Companies")
    w("-- ----------------------------------------------------------------")
    for c in data["companies"]:
        iec = q(c["iec_code"])
        w(f"INSERT INTO company (company_id, company_name, iec_code, company_type) "
          f"OVERRIDING SYSTEM VALUE VALUES "
          f"({c['company_id']}, {q(c['company_name'])}, {iec}, {q(c['company_type'])});")
    w()

    # Vessels
    w("-- ----------------------------------------------------------------")
    w("-- 2. Vessels")
    w("-- ----------------------------------------------------------------")
    for v in data["vessels"]:
        w(f"INSERT INTO vessel (imo_number, mmsi, vessel_name, flag, vessel_type, loa, draft) VALUES "
          f"({q(v['imo_number'])}, {q(v['mmsi'])}, {q(v['vessel_name'])}, "
          f"{q(v['flag'])}, {q(v['vessel_type'])}, {v['loa']}, {v['draft']});")
    w()

    # Port calls (no berth fields – allocate_berth sets them; insert eta/ata first so
    # chk_atb_needs_berth and allocate_berth's Departed check are satisfied)
    w("-- ----------------------------------------------------------------")
    w("-- 3. Port calls  (call_status derived by trigger from ata/atb/atd)")
    w("-- ----------------------------------------------------------------")
    for c in data["calls"]:
        w(f"INSERT INTO port_call (call_id, imo_number, agent_id, eta, ata) "
          f"OVERRIDING SYSTEM VALUE VALUES "
          f"({c['call_id']}, {q(c['imo_number'])}, {c['agent_id']}, "
          f"{qts(c['eta'])}, {qts(c['ata'])});")
    w()

    # allocate_berth calls – for Waiting/Berthed/Departed calls in chronological ata order
    w("-- ----------------------------------------------------------------")
    w("-- 4. Berth allocation via procedure (Waiting/Berthed/Departed)")
    w("-- ----------------------------------------------------------------")
    alloc_calls = [c for c in data["calls"] if c["status_intent"] in ("Waiting", "Berthed", "Departed")]
    alloc_calls.sort(key=lambda c: c["ata"] or datetime.max.replace(tzinfo=timezone.utc))
    for c in alloc_calls:
        cid = c["call_id"]
        if c["atd"] and c["atb"]:
            stay_h = max(12, int((c["atd"] - c["atb"]).total_seconds() / 3600))
        else:
            stay_h = 24
        w(f"DO $$ DECLARE v_b VARCHAR; v_s TIMESTAMPTZ; v_e TIMESTAMPTZ; BEGIN "
          f"CALL allocate_berth({cid}, INTERVAL '{stay_h} hours', v_b, v_s, v_e); "
          f"EXCEPTION WHEN OTHERS THEN "
          f"RAISE NOTICE 'allocate_berth failed for call {cid}: %', SQLERRM; "
          f"END $$;")
    w()

    w("-- ----------------------------------------------------------------")
    w("-- 4b. Record actual berthing/departure times (set_call_status updates status)")
    w("-- ----------------------------------------------------------------")
    for c in data["calls"]:
        if c["atb"] is not None or c["atd"] is not None:
            w(f"UPDATE port_call SET atb = {qts(c['atb'])}, atd = {qts(c['atd'])} "
              f"WHERE call_id = {c['call_id']} AND berth_number IS NOT NULL;")
    w()
    w("SELECT setval(pg_get_serial_sequence('company', 'company_id'), COALESCE(MAX(company_id), 1)) FROM company;")
    w("SELECT setval(pg_get_serial_sequence('port_call', 'call_id'), COALESCE(MAX(call_id), 1)) FROM port_call;")
    w()

    # Manifests
    w("-- ----------------------------------------------------------------")
    w("-- 5. Shipping manifests")
    w("-- ----------------------------------------------------------------")
    for m in data["manifests"]:
        w(f"INSERT INTO shipping_manifest (manifest_no, call_id, manifest_type, filing_date) VALUES "
          f"({q(m['manifest_no'])}, {m['call_id']}, {q(m['manifest_type'])}, {qdate(m['filing_date'])});")
    w()

    # Containers
    w("-- ----------------------------------------------------------------")
    w("-- 6. Containers  (size is GENERATED, not inserted)")
    w("-- ----------------------------------------------------------------")
    for c in data["containers"]:
        w(f"INSERT INTO container (container_no, iso_type) VALUES "
          f"({q(c['container_no'])}, {q(c['iso_type'])});")
    w()

    # Shipments
    w("-- ----------------------------------------------------------------")
    w("-- 7. Shipments")
    w("-- ----------------------------------------------------------------")
    for s in data["shipments"]:
        w(f"INSERT INTO shipment "
          f"(shipment_no, manifest_no, shipper_id, consignee_id, cargo_description, "
          f"origin_port, hs_code, cargo_quantity, gross_weight) VALUES "
          f"({q(s['shipment_no'])}, {q(s['manifest_no'])}, {s['shipper_id']}, {s['consignee_id']}, "
          f"{q(s['cargo_description'])}, {q(s['origin_port'])}, {q(s['hs_code'])}, "
          f"{s['cargo_quantity']}, {s['gross_weight']});")
    w()

    # Shipment-container links
    w("-- ----------------------------------------------------------------")
    w("-- 8. Shipment-container links")
    w("-- ----------------------------------------------------------------")
    for lnk in data["sc_links"]:
        w(f"INSERT INTO shipment_container (shipment_no, container_no, seal_no, container_status) VALUES "
          f"({q(lnk['shipment_no'])}, {q(lnk['container_no'])}, {q(lnk['seal_no'])}, "
          f"{q(lnk['container_status'])});")
    w()

    # Customs filings
    w("-- ----------------------------------------------------------------")
    w("-- 9. Customs filings")
    w("-- ----------------------------------------------------------------")
    for f in data["filings"]:
        w(f"INSERT INTO customs_filing "
          f"(filing_no, shipment_no, filing_type, filing_date, declared_value, "
          f"duty_amount, filing_status, risk_score) VALUES "
          f"({q(f['filing_no'])}, {q(f['shipment_no'])}, {q(f['filing_type'])}, "
          f"{qdate(f['filing_date'])}, {f['declared_value']}, {qnum(f['duty_amount'])}, "
          f"{q(f['filing_status'])}, {f['risk_score']});")
    w()

    # Inspections
    w("-- ----------------------------------------------------------------")
    w("-- 10. Inspections")
    w("-- ----------------------------------------------------------------")
    for i in data["inspections"]:
        w(f"INSERT INTO inspection "
          f"(filing_no, inspection_no, inspection_date, officer_name, result, remarks) VALUES "
          f"({q(i['filing_no'])}, {i['inspection_no']}, {qdate(i['inspection_date'])}, "
          f"{q(i['officer_name'])}, {q(i['result'])}, {q(i['remarks'])});")
    w()

    w("COMMIT;")
    w()
    w("-- ----------------------------------------------------------------")
    w("-- Verification counts (run after loading)")
    w("-- ----------------------------------------------------------------")
    w(r"\echo ''")
    w(r"\echo '=== Synthetic data loaded ==='")
    w(r"""SELECT
  (SELECT count(*) FROM vessel WHERE imo_number NOT IN ('9321483','9412347','9527817','9633070','9705122','9876543')) AS vessels_gen,
  (SELECT count(*) FROM company WHERE company_id >= 101) AS companies_gen,
  (SELECT count(*) FROM port_call WHERE call_id >= 1001) AS port_calls,
  (SELECT count(*) FROM shipment WHERE shipment_no LIKE 'BL-SYN-%') AS shipments,
  (SELECT count(*) FROM customs_filing WHERE filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%') AS filings,
  (SELECT count(*) FROM container WHERE container_no NOT IN ('MSCU1234565','MSCU7654321','TGHU3456789','CMAU9988776','OOLU5544332','HLXU1122334','TCLU6677889')) AS containers_gen;""")
    w(r"""SELECT call_status, count(*) FROM port_call WHERE call_id >= 1001 GROUP BY call_status ORDER BY call_status;""")
    w(r"""SELECT
  (SELECT count(*) FROM customs_filing WHERE (filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%') AND risk_score > 0.7) AS high_risk_filings,
  (SELECT round(100.0 * count(*) FILTER (WHERE result = 'Discrepancy') / nullif(count(*),0), 1)
   FROM inspection WHERE filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%') AS discrepancy_pct_inspected,
  (SELECT round(100.0 * count(DISTINCT filing_no) FILTER (WHERE result = 'Discrepancy') / nullif((SELECT count(*) FROM customs_filing WHERE filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%'),0), 1)
   FROM inspection WHERE filing_no LIKE 'BE-2026-002%' OR filing_no LIKE 'SB-2026-002%') AS discrepancy_pct_all_filings,
  (SELECT count(*) FROM port_call WHERE call_id >= 1001 AND berth_number IS NOT NULL) AS berth_assigned_calls;""")

    path.write_text("\n".join(lines), encoding="utf-8")
    print(f"[OK] Written {len(lines)} lines to {path}")

# ---------------------------------------------------------------------------
# 9. Load into DB
# ---------------------------------------------------------------------------
def load_sql(dsn: str, sql_path: Path):
    import subprocess
    # Parse DSN for psql args
    # postgresql://user:pass@host:port/db
    import re
    m = re.match(
        r"postgresql://([^:@]+)(?::([^@]*))?@([^:/]+)(?::(\d+))?/(.+)",
        dsn
    )
    if not m:
        sys.exit(f"Cannot parse DATABASE_URL: {dsn}")
    user, password, host, port, dbname = m.groups()
    port = port or "5432"
    # URL-decode %40 -> @ etc.
    import urllib.parse
    password = urllib.parse.unquote(password or "")

    # Find psql
    psql_candidates = [
        r"C:\Program Files\PostgreSQL\18\bin\psql.exe",
        r"C:\Program Files\PostgreSQL\17\bin\psql.exe",
        r"C:\Program Files\PostgreSQL\16\bin\psql.exe",
        "psql",
    ]
    psql = None
    for c in psql_candidates:
        if Path(c).exists() if "\\" in c else True:
            psql = c
            break

    env = os.environ.copy()
    env["PGPASSWORD"] = password

    cmd = [psql, "-U", user, "-h", host, "-p", port, "-d", dbname, "-f", str(sql_path)]
    print(f"[RUN] {' '.join(cmd[:6])} ...")
    result = subprocess.run(cmd, env=env, capture_output=False)
    if result.returncode != 0:
        sys.exit(f"psql failed with exit code {result.returncode}")
    print("[OK] Database loaded.")

# ---------------------------------------------------------------------------
# 10. Entry point
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Generate synthetic port logistics data.")
    parser.add_argument("--load", action="store_true",
                        help="Also load generate_data.sql into the database after writing it.")
    args = parser.parse_args()

    print("[1/3] Generating data...")
    data = generate()

    # Quick stats
    print(f"      vessels={len(data['vessels'])}  companies={len(data['companies'])}  "
          f"calls={len(data['calls'])}  manifests={len(data['manifests'])}")
    print(f"      shipments={len(data['shipments'])}  containers={len(data['containers'])}  "
          f"filings={len(data['filings'])}  inspections={len(data['inspections'])}")
    high_risk = sum(1 for f in data["filings"] if f["risk_score"] > 0.7)
    discrepancy = sum(1 for i in data["inspections"] if i["result"] == "Discrepancy")
    total_insp = len(data["inspections"])
    expected = sum(1 for c in data["calls"] if c["status_intent"] == "Expected")
    print(f"      high_risk_filings={high_risk}  discrepancy_inspections={discrepancy}/{total_insp}  "
          f"expected_calls={expected}")

    # Assertions
    assert len(data["vessels"]) >= 40, f"Too few vessels: {len(data['vessels'])}"
    assert len(data["calls"]) >= 200, f"Too few calls: {len(data['calls'])}"
    assert len(data["shipments"]) >= 500, \
        f"Too few shipments: {len(data['shipments'])} (need 500+)"
    assert len(data["filings"]) >= 500, \
        f"Too few filings: {len(data['filings'])} (need 500+)"
    assert high_risk >= 50, f"Too few high-risk filings: {high_risk} (need 50+)"
    assert expected >= 5, f"Too few Expected calls: {expected}"
    for v in data["vessels"]:
        assert valid_imo(v["imo_number"]), f"Invalid IMO: {v['imo_number']}"
    for c in data["containers"]:
        cn = c["container_no"]
        assert len(cn) == 11 and cn[:4].isalpha() and cn[4:].isdigit(), \
            f"Invalid container: {cn}"
    print("[OK] All assertions passed.")

    print("[2/3] Writing SQL...")
    write_sql(data, OUT_SQL)

    if args.load:
        print("[3/3] Loading into database...")
        dsn = get_db_dsn()
        load_sql(dsn, OUT_SQL)
    else:
        print("[3/3] Skipped (use --load to load into the database).")
        print(f"      To load manually: psql -U postgres -d port_logistics -f {OUT_SQL}")


if __name__ == "__main__":
    main()

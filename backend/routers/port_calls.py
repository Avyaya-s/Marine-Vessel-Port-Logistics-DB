from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import ANY, require
from security import require_step_up
from db import fetch_all, fetch_one, pool
from services.geofence import mark_arrived

router = APIRouter(prefix="/api/port-calls", tags=["port calls"])


def agent_company(user: dict) -> int | None:
    """The agent's company id (to filter by), or None for port staff (see all)."""
    return user["company_id"] if user["role"] == "agent" else None


# "(%(co)s IS NULL OR pc.agent_id = %(co)s)" keeps every row for staff and only
# the agent's own calls for an agent.  The id is a query parameter, never
# pasted into the SQL text.
OWN_CALLS = "(%(co)s::int IS NULL OR pc.agent_id = %(co)s::int)"


@router.get("")
def list_port_calls(user: dict = Depends(require(*ANY))):
    """Port calls with vessel, agent and berth details (agents: only their own)."""
    return fetch_all(f"""
        SELECT pc.call_id, pc.call_status,
               v.vessel_name, v.vessel_type, v.loa, v.draft,
               c.company_name AS agent,
               pc.berth_number, pc.berth_start, pc.berth_end,
               pc.eta, pc.predicted_eta, pc.ata, pc.atb, pc.atd
        FROM port_call pc
        JOIN vessel  v ON v.imo_number = pc.imo_number
        JOIN company c ON c.company_id = pc.agent_id
        WHERE {OWN_CALLS}
        ORDER BY pc.eta
    """, {"co": agent_company(user)})


@router.get("/summary")
def status_summary(user: dict = Depends(require(*ANY))):
    """How many calls are in each status (agents: only their own)."""
    rows = fetch_all(f"SELECT call_status, count(*) AS n FROM port_call pc WHERE {OWN_CALLS} GROUP BY call_status",
                     {"co": agent_company(user)})
    counts = {status: 0 for status in ("Expected", "Waiting", "Berthed", "Departed")}
    counts.update({r["call_status"]: r["n"] for r in rows})
    return counts


@router.post("/{call_id}/allocate", dependencies=[Depends(require_step_up)])
def allocate_berth(call_id: int, user: dict = Depends(require("admin", "operations"))):
    """Run the allocate_berth() stored procedure for one call (port staff only)."""
    row = fetch_one("CALL allocate_berth(%s)", (call_id,))
    return {"call_id": call_id, "berth": row["o_berth"],
            "berth_start": row["o_start"], "berth_end": row["o_end"]}


class _ArrivalBody(BaseModel):
    ata: Optional[datetime] = None


@router.post("/{call_id}/set-arrived", dependencies=[Depends(require_step_up)])
def set_arrived(
    call_id: int,
    body: _ArrivalBody = _ArrivalBody(),
    user: dict = Depends(require("admin", "operations")),
):
    """Manually mark a port call as arrived (port staff only).

    Optional JSON body: {"ata": "2026-06-01T08:00:00Z"}  — defaults to now UTC.
    Returns 404 if call_id unknown, 409 if already has ata or not Expected.
    """
    ata = body.ata if body.ata is not None else datetime.now(timezone.utc)
    # Ensure tz-aware UTC
    if ata.tzinfo is None:
        ata = ata.replace(tzinfo=timezone.utc)
    else:
        ata = ata.astimezone(timezone.utc)

    # Check the call exists
    exists = fetch_all(
        "SELECT call_id FROM port_call WHERE call_id = %s", (call_id,)
    )
    if not exists:
        raise HTTPException(404, f"Port call {call_id} not found.")

    with pool.connection() as conn:
        ok = mark_arrived(conn, call_id, ata, source="manual")

    if not ok:
        raise HTTPException(409, "Port call already has an ata or is not in Expected status.")

    # Re-read call_status (set by trigger)
    row = fetch_all(
        "SELECT call_status FROM port_call WHERE call_id = %s", (call_id,)
    )[0]
    return {"call_id": call_id, "ata": ata, "call_status": row["call_status"]}

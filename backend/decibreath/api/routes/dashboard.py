"""Official dashboard: ranked hotspots, complaint triage, trends, evidence exports.
Every route here requires a verified official (or admin) account."""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import Field, StringConstraints
from sqlalchemy import select, text

from decibreath.api.pagination import Cursor, Limit, decode_cursor, page
from decibreath.api.schemas import Strict
from decibreath.auth.deps import DB, Official, WriteLimit
from decibreath.config import get_settings
from decibreath.models import CaseEvent, CaseStatus, Complaint, ComplaintCase
from decibreath.services import evidence
from decibreath.services.audit import audit
from decibreath.services.runs import city_or_404, current_run

router = APIRouter(prefix="/dashboard", tags=["dashboard"])

CASE_SORT_KEYS: dict[str, tuple[str, ...]] = {
    "priority": ("priority", "last_at", "id"),
    "recent": ("last_at", "id"),
    "reports": ("complaint_count", "id"),
}

TRANSITIONS: dict[CaseStatus, set[CaseStatus]] = {
    CaseStatus.new: {CaseStatus.triaged, CaseStatus.rejected},
    CaseStatus.triaged: {CaseStatus.investigating, CaseStatus.rejected, CaseStatus.new},
    CaseStatus.investigating: {CaseStatus.action_taken, CaseStatus.triaged, CaseStatus.rejected},
    CaseStatus.action_taken: {CaseStatus.resolved, CaseStatus.investigating},
    CaseStatus.resolved: {CaseStatus.investigating},
    CaseStatus.rejected: {CaseStatus.triaged},
}


@router.get("/{city_id}/overview")
def overview(city_id: str, user: Official, db: DB) -> dict[str, Any]:
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    cases = (
        db.execute(
            text(
                "SELECT status, count(*) AS n FROM complaint_case WHERE city_id = :c GROUP BY status"
            ),
            {"c": city.id},
        )
        .mappings()
        .all()
    )
    weekly = (
        db.execute(
            text("""SELECT date_trunc('week', created_at)::date AS week, count(*) AS n FROM complaint
                WHERE city_id = :c AND created_at > now() - interval '12 weeks' GROUP BY 1 ORDER BY 1"""),
            {"c": city.id},
        )
        .mappings()
        .all()
    )
    sensitive = db.scalar(
        text("""SELECT count(DISTINCT p.id) FROM poi p JOIN hotspot h ON h.run_id = :r AND ST_Intersects(h.geom, p.geom)
                WHERE p.is_sensitive"""),
        {"r": run.id},
    )
    return {
        "run": {"id": run.id, "built_at": run.started_at, "metrics": run.metrics},
        "cases_by_status": {r["status"]: r["n"] for r in cases},
        "complaints_weekly": [dict(r) for r in weekly],
        "sensitive_sites_in_hotspots": sensitive or 0,
    }


@router.get("/{city_id}/hotspots")
def ranked_hotspots(city_id: str, user: Official, db: DB) -> list[dict[str, Any]]:
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    rows = (
        db.execute(
            text("""
        SELECT h.id, h.rank, h.label, h.zone_class, h.laeq_day, h.laeq_night, h.exceed_day, h.exceed_night,
               h.n_cells, h.n_tracks, h.sensitive_sites, h.persistence, h.score,
               round(ST_Y(ST_Centroid(h.geom))::numeric, 5) AS lat, round(ST_X(ST_Centroid(h.geom))::numeric, 5) AS lon,
               (SELECT count(*) FROM complaint_case cc WHERE cc.city_id = h.city_id AND ST_Intersects(cc.geom, h.geom)
                   AND cc.status NOT IN ('resolved', 'rejected')) AS open_cases,
               (SELECT coalesce(sum(cc.complaint_count), 0) FROM complaint_case cc WHERE cc.city_id = h.city_id
                   AND ST_Intersects(cc.geom, h.geom)) AS complaints
        FROM hotspot h WHERE h.run_id = :r ORDER BY h.rank"""),
            {"r": run.id},
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


@router.get("/{city_id}/cases")
def triage_queue(
    city_id: str,
    user: Official,
    db: DB,
    response: Response,
    status_: Annotated[list[CaseStatus] | None, Query(alias="status")] = None,
    sort: Literal["priority", "recent", "reports"] = "priority",
    limit: Limit = None,
    cursor: Cursor = None,
) -> list[dict[str, Any]]:
    city = city_or_404(city_id)
    statuses = [
        s.value
        for s in (
            status_
            or [
                CaseStatus.new,
                CaseStatus.triaged,
                CaseStatus.investigating,
                CaseStatus.action_taken,
            ]
        )
    ]
    # Every sort ends in c.id so keyset pages are stable; all keys descend, so one row comparison
    # `(keys) < (cursor)` continues the order.
    keys = CASE_SORT_KEYS[sort]
    order = ", ".join(f"c.{k} DESC" for k in keys)
    size = limit or 200  # without `limit`: the first 200, as before pagination existed
    params: dict[str, Any] = {"c": city.id, "s": statuses, "lim": size + 1}
    after = ""
    if cursor:
        values = decode_cursor(cursor, len(keys))
        try:
            for i, (k, v) in enumerate(zip(keys, values, strict=True)):
                params[f"k{i}"] = datetime.fromisoformat(v) if k == "last_at" else int(v)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid cursor.") from exc
        cols = ", ".join(f"c.{k}" for k in keys)
        marks = ", ".join(f":k{i}" for i in range(len(keys)))
        after = f"AND ({cols}) < ({marks})"
    rows = (
        db.execute(
            text(f"""
        SELECT c.id, c.ref, c.category, c.status, c.priority, c.complaint_count, c.first_at, c.last_at, c.updated_at,
               c.hotspot_id, h.rank AS hotspot_rank, h.label AS hotspot_label,
               round(ST_Y(c.geom)::numeric, 5) AS lat, round(ST_X(c.geom)::numeric, 5) AS lon,
               (SELECT count(*) FROM poi p WHERE p.city_id = c.city_id AND p.is_sensitive
                  AND ST_DWithin(p.geom::geography, c.geom::geography, 150)) AS sensitive_nearby
        FROM complaint_case c LEFT JOIN hotspot h ON h.id = c.hotspot_id
        WHERE c.city_id = :c AND c.status = ANY(:s) {after} ORDER BY {order} LIMIT :lim"""),  # noqa: S608 — order/after come from fixed maps
            params,
        )
        .mappings()
        .all()
    )
    kept = page([dict(r) for r in rows], size, response, lambda r: [r[k] for k in keys])
    return kept


@router.get("/cases/{case_id}")
def case_detail(case_id: int, user: Official, db: DB) -> dict[str, Any]:
    case = db.get(ComplaintCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such case.")
    complaints = db.scalars(
        select(Complaint).where(Complaint.case_id == case.id).order_by(Complaint.occurred_at)
    ).all()
    pt = db.execute(
        text("SELECT ST_X(geom), ST_Y(geom) FROM complaint_case WHERE id = :i"), {"i": case.id}
    ).one()
    return {
        "id": case.id,
        "ref": case.ref,
        "category": case.category.value,
        "status": case.status.value,
        "priority": case.priority,
        "complaint_count": case.complaint_count,
        "first_at": case.first_at,
        "last_at": case.last_at,
        "lon": pt[0],
        "lat": pt[1],
        "hotspot_id": case.hotspot_id,
        "allowed_next": sorted(s.value for s in TRANSITIONS[case.status]),
        "complaints": [
            {
                "id": str(c.id),
                "occurred_at": c.occurred_at,
                "description": c.description,
                "duplicate": c.is_duplicate,
                "photo": f"/api/v1/dashboard/photos/{c.photo_path}" if c.photo_path else None,
            }
            for c in complaints
        ],
        "events": [
            {
                "at": e.created_at,
                "from": e.from_status,
                "to": e.to_status,
                "note": e.note,
                "by": "resident" if e.from_status is None else "official",
            }
            for e in case.events
        ],
    }


class CaseUpdate(Strict):
    status: CaseStatus
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] = ""
    priority: Annotated[int, Field(ge=0, le=100)] | None = None


@router.patch("/cases/{case_id}", dependencies=[WriteLimit])
def update_case(
    case_id: int, body: CaseUpdate, user: Official, request: Request, db: DB
) -> dict[str, Any]:
    case = db.get(ComplaintCase, case_id)
    if case is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such case.")
    if body.status != case.status and body.status not in TRANSITIONS[case.status]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"A {case.status.value} case can't move to {body.status.value}.",
        )
    previous = case.status
    case.status = body.status
    if body.priority is not None:
        case.priority = body.priority
    case.assignee_id = user.id
    db.add(
        CaseEvent(
            case_id=case.id,
            actor_id=user.id,
            from_status=previous.value,
            to_status=body.status.value,
            note=body.note,
        )
    )
    audit(
        db,
        "case.updated",
        actor=user.id,
        target_type="case",
        target_id=case.ref,
        request=request,
        from_status=previous.value,
        to_status=body.status.value,
    )
    db.commit()
    return {
        "id": case.id,
        "ref": case.ref,
        "status": case.status.value,
        "previous": previous.value,
        # Undo is offered only when the workflow allows moving straight back (resolved -> action_taken isn't).
        "can_undo": previous != case.status and previous in TRANSITIONS[case.status],
        "allowed_next": sorted(s.value for s in TRANSITIONS[case.status]),
    }


@router.get("/photos/{name}", include_in_schema=False)
def photo(
    name: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}\.jpg$")], user: Official
) -> FileResponse:
    path = get_settings().upload_dir / name
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Photo not found.")
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"}
    )


@router.get("/{city_id}/trends")
def trends(city_id: str, user: Official, db: DB) -> dict[str, Any]:
    city = city_or_404(city_id)
    stations = (
        db.execute(
            text("""SELECT s.name, s.zone_class, r.year, r.period, r.leq_db FROM station s JOIN station_reading r ON r.station_id = s.id
                WHERE s.city_name = :n ORDER BY s.name, r.year"""),
            {"n": city.cpcb_name},
        )
        .mappings()
        .all()
    )
    monthly = (
        db.execute(
            text("""SELECT date_trunc('month', measured_at)::date AS month, count(*) AS samples,
                       count(DISTINCT COALESCE(track_ref, contributor_id::text)) AS tracks
                FROM measurement WHERE city_id = :c GROUP BY 1 ORDER BY 1"""),
            {"c": city.id},
        )
        .mappings()
        .all()
    )
    return {
        "official_stations": [dict(r) for r in stations],
        "crowd_monthly": [dict(r) for r in monthly],
    }


@router.get("/hotspots/{hotspot_id}/evidence.{fmt}")
def evidence_pack(
    hotspot_id: int, fmt: Literal["pdf", "csv"], user: Official, request: Request, db: DB
) -> Response:
    pack = evidence.gather(db, hotspot_id)
    if pack is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such hotspot.")
    audit(
        db,
        "evidence.exported",
        actor=user.id,
        target_type="hotspot",
        target_id=str(hotspot_id),
        request=request,
        fmt=fmt,
    )
    db.commit()
    name = f"decibreath-hotspot-{pack['hotspot']['rank']}-run{pack['hotspot']['run_id']}"
    if fmt == "csv":
        return Response(
            evidence.to_csv(pack),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
        )
    who = f"{user.display_name}, {user.organisation or 'unverified organisation'}"
    return Response(
        evidence.to_pdf(pack, who),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}.pdf"'},
    )

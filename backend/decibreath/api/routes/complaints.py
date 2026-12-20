"""Residents file complaints; complaints are grouped into cases officials can act on."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile, status
from sqlalchemy import select, text

from decibreath.api.http_cache import public_cache
from decibreath.auth.deps import DB, ReadLimit, VerifiedUser, WriteLimit
from decibreath.config import get_settings
from decibreath.models import Complaint, ComplaintCase, ComplaintCategory
from decibreath.services.audit import audit
from decibreath.services.complaints import PhotoError, file_complaint
from decibreath.services.runs import city_for_point, city_or_404

router = APIRouter(tags=["complaints"])


@router.post("/complaints", status_code=201, dependencies=[WriteLimit])
async def create(
    request: Request,
    user: VerifiedUser,
    db: DB,
    category: Annotated[ComplaintCategory, Form()],
    lat: Annotated[float, Form(ge=-90, le=90)],
    lon: Annotated[float, Form(ge=-180, le=180)],
    occurred_at: Annotated[datetime, Form()],
    description: Annotated[str, Form(max_length=1000)] = "",
    photo: Annotated[UploadFile | None, File()] = None,
) -> dict[str, Any]:
    city = city_for_point(lon, lat)
    if city is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Complaints are passed to the noise cells of Chennai and Bengaluru only for now. "
            "Elsewhere in India, noise complaints go to your State Pollution Control Board "
            "(a Pollution Control Committee in Union Territories).",
        )
    when = occurred_at if occurred_at.tzinfo else occurred_at.replace(tzinfo=UTC)
    now = datetime.now(UTC)
    if not (now - timedelta(days=30) <= when <= now + timedelta(minutes=5)):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "The noise must have happened within the last 30 days.",
        )
    data = None
    if photo is not None and photo.filename:
        data = await photo.read(get_settings().upload_max_bytes + 1)
    try:
        complaint, case, duplicate = file_complaint(
            db, user, city, category, description, lon, lat, when, data
        )
    except PhotoError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    audit(
        db,
        "complaint.created",
        actor=user.id,
        target_type="complaint",
        target_id=str(complaint.id),
        request=request,
        case=case.ref,
        duplicate=duplicate,
    )
    db.commit()
    return {
        "id": str(complaint.id),
        "case_ref": case.ref,
        "case_status": case.status.value,
        "joined_existing_case": case.complaint_count > 1,
        "duplicate": duplicate,
        "others_reporting": max(0, case.complaint_count - 1),
    }


@router.get("/complaints/mine")
def mine(user: VerifiedUser, db: DB) -> list[dict[str, Any]]:
    rows = db.execute(
        select(
            Complaint.id,
            Complaint.category,
            Complaint.occurred_at,
            Complaint.is_duplicate,
            ComplaintCase.ref,
            ComplaintCase.status,
            ComplaintCase.complaint_count,
            ComplaintCase.updated_at,
        )
        .join(ComplaintCase, Complaint.case_id == ComplaintCase.id)
        .where(Complaint.user_id == user.id)
        .order_by(Complaint.created_at.desc())
    ).all()
    return [
        {
            "id": str(r[0]),
            "category": r[1].value,
            "occurred_at": r[2],
            "duplicate": r[3],
            "case_ref": r[4],
            "case_status": r[5].value,
            "case_complaints": r[6],
            "case_updated_at": r[7],
        }
        for r in rows
    ]


@router.get("/cities/{city_id}/cases", dependencies=[ReadLimit])
def public_cases(city_id: str, db: DB, response: Response) -> dict[str, Any]:
    """Public view: where people are complaining, how many, and whether anything is happening.
    Locations are case centroids rounded to ~100 m; no descriptions, photos or people."""
    city = city_or_404(city_id)
    # Same for every caller and already anonymised; a minute of staleness is fine on a map.
    public_cache(response, max_age=60, swr=300)
    rows = (
        db.execute(
            text("""SELECT ref, category, status, complaint_count, last_at,
                       round(ST_X(geom)::numeric, 3) AS lon, round(ST_Y(geom)::numeric, 3) AS lat
                FROM complaint_case WHERE city_id = :c AND last_at > now() - interval '90 days'"""),
            {"c": city.id},
        )
        .mappings()
        .all()
    )
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [float(r["lon"]), float(r["lat"])]},
                "properties": {
                    k: r[k] for k in ("ref", "category", "status", "complaint_count", "last_at")
                },
            }
            for r in rows
        ],
    }

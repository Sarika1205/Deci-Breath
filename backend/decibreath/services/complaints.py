"""Filing a complaint: validate the photo, place it in a case, record the event."""

import hashlib
import io
from datetime import datetime, timedelta

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from decibreath.cities import CityDef
from decibreath.config import get_settings
from decibreath.models import (
    CaseEvent,
    CaseStatus,
    Complaint,
    ComplaintCase,
    ComplaintCategory,
    User,
)
from decibreath.services.cases import CASE_RADIUS_M, CASE_WINDOW, CaseState, match_case

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
MAX_PIXELS = 40_000_000
MAX_SIDE = 1600
Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # decompression-bomb guard


class PhotoError(ValueError):
    pass


def process_photo(data: bytes) -> tuple[bytes, str]:
    """Validate by decoding (not by extension or Content-Type), then re-encode as a fresh JPEG.

    Re-encoding drops EXIF — including the GPS tag that would reveal exactly where the
    photo was taken from — and any payload hidden after the image data.
    """
    if len(data) > get_settings().upload_max_bytes:
        raise PhotoError("Photos must be under 6 MB.")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ALLOWED_FORMATS:
                raise PhotoError("Use a JPEG, PNG or WebP photo.")
            probe.verify()
        with Image.open(io.BytesIO(data)) as src:
            img = ImageOps.exif_transpose(src).convert("RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            out = io.BytesIO()
            img.save(out, "JPEG", quality=82, optimize=True)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise PhotoError("That file isn't a readable image.") from exc
    clean = out.getvalue()
    return clean, hashlib.sha256(clean).hexdigest()


def _next_ref(db: Session, city: CityDef) -> str:
    n = (
        db.scalar(text("SELECT count(*) FROM complaint_case WHERE city_id = :c"), {"c": city.id})
        or 0
    )
    return f"MNM-{city.id[:3].upper()}-{n + 1:05d}"


def file_complaint(
    db: Session,
    user: User,
    city: CityDef,
    category: ComplaintCategory,
    description: str,
    lon: float,
    lat: float,
    occurred_at: datetime,
    photo: bytes | None,
) -> tuple[Complaint, ComplaintCase, bool]:
    photo_name = photo_hash = None
    if photo is not None:
        clean, photo_hash = process_photo(photo)
        photo_name = f"{photo_hash}.jpg"
        dest = get_settings().upload_dir / photo_name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(clean)

    open_rows = (
        db.execute(
            text(
                "SELECT id FROM complaint_case WHERE city_id = :c AND category = :cat "
                "AND status NOT IN ('resolved', 'rejected') AND last_at > :since "
                "AND ST_DWithin(geom::geography, ST_GeogFromText(:p), :r)"
            ),
            {
                "c": city.id,
                "cat": category.value,
                "since": occurred_at - CASE_WINDOW,
                "p": f"SRID=4326;POINT({lon} {lat})",
                "r": CASE_RADIUS_M * 2,
            },
        )
        .scalars()
        .all()
    )
    cases = (
        {
            c.id: c
            for c in db.scalars(select(ComplaintCase).where(ComplaintCase.id.in_(open_rows))).all()
        }
        if open_rows
        else {}
    )
    states = []
    for c in cases.values():
        reporters = {
            str(uid): at
            for uid, at in db.execute(
                select(Complaint.user_id, Complaint.occurred_at).where(
                    Complaint.case_id == c.id, Complaint.user_id.is_not(None)
                )
            ).all()
        }
        pt = db.execute(
            text("SELECT ST_X(geom), ST_Y(geom) FROM complaint_case WHERE id = :i"), {"i": c.id}
        ).one()
        states.append(
            CaseState(c.id, c.category.value, pt[0], pt[1], c.last_at, c.complaint_count, reporters)
        )

    hit = match_case(lon, lat, category.value, occurred_at, states)
    duplicate = False
    if hit is not None:
        case = cases[hit.id]
        duplicate = hit.absorb(lon, lat, occurred_at, str(user.id))
        case.complaint_count = hit.count
        case.last_at = hit.last_at
        case.geom = f"SRID=4326;POINT({hit.lon} {hit.lat})"
        case.priority = priority(case.complaint_count, case.first_at, case.last_at)
    else:
        case = ComplaintCase(
            ref=_next_ref(db, city),
            city_id=city.id,
            category=category,
            status=CaseStatus.new,
            geom=f"SRID=4326;POINT({lon} {lat})",
            complaint_count=1,
            first_at=occurred_at,
            last_at=occurred_at,
        )
        db.add(case)
        db.flush()
        case.hotspot_id = db.scalar(
            text(
                "SELECT h.id FROM hotspot h JOIN pipeline_run r ON r.id = h.run_id AND r.is_current "
                "WHERE ST_Intersects(h.geom, ST_GeomFromEWKT(:p)) LIMIT 1"
            ),
            {"p": f"SRID=4326;POINT({lon} {lat})"},
        )
        case.priority = priority(1, occurred_at, occurred_at)
        db.add(
            CaseEvent(
                case_id=case.id,
                actor_id=user.id,
                from_status=None,
                to_status=CaseStatus.new.value,
                note="Opened by a resident's complaint.",
            )
        )
    complaint = Complaint(
        user_id=user.id,
        city_id=city.id,
        category=category,
        description=description.strip(),
        geom=f"SRID=4326;POINT({lon} {lat})",
        occurred_at=occurred_at,
        photo_path=photo_name,
        photo_sha256=photo_hash,
        case_id=case.id,
        is_duplicate=duplicate,
    )
    db.add(complaint)
    db.flush()
    return complaint, case, duplicate


def priority(count: int, first_at: datetime, last_at: datetime) -> int:
    """30–92: +12 for each extra complaint (up to 4), +2 per day the problem has persisted (up to 7)."""
    span_days = max((last_at - first_at) / timedelta(days=1), 0)
    return int(30 + 12 * min(count - 1, 4) + 2 * min(span_days, 7))

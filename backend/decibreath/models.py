"""Relational schema. Geometry is WGS84 (SRID 4326); metric work happens in UTM in the ML layer."""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from geoalchemy2 import Geometry
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from decibreath.db import Base
from decibreath.legal import ZoneClass


class Provenance(StrEnum):
    official = "official"
    crowd = "crowd"
    simulated = "simulated"


class Role(StrEnum):
    citizen = "citizen"
    contributor = "contributor"
    official = "official"
    admin = "admin"


class CaseStatus(StrEnum):
    new = "new"
    triaged = "triaged"
    investigating = "investigating"
    action_taken = "action_taken"
    resolved = "resolved"
    rejected = "rejected"


class ComplaintCategory(StrEnum):
    traffic = "traffic"
    construction = "construction"
    loudspeaker = "loudspeaker"
    industrial = "industrial"
    event = "event"
    commercial = "commercial"
    other = "other"


def _enum(e: type[StrEnum], name: str) -> SAEnum:
    return SAEnum(e, name=name, values_callable=lambda x: [m.value for m in x])


def _now() -> Any:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


Point = Geometry("POINT", srid=4326, spatial_index=True)


# ---------------------------------------------------------------- reference data


class DataSource(Base):
    __tablename__ = "data_source"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    publisher: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(Text)
    licence: Mapped[str] = mapped_column(String(100))
    licence_url: Mapped[str] = mapped_column(Text)
    provenance: Mapped[Provenance] = mapped_column(_enum(Provenance, "provenance"))
    status: Mapped[str] = mapped_column(String(32))  # verified | unavailable | validation-only
    notes: Mapped[str] = mapped_column(Text, default="")
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    record_count: Mapped[int | None] = mapped_column(Integer)


class City(Base):
    __tablename__ = "city"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    name_ta: Mapped[str] = mapped_column(String(100))
    state: Mapped[str] = mapped_column(String(100))
    bbox: Mapped[Any] = mapped_column(Geometry("POLYGON", srid=4326))
    utm_epsg: Mapped[int] = mapped_column(Integer)
    is_modelled: Mapped[bool] = mapped_column(Boolean, default=False)


class Station(Base):
    """An official monitoring station (CPCB NANMN)."""

    __tablename__ = "station"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    city_name: Mapped[str] = mapped_column(String(64), index=True)
    city_id: Mapped[str | None] = mapped_column(ForeignKey("city.id"))
    name: Mapped[str] = mapped_column(String(120))
    zone_class: Mapped[ZoneClass] = mapped_column(_enum(ZoneClass, "zone_class"))
    geom: Mapped[Any] = mapped_column(
        Geometry("POINT", srid=4326, spatial_index=True, nullable=True), nullable=True
    )
    location_note: Mapped[str] = mapped_column(Text, default="")
    source_id: Mapped[str] = mapped_column(ForeignKey("data_source.id"))
    readings: Mapped[list["StationReading"]] = relationship(back_populates="station")
    __table_args__ = (UniqueConstraint("city_name", "name"),)


class StationReading(Base):
    __tablename__ = "station_reading"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    station_id: Mapped[int] = mapped_column(ForeignKey("station.id", ondelete="CASCADE"))
    year: Mapped[int] = mapped_column(Integer)
    period: Mapped[str] = mapped_column(String(8))
    leq_db: Mapped[float] = mapped_column(Float)
    source_id: Mapped[str] = mapped_column(ForeignKey("data_source.id"))
    station: Mapped[Station] = relationship(back_populates="readings")
    __table_args__ = (UniqueConstraint("station_id", "year", "period"),)


class Measurement(Base):
    """A single sound-level observation (crowd-sourced or contributed).

    Contributor readings are stored already fuzzed — the exact location never reaches the DB.
    """

    __tablename__ = "measurement"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # NULL for contributor readings outside the modelled cities (migration 0004).
    city_id: Mapped[str | None] = mapped_column(ForeignKey("city.id"), index=True)
    geom: Mapped[Any] = mapped_column(Point)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # The corrected level as submitted: any calibration offset is already included.
    laeq_db: Mapped[float] = mapped_column(Float)
    period: Mapped[str] = mapped_column(String(8))
    provenance: Mapped[Provenance] = mapped_column(_enum(Provenance, "provenance"))
    source_id: Mapped[str] = mapped_column(ForeignKey("data_source.id"))
    track_ref: Mapped[str | None] = mapped_column(String(64), index=True)
    accuracy_m: Mapped[float | None] = mapped_column(Float)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    # Metadata: the offset already applied to laeq_db (meter − phone). Never add it again.
    calibration_offset_db: Mapped[float] = mapped_column(Float, default=0.0)
    contributor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    # How a contributor gave the position: NULL/"gps" = device fix, "typed" = typed address.
    location_source: Mapped[str | None] = mapped_column(String(8))
    created_at: Mapped[datetime] = _now()
    __table_args__ = (
        Index("ix_measurement_geog", text("(geom::geography)"), postgresql_using="gist"),
    )  # metre-radius searches (migration 0002)


class Poi(Base):
    __tablename__ = "poi"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    osm_ref: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    geom: Mapped[Any] = mapped_column(Point)
    # Address reports search by metres (`ST_DWithin(geom::geography, …)`), which the geometry
    # index cannot serve; this expression index can (migration 0002).
    __table_args__ = (
        UniqueConstraint("city_id", "osm_ref"),
        Index("ix_poi_geog", text("(geom::geography)"), postgresql_using="gist"),
    )


class Road(Base):
    __tablename__ = "road"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    osm_ref: Mapped[str] = mapped_column(String(32))
    highway: Mapped[str] = mapped_column(String(32))
    name: Mapped[str | None] = mapped_column(String(200))
    geom: Mapped[Any] = mapped_column(Geometry("LINESTRING", srid=4326, spatial_index=True))
    __table_args__ = (
        Index("ix_road_geog", text("(geom::geography)"), postgresql_using="gist"),
    )  # metre-radius searches (migration 0002)


class LandUse(Base):
    __tablename__ = "landuse"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    osm_ref: Mapped[str] = mapped_column(String(32))
    zone_class: Mapped[ZoneClass] = mapped_column(_enum(ZoneClass, "zone_class"))
    geom: Mapped[Any] = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=True))


# ---------------------------------------------------------------- model outputs


class PipelineRun(Base):
    __tablename__ = "pipeline_run"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    started_at: Mapped[datetime] = _now()
    params: Mapped[dict[str, Any]] = mapped_column(JSONB)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class GridCell(Base):
    __tablename__ = "grid_cell"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_run.id", ondelete="CASCADE"))
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    cell_key: Mapped[str] = mapped_column(String(32))
    geom: Mapped[Any] = mapped_column(Geometry("POLYGON", srid=4326, spatial_index=True))
    zone_class: Mapped[ZoneClass] = mapped_column(_enum(ZoneClass, "zone_class"))
    zone_basis: Mapped[str] = mapped_column(String(32))
    laeq_day: Mapped[float | None] = mapped_column(Float)
    laeq_night: Mapped[float | None] = mapped_column(Float)
    variability_db: Mapped[float | None] = mapped_column(Float)
    n_samples: Mapped[int] = mapped_column(Integer)
    n_tracks: Mapped[int] = mapped_column(Integer)
    n_contributors: Mapped[int] = mapped_column(Integer, default=0)
    publishable: Mapped[bool] = mapped_column(Boolean, default=True)
    cluster: Mapped[int] = mapped_column(Integer, default=-1)
    hotspot_id: Mapped[int | None] = mapped_column(ForeignKey("hotspot.id", ondelete="SET NULL"))
    # Map calls filter `run_id = :r AND publishable` (migration 0002).
    __table_args__ = (Index("ix_grid_cell_run_pub", "run_id", "publishable"),)


class Surface(Base):
    """A gridded interpolation (GP / kriging) for one time band."""

    __tablename__ = "surface"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_run.id", ondelete="CASCADE"))
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    band: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    __table_args__ = (UniqueConstraint("run_id", "band"),)


class Hotspot(Base):
    __tablename__ = "hotspot"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("pipeline_run.id", ondelete="CASCADE"))
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    label: Mapped[str] = mapped_column(String(200))
    geom: Mapped[Any] = mapped_column(Geometry("POLYGON", srid=4326, spatial_index=True))
    zone_class: Mapped[ZoneClass] = mapped_column(_enum(ZoneClass, "zone_class"))
    laeq_day: Mapped[float] = mapped_column(Float)
    laeq_night: Mapped[float] = mapped_column(Float)
    exceed_day: Mapped[float] = mapped_column(Float)
    exceed_night: Mapped[float] = mapped_column(Float)
    n_cells: Mapped[int] = mapped_column(Integer)
    n_tracks: Mapped[int] = mapped_column(Integer)
    sensitive_sites: Mapped[int] = mapped_column(Integer, default=0)
    persistence: Mapped[float] = mapped_column(Float)
    score: Mapped[float] = mapped_column(Float)
    # `WHERE run_id = :r ORDER BY rank` on every hotspot list (migration 0002).
    __table_args__ = (Index("ix_hotspot_run_rank", "run_id", "rank"),)


# ---------------------------------------------------------------- people


class User(Base):
    __tablename__ = "app_user"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str | None] = mapped_column(String(255))
    google_sub: Mapped[str | None] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(80))
    role: Mapped[Role] = mapped_column(_enum(Role, "role"), default=Role.citizen)
    organisation: Mapped[str | None] = mapped_column(String(160))
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locale: Mapped[str] = mapped_column(String(8), default="en")
    created_at: Mapped[datetime] = _now()
    token_version: Mapped[int] = mapped_column(Integer, default=0)


class RefreshToken(Base):
    __tablename__ = "refresh_token"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    family_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now()
    user_agent: Mapped[str | None] = mapped_column(String(255))


class EmailToken(Base):
    __tablename__ = "email_token"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(16))  # verify | reset
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ApiKey(Base):
    __tablename__ = "api_key"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    prefix: Mapped[str] = mapped_column(String(16), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _now()
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = _now()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    ip: Mapped[str | None] = mapped_column(String(64))
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


# ---------------------------------------------------------------- complaints


class ComplaintCase(Base):
    __tablename__ = "complaint_case"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ref: Mapped[str] = mapped_column(String(24), unique=True)
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    category: Mapped[ComplaintCategory] = mapped_column(_enum(ComplaintCategory, "complaint_cat"))
    status: Mapped[CaseStatus] = mapped_column(_enum(CaseStatus, "case_status"), index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    geom: Mapped[Any] = mapped_column(Point)
    complaint_count: Mapped[int] = mapped_column(Integer, default=0)
    first_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    hotspot_id: Mapped[int | None] = mapped_column(ForeignKey("hotspot.id", ondelete="SET NULL"))
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app_user.id"))
    updated_at: Mapped[datetime] = _now()
    complaints: Mapped[list["Complaint"]] = relationship(back_populates="case")
    events: Mapped[list["CaseEvent"]] = relationship(back_populates="case", order_by="CaseEvent.id")


class Complaint(Base):
    __tablename__ = "complaint"
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL"), index=True
    )
    city_id: Mapped[str] = mapped_column(ForeignKey("city.id"), index=True)
    category: Mapped[ComplaintCategory] = mapped_column(_enum(ComplaintCategory, "complaint_cat"))
    description: Mapped[str] = mapped_column(Text, default="")
    geom: Mapped[Any] = mapped_column(Point)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    photo_path: Mapped[str | None] = mapped_column(String(255))
    photo_sha256: Mapped[str | None] = mapped_column(String(64))
    case_id: Mapped[int | None] = mapped_column(ForeignKey("complaint_case.id"), index=True)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = _now()
    case: Mapped[ComplaintCase | None] = relationship(back_populates="complaints")
    # Weekly complaint counts per city on the dashboard (migration 0002).
    __table_args__ = (Index("ix_complaint_city_created", "city_id", "created_at"),)


class CaseEvent(Base):
    __tablename__ = "case_event"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("complaint_case.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("app_user.id"))
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = _now()
    case: Mapped[ComplaintCase] = relationship(back_populates="events")


class SharedReport(Base):
    __tablename__ = "shared_report"
    slug: Mapped[str] = mapped_column(String(16), primary_key=True)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    label: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _now()


Index("ix_measurement_geom_period", Measurement.city_id, Measurement.period)

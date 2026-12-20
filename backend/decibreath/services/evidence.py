"""Evidence packs: a hotspot's case, in a form an official can attach to a notice."""

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from reportlab.graphics.shapes import Drawing, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy import text
from sqlalchemy.orm import Session

from decibreath.legal import LIMITS, ZoneClass

INK = colors.HexColor("#1d1b16")
PAPER = colors.HexColor("#f4efe4")
SIGNAL = colors.HexColor("#d9411e")
MUTED = colors.HexColor("#6b6458")


def gather(db: Session, hotspot_id: int) -> dict[str, Any] | None:
    h = (
        db.execute(
            text("""SELECT h.*, ST_AsGeoJSON(h.geom, 6) AS gj, r.metrics, r.started_at AS built_at, c.name AS city_name
                FROM hotspot h JOIN pipeline_run r ON r.id = h.run_id JOIN city c ON c.id = h.city_id
                WHERE h.id = :i"""),
            {"i": hotspot_id},
        )
        .mappings()
        .first()
    )
    if h is None:
        return None
    cells = (
        db.execute(
            text("""SELECT cell_key, zone_class, laeq_day, laeq_night, variability_db, n_tracks,
                       round(ST_Y(ST_Centroid(geom))::numeric, 5) AS lat, round(ST_X(ST_Centroid(geom))::numeric, 5) AS lon,
                       ST_AsGeoJSON(geom, 6) AS gj
                FROM grid_cell WHERE hotspot_id = :i AND publishable ORDER BY laeq_night DESC NULLS LAST"""),
            {"i": hotspot_id},
        )
        .mappings()
        .all()
    )
    sensitive = (
        db.execute(
            text("""SELECT kind, name FROM poi WHERE city_id = :c AND is_sensitive AND ST_Intersects(geom, ST_GeomFromGeoJSON(:g))
                ORDER BY kind, name"""),
            {"c": h["city_id"], "g": h["gj"]},
        )
        .mappings()
        .all()
    )
    cases = (
        db.execute(
            text("""SELECT ref, category, status, complaint_count, first_at, last_at FROM complaint_case
                WHERE city_id = :c AND ST_Intersects(geom, ST_GeomFromGeoJSON(:g)) ORDER BY complaint_count DESC"""),
            {"c": h["city_id"], "g": h["gj"]},
        )
        .mappings()
        .all()
    )
    return {
        "hotspot": dict(h),
        "cells": [dict(c) for c in cells],
        "sensitive": [dict(s) for s in sensitive],
        "cases": [dict(c) for c in cases],
    }


def to_csv(pack: dict[str, Any]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    h = pack["hotspot"]
    w.writerow(
        [
            "# Deci-Breath evidence pack",
            f"hotspot #{h['rank']}",
            h["label"],
            f"model run {h['run_id']}",
        ]
    )
    w.writerow(
        [
            "# provenance",
            "crowd-sourced NoiseCapture measurements (ODbL); phone microphones are uncalibrated",
        ]
    )
    w.writerow(
        [
            "cell",
            "lat",
            "lon",
            "zone",
            "laeq_day_db",
            "laeq_night_db",
            "limit_day_db",
            "limit_night_db",
            "variability_db",
            "independent_tracks",
        ]
    )
    for c in pack["cells"]:
        lim = LIMITS[ZoneClass(c["zone_class"])]
        w.writerow(
            [
                c["cell_key"],
                c["lat"],
                c["lon"],
                c["zone_class"],
                c["laeq_day"],
                c["laeq_night"],
                lim.day,
                lim.night,
                c["variability_db"],
                c["n_tracks"],
            ]
        )
    return buf.getvalue()


def _mini_map(pack: dict[str, Any], width: float, height: float) -> Drawing:
    d = Drawing(width, height)
    d.add(Rect(0, 0, width, height, fillColor=PAPER, strokeColor=None))
    polys = [json.loads(c["gj"])["coordinates"][0] for c in pack["cells"]]
    outline = json.loads(pack["hotspot"]["gj"])["coordinates"][0]
    xs = [p[0] for p in outline]
    ys = [p[1] for p in outline]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    span = max(maxx - minx, maxy - miny) or 1e-3
    pad = 10

    def tx(p: list[float]) -> tuple[float, float]:
        return (
            pad + (p[0] - minx) / span * (width - 2 * pad),
            pad + (p[1] - miny) / span * (height - 2 * pad),
        )

    for poly, c in zip(polys, pack["cells"], strict=True):
        lim = LIMITS[ZoneClass(c["zone_class"])].night
        over = (c["laeq_night"] or 0) - lim
        fill = SIGNAL if over >= 3 else colors.HexColor("#b9ad97")
        pts = [v for p in poly for v in tx(p)]
        d.add(Polygon(pts, fillColor=fill, strokeColor=PAPER, strokeWidth=0.4, fillOpacity=0.85))
    d.add(
        Polygon([v for p in outline for v in tx(p)], fillColor=None, strokeColor=INK, strokeWidth=1)
    )
    d.add(
        String(
            pad, 2, f"{miny:.4f}°N {minx:.4f}°E", fontName="Courier", fontSize=6, fillColor=MUTED
        )
    )
    return d


def to_pdf(pack: dict[str, Any], generated_by: str) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=16 * mm,
        title="Deci-Breath evidence pack",
        author="Deci-Breath",
    )
    h = pack["hotspot"]
    zone = ZoneClass(h["zone_class"])
    lim = LIMITS[zone]
    title = ParagraphStyle("t", fontName="Times-Bold", fontSize=20, leading=24, textColor=INK)
    body = ParagraphStyle("b", fontName="Helvetica", fontSize=9.5, leading=13, textColor=INK)
    small = ParagraphStyle("s", parent=body, fontSize=8, leading=11, textColor=MUTED)
    flag = ParagraphStyle("f", parent=body, fontName="Helvetica-Bold", textColor=SIGNAL)

    story: list[Any] = [
        Paragraph(f"Noise hotspot #{h['rank']}: {h['label']}", title),
        Paragraph(
            f"{h['city_name']} · model run {h['run_id']} built {h['built_at']:%d %b %Y} · "
            f"generated {datetime.now(UTC):%d %b %Y %H:%M} UTC for {generated_by}",
            small,
        ),
        Spacer(1, 6 * mm),
    ]
    if h["exceed_night"] > 0:
        story.append(
            Paragraph(
                f"Night limit for a {zone.value} zone is {lim.night:.0f} dB(A). This area averages "
                f"{h['laeq_night']:.1f} dB(A) at night — {h['exceed_night']:.1f} dB over.",
                flag,
            )
        )
    story.append(
        Paragraph(
            f"Day limit {lim.day:.0f} dB(A); measured day average {h['laeq_day']:.1f} dB(A) "
            f"({h['exceed_day']:+.1f} dB). Based on {h['n_tracks']} independent phone recordings across "
            f"{h['n_cells']} map cells of 150 m. Cluster persistence {h['persistence']:.2f}.",
            body,
        )
    )
    story += [Spacer(1, 4 * mm), _mini_map(pack, 170 * mm, 70 * mm), Spacer(1, 4 * mm)]

    if pack["sensitive"]:
        story.append(
            Paragraph("<b>Sensitive sites inside this area</b> (statutory silence zones)", body)
        )
        story.append(
            Paragraph(
                ", ".join(
                    f"{s['name'] or 'Unnamed'} ({s['kind']})" for s in pack["sensitive"][:20]
                ),
                body,
            )
        )
        story.append(Spacer(1, 3 * mm))

    if pack["cases"]:
        story.append(Paragraph("<b>Resident complaint cases in this area</b>", body))
        t = Table(
            [["Case", "Category", "Status", "Reports", "First", "Latest"]]
            + [
                [
                    c["ref"],
                    c["category"],
                    c["status"],
                    c["complaint_count"],
                    f"{c['first_at']:%d %b %Y}",
                    f"{c['last_at']:%d %b %Y}",
                ]
                for c in pack["cases"][:15]
            ],
            hAlign="LEFT",
        )
        t.setStyle(_table_style())
        story += [t, Spacer(1, 3 * mm)]

    story.append(
        Paragraph("<b>Cell measurements</b> (energy-averaged, each phone track counted once)", body)
    )
    rows = [["Cell", "Lat, Lon", "Zone", "Day", "Night", "Night limit", "Tracks"]]
    for c in pack["cells"][:40]:
        rows.append(
            [
                c["cell_key"],
                f"{c['lat']}, {c['lon']}",
                c["zone_class"],
                _fmt(c["laeq_day"]),
                _fmt(c["laeq_night"]),
                f"{LIMITS[ZoneClass(c['zone_class'])].night:.0f}",
                c["n_tracks"],
            ]
        )
    t = Table(rows, hAlign="LEFT", repeatRows=1)
    t.setStyle(_table_style())
    story += [t, Spacer(1, 5 * mm)]
    story.append(
        Paragraph(
            "<b>Provenance and limits of this evidence.</b> Levels come from NoiseCapture (Université Gustave Eiffel / CNRS, "
            "ODbL) phone measurements. Phone microphones are not calibrated instruments; treat levels as indicative "
            "(±5 dB). Cells are only reported where measured. Zone class is taken from OpenStreetMap land use or the "
            "100 m silence-zone rule; it is not the notified zoning. Use this pack to direct a calibrated survey "
            "under the Noise Pollution (Regulation and Control) Rules, 2000 — not as a substitute for one.",
            small,
        )
    )
    doc.build(story)
    return buf.getvalue()


def _fmt(v: float | None) -> str:
    return "—" if v is None else f"{v:.1f}"


def _table_style() -> TableStyle:
    return TableStyle(
        [
            ("FONT", (0, 0), (-1, -1), "Helvetica", 8),
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8),
            ("TEXTCOLOR", (0, 0), (-1, -1), INK),
            ("LINEBELOW", (0, 0), (-1, 0), 0.6, INK),
            ("LINEBELOW", (0, 1), (-1, -1), 0.2, colors.HexColor("#d8d0bf")),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )

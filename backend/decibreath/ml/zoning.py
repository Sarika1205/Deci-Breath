"""Assign each cell the legal zone class that sets its limit.

Order of precedence (strictest wins where the law is explicit):
1. silence  — cell centre within 100 m of a hospital, school/college or court (Rules 2000);
2. OSM land use containing the cell centre: industrial / commercial (incl. retail) / residential;
3. otherwise residential, marked basis="assumed" so the UI can say so.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from shapely import STRtree, points
from shapely.geometry.base import BaseGeometry

from decibreath.legal import SILENCE_BUFFER_M, ZoneClass


@dataclass
class ZoneAssignment:
    zone: list[ZoneClass]
    basis: list[str]


def assign_zones(
    x: NDArray[np.float64],
    y: NDArray[np.float64],
    sensitive_xy: NDArray[np.float64],
    landuse: list[tuple[BaseGeometry, ZoneClass]],
) -> ZoneAssignment:
    pts = points(np.column_stack([x, y]))
    zone: list[ZoneClass] = [ZoneClass.residential] * len(x)
    basis: list[str] = ["assumed"] * len(x)

    if landuse:
        tree = STRtree([g for g, _ in landuse])
        # Industrial beats commercial beats residential when polygons overlap.
        rank = {ZoneClass.residential: 0, ZoneClass.commercial: 1, ZoneClass.industrial: 2}
        best: dict[int, ZoneClass] = {}
        pt_idx, poly_idx = tree.query(pts, predicate="within")
        for p, g in zip(pt_idx, poly_idx, strict=True):
            z = landuse[int(g)][1]
            if int(p) not in best or rank[z] > rank[best[int(p)]]:
                best[int(p)] = z
        for p, z in best.items():
            zone[p] = z
            basis[p] = "osm-landuse"

    if len(sensitive_xy):
        tree = STRtree(points(sensitive_xy))
        near, _ = tree.query(pts, predicate="dwithin", distance=SILENCE_BUFFER_M)
        for p in set(near.tolist()):
            zone[p] = ZoneClass.silence
            basis[p] = "silence-100m"

    return ZoneAssignment(zone, basis)

"""Metric gridding. Cells are squares in the city's UTM zone, keyed "i:j"."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
from numpy.typing import NDArray
from pyproj import Transformer
from shapely.geometry import Polygon, box
from shapely.ops import transform


@dataclass(frozen=True)
class MetricGrid:
    utm_epsg: int
    cell_m: float = 150.0

    @cached_property
    def _fwd(self) -> Transformer:
        return Transformer.from_crs(4326, self.utm_epsg, always_xy=True)

    @cached_property
    def _inv(self) -> Transformer:
        return Transformer.from_crs(self.utm_epsg, 4326, always_xy=True)

    def to_xy(
        self, lon: NDArray[np.float64], lat: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        x, y = self._fwd.transform(lon, lat)
        return np.asarray(x), np.asarray(y)

    def to_lonlat(
        self, x: NDArray[np.float64], y: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        lon, lat = self._inv.transform(x, y)
        return np.asarray(lon), np.asarray(lat)

    def cell_index(
        self, x: NDArray[np.float64], y: NDArray[np.float64]
    ) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
        return np.floor(x / self.cell_m).astype(np.int64), np.floor(y / self.cell_m).astype(
            np.int64
        )

    def cell_centre(self, i: int, j: int) -> tuple[float, float]:
        return (i + 0.5) * self.cell_m, (j + 0.5) * self.cell_m

    def cell_polygon_wgs84(self, i: int, j: int) -> Polygon:
        sq = box(i * self.cell_m, j * self.cell_m, (i + 1) * self.cell_m, (j + 1) * self.cell_m)
        return transform(lambda x, y, z=None: self._inv.transform(x, y), sq)

    def utm_to_wgs84(self, geom: Polygon) -> Polygon:
        return transform(lambda x, y, z=None: self._inv.transform(x, y), geom)

    def wgs84_to_utm(self, geom: Polygon) -> Polygon:
        return transform(lambda x, y, z=None: self._fwd.transform(x, y), geom)

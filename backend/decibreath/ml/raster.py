"""Stored surface rasters: the shape the pipeline writes and the lookup the request path reads.

Pure Python on purpose. The web process imports this on every address report and route, so it
must not pull in scikit-learn, pandas or hdbscan (100+ MB per worker); fitting lives in
`decibreath.ml.interpolate`, which re-exports these names for older imports.
"""

from typing import TypedDict

MASK_STD_DB = 4.5
BANDS = [f"{h:02d}" for h in range(0, 24, 3)]  # 3-hour bands for the time slider


class Raster(TypedDict):
    bbox: list[float]
    nx: int
    ny: int
    step_deg: float
    values: list[int | None]
    std: list[int]
    mask_std_db: float
    prior_mean_db: float
    kernel: str
    n_train: int


def sample_raster(payload: Raster, lon: float, lat: float) -> tuple[float | None, float | None]:
    """Nearest-node lookup into a stored raster → (level_db or None if masked, std_db)."""
    w, s = payload["bbox"][0], payload["bbox"][1]
    step = payload["step_deg"]
    ix, iy = round((lon - w) / step), round((lat - s) / step)
    if not (0 <= ix < payload["nx"] and 0 <= iy < payload["ny"]):
        return None, None
    k = iy * payload["nx"] + ix
    v = payload["values"][k]
    return (v / 10 if v is not None else None), payload["std"][k] / 10

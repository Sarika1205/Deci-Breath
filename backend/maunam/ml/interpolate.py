"""Gaussian-process regression (simple kriging with a fitted Matérn covariance) of Leq surfaces.

Observations are cell-level Leq values. Each carries its own noise variance (`alpha`): a cell
seen by one uncalibrated phone is trusted less than one confirmed by ten tracks, and an
official station less still. The posterior standard deviation is kept and used to mask the
surface wherever we do not actually know the answer.
"""

from dataclasses import dataclass
from typing import TypedDict

import numpy as np
from numpy.typing import NDArray
from sklearn.gaussian_process import GaussianProcessRegressor
from sklearn.gaussian_process.kernels import ConstantKernel, Kernel, Matern, WhiteKernel

from maunam.ml.grid import MetricGrid

CROWD_BASE_VAR = 4.0  # dB² floor for a cell (micro-location, temporal variation)
CROWD_TRACK_VAR = 25.0  # dB² per single uncalibrated phone track, shrinks with 1/n_tracks
OFFICIAL_VAR = 1.0
MASK_STD_DB = 4.5
FIT_SUBSAMPLE = 900
PREDICT_CHUNK = 2000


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


@dataclass
class Observations:
    x_km: NDArray[np.float64]
    y_km: NDArray[np.float64]
    level: NDArray[np.float64]
    alpha: NDArray[np.float64]

    @classmethod
    def crowd(
        cls,
        x_m: NDArray[np.float64],
        y_m: NDArray[np.float64],
        level: NDArray[np.float64],
        n_tracks: NDArray[np.float64],
    ) -> "Observations":
        alpha = CROWD_BASE_VAR + CROWD_TRACK_VAR / np.maximum(n_tracks, 1)
        return cls(x_m / 1000.0, y_m / 1000.0, level, alpha)

    def concat(self, other: "Observations") -> "Observations":
        return Observations(
            np.concatenate([self.x_km, other.x_km]),
            np.concatenate([self.y_km, other.y_km]),
            np.concatenate([self.level, other.level]),
            np.concatenate([self.alpha, other.alpha]),
        )

    def __len__(self) -> int:
        return len(self.level)


@dataclass
class FittedSurface:
    gp: GaussianProcessRegressor
    prior_mean: float

    def predict(
        self, x_m: NDArray[np.float64], y_m: NDArray[np.float64]
    ) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
        xy = np.column_stack([x_m / 1000.0, y_m / 1000.0])
        # Chunked so the cross-covariance matrix stays small (512 MB hosts).
        means, stds = [], []
        for i in range(0, len(xy), PREDICT_CHUNK):
            m, sd = self.gp.predict(xy[i : i + PREDICT_CHUNK], return_std=True)
            means.append(m)
            stds.append(sd)
        return np.concatenate(means) + self.prior_mean, np.concatenate(stds)

    @property
    def kernel_repr(self) -> str:
        return str(self.gp.kernel_)


def default_kernel() -> Kernel:
    return ConstantKernel(30.0, (1.0, 400.0)) * Matern(
        length_scale=0.6, length_scale_bounds=(0.08, 8.0), nu=1.5
    ) + WhiteKernel(4.0, (0.5, 60.0))


def fit(obs: Observations, seed: int = 0) -> FittedSurface:
    """Fit hyper-parameters (on a subsample when large), then condition on every observation."""
    if len(obs) < 5:
        raise ValueError("need at least 5 observations to fit a surface")
    prior = float(np.average(obs.level, weights=1.0 / obs.alpha))
    xy = np.column_stack([obs.x_km, obs.y_km])
    resid = obs.level - prior
    rng = np.random.default_rng(seed)
    kernel = default_kernel()
    if len(obs) > FIT_SUBSAMPLE:
        idx = rng.choice(len(obs), FIT_SUBSAMPLE, replace=False)
        tuner = GaussianProcessRegressor(
            kernel, alpha=obs.alpha[idx], n_restarts_optimizer=2, random_state=seed
        )
        tuner.fit(xy[idx], resid[idx])
        kernel = tuner.kernel_
        gp = GaussianProcessRegressor(kernel, alpha=obs.alpha, optimizer=None)
    else:
        gp = GaussianProcessRegressor(
            kernel, alpha=obs.alpha, n_restarts_optimizer=2, random_state=seed
        )
    gp.fit(xy, resid)
    return FittedSurface(gp, prior)


def raster(
    surface: FittedSurface,
    grid: MetricGrid,
    bbox: tuple[float, float, float, float],
    step_deg: float = 0.0025,
) -> Raster:
    """Evaluate on a regular lon/lat lattice. Values are dB×10 ints; null where std > mask."""
    w, s, e, n = bbox
    lons = np.arange(w, e + 1e-9, step_deg)
    lats = np.arange(s, n + 1e-9, step_deg)
    glon, glat = np.meshgrid(lons, lats)
    x, y = grid.to_xy(glon.ravel(), glat.ravel())
    mean, std = surface.predict(x, y)
    values = [None if sd > MASK_STD_DB else round(m * 10) for m, sd in zip(mean, std, strict=True)]
    return {
        "bbox": [round(w, 5), round(s, 5), round(lons[-1], 5), round(lats[-1], 5)],
        "nx": len(lons),
        "ny": len(lats),
        "step_deg": step_deg,
        "values": values,
        "std": [round(float(sd) * 10) for sd in std],
        "mask_std_db": MASK_STD_DB,
        "prior_mean_db": round(surface.prior_mean, 1),
        "kernel": surface.kernel_repr,
        "n_train": int(surface.gp.X_train_.shape[0]),
    }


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

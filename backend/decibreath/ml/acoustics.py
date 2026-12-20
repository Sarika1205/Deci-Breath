"""Acoustic arithmetic. Decibels are logarithmic: never average them arithmetically."""

import math
from collections.abc import Iterable, Sequence

import numpy as np
from numpy.typing import ArrayLike, NDArray


def leq(levels_db: ArrayLike) -> float:
    """Energetic (equivalent continuous) mean: 10·log10(mean(10^(L/10)))."""
    arr = np.asarray(levels_db, dtype=float)
    if arr.size == 0:
        raise ValueError("leq of empty sequence")
    return float(10.0 * np.log10(np.mean(np.power(10.0, arr / 10.0))))


def leq_of_groups(groups: Iterable[Sequence[float]]) -> float:
    """Leq where each group (e.g. one phone track) counts once, however long it recorded.

    Without this, a single 40-minute walk outweighs thirty short visits to the same street.
    """
    return leq([leq(g) for g in groups])


def percentile_level(levels_db: ArrayLike, exceeded_pct: float) -> float:
    """L_N: the level exceeded N% of the time (L10 = loud events, L90 = background)."""
    return float(np.percentile(np.asarray(levels_db, dtype=float), 100.0 - exceeded_pct))


def a_weighting_db(freq_hz: NDArray[np.float64] | float) -> NDArray[np.float64]:
    """IEC 61672-1 A-weighting gain in dB. Mirrors the browser implementation."""
    f2 = np.square(np.asarray(freq_hz, dtype=float))
    ra = (12194.0**2 * f2**2) / (
        (f2 + 20.6**2) * np.sqrt((f2 + 107.7**2) * (f2 + 737.9**2)) * (f2 + 12194.0**2)
    )
    with np.errstate(divide="ignore"):
        return np.asarray(20.0 * np.log10(ra) + 2.0, dtype=float)


def exposure_leq(segments: Sequence[tuple[float, float]]) -> float:
    """Time-weighted Leq over (level_db, seconds) segments — used to score a route."""
    total = sum(sec for _, sec in segments)
    if total <= 0:
        raise ValueError("no exposure time")
    energy = sum(sec * 10 ** (lvl / 10) for lvl, sec in segments)
    return 10 * math.log10(energy / total)

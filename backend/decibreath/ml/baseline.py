"""The plain-threshold baseline the clustering has to beat.

A cell is flagged when its own measured Leq exceeds its legal limit by the same margin the
hotspot rule uses. Adjacent flagged cells (8-neighbourhood) form a region. No pooling of
evidence, no noise rejection — exactly what a spreadsheet would do.
"""

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from decibreath.legal import LIMITS, ZoneClass
from decibreath.ml.hotspots import HOTSPOT_MIN_EXCEEDANCE_DB


def flag_cells(
    cells: pd.DataFrame, margin_db: float = HOTSPOT_MIN_EXCEEDANCE_DB
) -> NDArray[np.bool_]:
    """cells: zone, laeq_day, laeq_night (measured only; NaN means not measured)."""
    lim_day = cells["zone"].map(lambda z: LIMITS[ZoneClass(z)].day)
    lim_night = cells["zone"].map(lambda z: LIMITS[ZoneClass(z)].night)
    over_day = (cells["laeq_day"] - lim_day) >= margin_db
    over_night = (cells["laeq_night"] - lim_night) >= margin_db
    return np.asarray((over_day | over_night).fillna(False), dtype=bool)


def regions(cells: pd.DataFrame, flagged: NDArray[np.bool_]) -> NDArray[np.int64]:
    """Connected components of flagged cells; -1 for unflagged."""
    idx = np.flatnonzero(flagged)
    labels = np.full(len(cells), -1, dtype=np.int64)
    if idx.size == 0:
        return labels
    ij = cells.iloc[idx][["i", "j"]].to_numpy()
    lookup = {(int(a), int(b)): n for n, (a, b) in enumerate(ij)}
    rows, cols = [], []
    for n, (a, b) in enumerate(ij):
        for da in (-1, 0, 1):
            for db in (-1, 0, 1):
                m = lookup.get((int(a) + da, int(b) + db))
                if m is not None:
                    rows.append(n)
                    cols.append(m)
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(ij), len(ij)))
    _, comp = connected_components(graph, directed=False)
    labels[idx] = comp
    return labels

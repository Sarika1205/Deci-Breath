"""Cluster-quality and agreement metrics shared by the pipeline and the validation suite."""

from typing import Any

import numpy as np
from numpy.typing import NDArray
from sklearn.metrics import davies_bouldin_score, silhouette_score


def internal_metrics(features: NDArray[np.float64], labels: NDArray[np.int64]) -> dict[str, Any]:
    clustered = labels >= 0
    n_clusters = len(set(labels[clustered].tolist()))
    out: dict[str, Any] = {
        "n_clusters": n_clusters,
        "noise_fraction": round(float(1 - clustered.mean()), 3) if len(labels) else None,
        "silhouette": None,
        "davies_bouldin": None,
    }
    if n_clusters >= 2 and clustered.sum() > n_clusters:
        out["silhouette"] = round(
            float(silhouette_score(features[clustered], labels[clustered])), 3
        )
        out["davies_bouldin"] = round(
            float(davies_bouldin_score(features[clustered], labels[clustered])), 3
        )
    return out


def precision_recall(predicted: NDArray[np.bool_], truth: NDArray[np.bool_]) -> dict[str, float]:
    tp = float(np.sum(predicted & truth))
    fp = float(np.sum(predicted & ~truth))
    fn = float(np.sum(~predicted & truth))
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(f1, 3), "n": len(truth)}


def jaccard(a: NDArray[np.bool_], b: NDArray[np.bool_]) -> float:
    union = np.sum(a | b)
    return float(np.sum(a & b) / union) if union else 1.0

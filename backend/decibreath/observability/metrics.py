"""Hand-written Prometheus text exposition: request counts, latency histogram, DB pool use.

Labels use the matched route template (`/api/v1/cities/{city_id}/summary`), never the raw path,
so label cardinality is bounded by the number of routes. Counters are per process; with several
workers each one reports its own (scrape them separately or run one worker, the default).
"""

import logging
import threading
from collections import defaultdict
from collections.abc import Callable

BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

_lock = threading.Lock()
_requests: dict[tuple[str, str, str], int] = defaultdict(int)
# (route, method) -> [count per bucket..., +Inf count], sum of seconds
_hist: dict[tuple[str, str], list[int]] = {}
_hist_sum: dict[tuple[str, str], float] = defaultdict(float)


def observe(route: str, method: str, status: int, seconds: float) -> None:
    key = (route, method)
    with _lock:
        _requests[(route, method, str(status))] += 1
        counts = _hist.get(key)
        if counts is None:
            counts = _hist[key] = [0] * (len(BUCKETS) + 1)
        for i, upper in enumerate(BUCKETS):
            if seconds <= upper:
                counts[i] += 1
                break
        else:
            counts[-1] += 1
        _hist_sum[key] += seconds


def reset() -> None:
    with _lock:
        _requests.clear()
        _hist.clear()
        _hist_sum.clear()


def _esc(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render(gauges: dict[str, tuple[str, Callable[[], float]]] | None = None) -> str:
    """Prometheus text format 0.0.4. `gauges`: name -> (help, read function)."""
    lines = [
        "# HELP http_requests_total HTTP requests by route template, method and status.",
        "# TYPE http_requests_total counter",
    ]
    with _lock:
        requests = sorted(_requests.items())
        hist = {k: list(v) for k, v in _hist.items()}
        sums = dict(_hist_sum)
    for (route, method, status), n in requests:
        lines.append(
            f'http_requests_total{{route="{_esc(route)}",method="{method}",status="{status}"}} {n}'
        )
    lines += [
        "# HELP http_request_duration_seconds Request latency by route template and method.",
        "# TYPE http_request_duration_seconds histogram",
    ]
    for (route, method), counts in sorted(hist.items()):
        labels = f'route="{_esc(route)}",method="{method}"'
        cumulative = 0
        for upper, n in zip(BUCKETS, counts, strict=False):
            cumulative += n
            lines.append(
                f'http_request_duration_seconds_bucket{{{labels},le="{upper}"}} {cumulative}'
            )
        cumulative += counts[-1]
        lines.append(f'http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {cumulative}')
        lines.append(f"http_request_duration_seconds_sum{{{labels}}} {sums[(route, method)]:.6f}")
        lines.append(f"http_request_duration_seconds_count{{{labels}}} {cumulative}")
    for name, (help_text, read) in sorted((gauges or {}).items()):
        try:
            value = float(read())
        except Exception:  # a broken gauge must never break the scrape
            logging.getLogger(__name__).warning("gauge %s failed", name, exc_info=True)
            continue
        lines += [f"# HELP {name} {help_text}", f"# TYPE {name} gauge", f"{name} {value:g}"]
    return "\n".join(lines) + "\n"

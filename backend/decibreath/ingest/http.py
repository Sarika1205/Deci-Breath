"""Polite HTTP: identified user agent, retries with backoff, and an on-disk cache for raw pulls."""

import time
from pathlib import Path
from typing import Any

import httpx

from decibreath.config import get_settings


def client(timeout: float = 60.0) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        headers={"User-Agent": get_settings().http_user_agent},
        follow_redirects=True,
    )


def get_json(
    url: str, params: dict[str, Any] | None = None, *, retries: int = 4, backoff: float = 8.0
) -> Any:
    last: Exception | None = None
    with client() as c:
        for attempt in range(retries):
            try:
                r = c.get(url, params=params)
                if r.status_code == 429:
                    raise httpx.HTTPStatusError("rate limited", request=r.request, response=r)
                r.raise_for_status()
                return r.json()
            except (httpx.HTTPError, ValueError) as exc:
                last = exc
                time.sleep(backoff * (attempt + 1))
    raise RuntimeError(f"GET {url} failed after {retries} attempts") from last


def download(url: str, dest: Path, *, max_age_hours: float = 24.0) -> Path:
    """Download to dest unless a fresh copy is already cached."""
    if dest.exists() and (time.time() - dest.stat().st_mtime) < max_age_hours * 3600:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with client(timeout=600) as c, c.stream("GET", url) as r:
        r.raise_for_status()
        with tmp.open("wb") as fh:
            for chunk in r.iter_bytes(1 << 16):
                fh.write(chunk)
    tmp.replace(dest)
    return dest

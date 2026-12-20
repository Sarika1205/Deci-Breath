"""Build the modelled air snapshot and write it to a file, for the GitHub mirror.

Run by .github/workflows/air-mirror.yml every 3 h:  python -m decibreath.air.publish OUT.npz
The server reads the published copy first (AIR_MIRROR_URL), because free APIs limit by IP and a
shared cloud IP can be out of quota through no fault of ours. Exit code 1 if nothing was fetched.
"""

import argparse
import json
import logging
import sys
from dataclasses import replace
from pathlib import Path

from decibreath.air.service import AirService, encode_snapshot
from decibreath.air.settings import load_settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # No caches and no mirror here: this run *is* the source of the mirror.
    settings = replace(load_settings(), cache_dir=None, cache_db=False, mirror_url=None)
    svc = AirService.from_settings(settings)
    svc.cpcb_client = None
    svc.refresh()
    snap = svc.snapshot
    n_ok = int((~svc.failed).sum()) if snap is not None else 0
    print(json.dumps({"points": len(svc.points), "refreshed": n_ok, "errors": svc.errors}))
    if snap is None or n_ok == 0:
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(encode_snapshot(snap))
    oldest = snap.oldest_fetch()
    meta = {
        "generated_at": snap.generated_at.isoformat(),
        "oldest_point_fetched_at": oldest.isoformat() if oldest else None,
        "points": len(svc.points),
        "refreshed": n_ok,
        "source": "Open-Meteo Air Quality API (CAMS), CC BY 4.0; modelled, not measured",
    }
    args.out.with_suffix(".json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

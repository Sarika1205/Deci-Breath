"""Command line: `decibreath fetch | load | pipeline | validate | bootstrap | create-user | seed-e2e`."""

import argparse
import json
import logging
import os
import sys


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="decibreath")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fetch = sub.add_parser("fetch", help="Pull every verified source and rebuild data/snapshots")
    p_fetch.add_argument("--only", nargs="*", choices=["cpcb", "noisecapture", "osm", "nyc311"])

    sub.add_parser("load", help="Load snapshots into PostGIS (idempotent)")

    p_pipe = sub.add_parser("pipeline", help="Interpolate surfaces and detect hotspots")
    p_pipe.add_argument("--city", default=None)

    sub.add_parser("validate", help="Run the validation suite and write docs/validation.json")
    p_boot = sub.add_parser("bootstrap", help="Load + pipeline if the database is empty")
    p_boot.add_argument(
        "--if-enabled", action="store_true", help="Do nothing unless BOOTSTRAP_ON_START is true"
    )

    p_user = sub.add_parser("create-user", help="Create a verified user with a given role")
    p_user.add_argument("email")
    p_user.add_argument(
        "--role", default="admin", choices=["citizen", "contributor", "official", "admin"]
    )
    p_user.add_argument("--name", default="Administrator")
    p_user.add_argument("--organisation", default=None)

    sub.add_parser(
        "seed-e2e",
        help="Dev/test only: seeded accounts, a built Chennai model and one open case (idempotent)",
    )

    args = parser.parse_args(argv)
    # Batch jobs legitimately run long statements; the web statement timeout is not for them.
    os.environ["DB_STATEMENT_TIMEOUT_MS"] = "0"

    if args.cmd == "fetch":
        from decibreath.ingest.build import run

        print(json.dumps(run(args.only), indent=2))
    elif args.cmd == "load":
        from decibreath.ingest.load import load_all

        print(json.dumps(load_all(), indent=2))
    elif args.cmd == "pipeline":
        from decibreath.ml.pipeline import run_all

        print(json.dumps(run_all(args.city), indent=2, default=str))
    elif args.cmd == "validate":
        from decibreath.ml.validation import run_validation

        print(json.dumps(run_validation(), indent=2))
    elif args.cmd == "bootstrap":
        from decibreath.services.bootstrap import run as bootstrap

        bootstrap(if_enabled=args.if_enabled)
    elif args.cmd == "create-user":
        import getpass

        from decibreath.auth.users import create_user_cli

        password = (
            getpass.getpass("Password: ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        )
        create_user_cli(args.email, password, args.role, args.name, args.organisation)
    elif args.cmd == "seed-e2e":
        from decibreath.seed_e2e import run as seed_e2e

        print(json.dumps(seed_e2e(), indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())

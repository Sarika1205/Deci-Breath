"""Command line: `maunam fetch | load | pipeline | validate | bootstrap | create-user`."""

import argparse
import json
import logging
import sys


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="maunam")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fetch = sub.add_parser("fetch", help="Pull every verified source and rebuild data/snapshots")
    p_fetch.add_argument("--only", nargs="*", choices=["cpcb", "noisecapture", "osm", "nyc311"])

    sub.add_parser("load", help="Load snapshots into PostGIS (idempotent)")

    p_pipe = sub.add_parser("pipeline", help="Interpolate surfaces and detect hotspots")
    p_pipe.add_argument("--city", default=None)

    sub.add_parser("validate", help="Run the validation suite and write docs/validation.json")
    sub.add_parser("bootstrap", help="Load + pipeline if the database is empty")

    p_user = sub.add_parser("create-user", help="Create a verified user with a given role")
    p_user.add_argument("email")
    p_user.add_argument(
        "--role", default="admin", choices=["citizen", "contributor", "official", "admin"]
    )
    p_user.add_argument("--name", default="Administrator")
    p_user.add_argument("--organisation", default=None)

    args = parser.parse_args(argv)

    if args.cmd == "fetch":
        from maunam.ingest.build import run

        print(json.dumps(run(args.only), indent=2))
    elif args.cmd == "load":
        from maunam.ingest.load import load_all

        print(json.dumps(load_all(), indent=2))
    elif args.cmd == "pipeline":
        from maunam.ml.pipeline import run_all

        print(json.dumps(run_all(args.city), indent=2, default=str))
    elif args.cmd == "validate":
        from maunam.ml.validation import run_validation

        print(json.dumps(run_validation(), indent=2))
    elif args.cmd == "bootstrap":
        from maunam.ingest.load import bootstrap

        bootstrap()
    elif args.cmd == "create-user":
        import getpass

        from maunam.auth.users import create_user_cli

        password = (
            getpass.getpass("Password: ") if sys.stdin.isatty() else sys.stdin.readline().strip()
        )
        create_user_cli(args.email, password, args.role, args.name, args.organisation)
    return 0


if __name__ == "__main__":
    sys.exit(main())

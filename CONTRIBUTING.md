# Contributing

Thank you for helping. Deci-Breath (air and noise for India) is a volunteer, non-commercial project. Code is MIT; data keeps its source licence.

## Names

The product is **Deci-Breath**. The repository is `Deci-Breath`; the Python package and CLI are
`decibreath`, and environment variables start with `DECIBREATH_` ([ADR 0007](docs/adr/0007-rename-to-deci-breath.md)).

## Development setup

Everything runs in Docker:

```sh
docker compose up --build   # web http://localhost:5173, API docs http://localhost:8000/api/docs
```

Compose loads the API's settings from `.env.example`. To change them (admin account, Google
sign-in), copy it to `.env` and point the `api` service's `env_file` at the copy; `.env` is
git-ignored.

Without Docker: Python 3.12+ with PostgreSQL + PostGIS and (optionally) Redis for the backend
(`cd backend && pip install -e .[dev]`), Node 22+ for the frontend (`cd frontend && npm ci &&
npm run dev`).

## Tests and checks

| What | Command |
|---|---|
| Backend tests (PostGIS) | `make test` |
| Lint and types | `make lint` (ruff, ruff format, mypy; eslint, tsc) |
| Frontend unit tests | `cd frontend && npm test` |
| End-to-end | `make e2e` |
| Validation numbers | `make validate` |
| Generated doc tables | `python scripts/render_tables.py --check` |

CI runs all of these on every pull request, plus CodeQL, pip-audit and npm audit. If you cannot
run the backend locally, CI is the reference.

## Rules for numbers

1. **Never invent a number.** Every figure in the README, docs or app must come from a committed
   script run on committed or archived data. If the data does not exist, write "pending" or
   link to where it will come from.
2. **Generated blocks are generated.** Text between `<!-- BEGIN:results:NAME -->` and
   `<!-- END:results:NAME -->` in `README.md`, `docs/case-study.md`, `docs/selection-bias.md` and
   `docs/evaluation.md` is written by `scripts/render_tables.py` from `data/validation/*.json`.
   Do not edit it by hand. To change it, change the analysis, regenerate the JSON, then run
   `python scripts/render_tables.py`. You may move a block or change the prose around it, but
   keep its name. CI fails on drift (`Results / docs-drift`).
3. **Measured vs modelled.** Label every value with its kind and source. Do not present a
   modelled value as a measurement, or Deci-Breath's computed AQI as the official CPCB figure.
4. **No overclaiming.** Do not call the platform validated, audited, official or endorsed.
5. Data or model changes follow the review rule in [docs/governance.md](docs/governance.md).

## Data sources

Before adding a source, check its licence and terms (can we store it? redistribute it? build
derived data?) and record the check in [docs/data-sources.md](docs/data-sources.md). Sources
that forbid redistribution are not used. Never replace a missing source with generated data.
Background: [docs/data-collection-strategy.md](docs/data-collection-strategy.md).

## Translations

Hindi, Tamil and Kannada strings were drafted with machine assistance and need review by native
speakers. To help:

- Open an issue titled "Translation review: <language>" or comment on an existing one.
- Check meaning first, then tone. Health wording (AQI categories, "unhealthy", "sensitive
  groups") and legal wording (noise limits, zones) must be exact; mark anything you are unsure
  about rather than guessing.
- Keep units, numbers and placeholders such as `{{value}}` unchanged.
- Say which language variety you reviewed for (for example Tamil as used in Chennai).

## Pull requests

- Small, focused pull requests with a clear description of what changed and why.
- Tests for code changes; regenerated tables for data changes.
- Security issues: do not open a public issue; see [SECURITY.md](SECURITY.md).
- By contributing you agree your code is released under the MIT licence.

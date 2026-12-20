.PHONY: up down test lint fetch pipeline validate e2e

up:            ## everything: db, redis, mail, api, web — http://localhost:5173
	docker compose up --build

down:
	docker compose down

test:          ## backend tests against PostGIS in compose
	docker compose up -d db
	docker compose run --rm api pytest --cov=decibreath

lint:
	docker compose run --rm --no-deps api sh -c "ruff check . && ruff format --check . && mypy decibreath"
	cd frontend && npm run lint && npm run typecheck

fetch:         ## re-pull every verified source into data/snapshots
	docker compose run --rm api decibreath fetch

pipeline:
	docker compose run --rm api decibreath pipeline

validate:
	docker compose run --rm api decibreath validate

e2e:
	cd frontend && npx playwright test

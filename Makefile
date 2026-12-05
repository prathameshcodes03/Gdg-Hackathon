.PHONY: backend backend-migrate backend-seed mock agent test ingest token preflight

backend:
	cd Backend && python -m uvicorn app.main:app --port 8000 --reload

backend-migrate:
	cd Backend && python -m alembic upgrade head

backend-seed:
	cd Backend && python seed.py

# Optional contract mock (no database): agent needs API_BASE_URL=:8001, API_PREFIX=
mock:
	python -m uvicorn services.mock_api.app:app --port 8001 --reload

agent:
	cd services/agent && python -m agent.main dev

test:
	cd services/agent && python -m pytest tests -q

ingest:
	cd services/agent && python scripts/ingest_kb.py

# The script uses a unique demo-<random> room by default; add --room NAME to reuse one.
token:
	python services/agent/scripts/mint_token.py --identity caller

preflight:
	cd services/agent && python scripts/preflight.py

.PHONY: workers load-test

# Default two workers; override with `AGENT_WORKERS=4 make workers`.
workers:
	cd services/agent && python scripts/run_workers.py

# Configure with LOAD_TEST_BASE_URL / LOAD_TEST_CONCURRENCY / ... env vars.
load-test:
	cd services/agent && python tests/resilience/load_test.py

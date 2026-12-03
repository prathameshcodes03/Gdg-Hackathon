.PHONY: mock agent test ingest token preflight

mock:
	python -m uvicorn services.mock_api.app:app --port 8001 --reload

agent:
	cd services/agent && python -m agent.main dev

test:
	cd services/agent && python -m pytest tests -q

ingest:
	cd services/agent && python scripts/ingest_kb.py

token:
	python services/agent/scripts/mint_token.py --room demo --identity caller

preflight:
	cd services/agent && python scripts/preflight.py

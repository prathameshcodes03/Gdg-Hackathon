# FastAPI backend

The real backend now lives in [`Backend/`](../../Backend/README.md). It owns the
business schema, authentication, deterministic availability, and appointment
workflows.

The AI voice agent reaches it only through the **agent gateway** in
`Backend/app/api/agent.py`, mounted at `/api/agent`. The gateway adapts
`docs/CONTRACT.md` onto the backend's real schemas and services:

- verifies the signed identity token (name + DOB + phone match, indexed lookup) and
  the HMAC confirmation reference bound to the exact patient/action/target before
  any protected read or mutation;
- reuses `book_appointment`, `reschedule_appointment`, `cancel_appointment`, and
  `generate_availability`, so idempotency, audit, read-back verification, and the
  PostgreSQL no-overlap constraint still hold;
- exposes handoff tickets stored in `handoff_tickets`
  (`Backend/migrations/versions/0004_agent_handoff_tickets.py`).

Run it with `make backend` (from the repo root) or:

```bash
cd Backend
python -m alembic upgrade head
python seed.py
uvicorn app.main:app --reload --port 8000
```

`services/mock_api` is retained only as an offline contract fixture for the agent
tests. `db/migrations/0001_business.sql` is a deprecated no-op; apply the backend's
Alembic chain instead.

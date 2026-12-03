# FastAPI backend (teammate-owned)

Implement the contract in `docs/CONTRACT.md`. Until it lands, `services/mock_api`
is the executable spec and the agent integrates against it via `API_BASE_URL`.

Requirements that matter for the demo:

- Identity verification returns a short-lived signed token; every protected read and
  mutation validates it.
- Mutations validate `X-Confirmation-Ref` when `CONFIRMATION_SECRET` is configured,
  and are idempotent by `idempotency_key`.
- Slot conflicts return `409`; unknown or other-patient records return `404`.
- Handoff tickets expose `ticket_id`, `reason`, `summary`, `status`, `created_at`
  for the supervisor dashboard.
- Read endpoints for `calls`, `turns`, `tool_events` so the dashboard does not need
  direct Neon access.
- Do not run on Render's free tier during the demo; it sleeps after idle.

Migrations: `db/migrations/0001_business.sql`. Seed data matches the mock.

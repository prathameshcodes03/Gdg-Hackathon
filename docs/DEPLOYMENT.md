# Deployment

Live deployment recorded on 2026-12-05.

| Layer | Host | URL |
| --- | --- | --- |
| Frontend (React/Vite) | Vercel | https://dentora-dental-clinic-lac.vercel.app |
| Backend (FastAPI) | Vercel Functions (Python runtime) | https://dentora-backend.vercel.app |
| Agent worker (LiveKit/Sarvam) | LiveKit Cloud agent (`ap-south`) | deployed as `dental-agent` |

The backend health endpoint is
[`/api/health`](https://dentora-backend.vercel.app/api/health); the frontend
bundle points at the backend through `VITE_API_URL`.

## Why the backend is on Vercel, not Render

Render rejects every new service on this account with HTTP `402 payment_removed`
(both `render blueprints validate` and `render services create`). That is an
account billing state, not a plan limit; there is no CLI bypass. Once billing is
restored, `render.yaml` at the repository root is ready to create the backend and
agent worker. Until then, the no-card alternative is Vercel's native FastAPI
runtime, which is what is deployed.

## Environment variables

Secrets are never committed. The local root `.env` is gitignored and is the
source for the Vercel/worker values.

### Backend (Vercel project `dentora-backend`)

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | Neon PostgreSQL (pooled) |
| `JWT_SECRET_KEY` | Backend JWT signing |
| `CONFIRMATION_SECRET` | Shared HMAC secret for the confirmation gate |
| `AGENT_GATEWAY_API_KEY` | Shared transport key the worker sends as `X-Agent-Api-Key`; production fails closed with 503 if empty |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET` | LiveKit token minting |
| `LIVEKIT_AGENT_NAME=dental-agent` | Dispatch target |
| `SARVAM_API_KEY` | Voice agent provider |
| `GOOGLE_API_KEY` | Gemini embeddings |
| `ENVIRONMENT=production` | Rejects placeholder secrets |
| `CORS_ORIGINS` | `https://dentora-dental-clinic-lac.vercel.app,http://localhost:5173` |
| `BREVO_*`, `IMAGEKIT_*` | Registration email and avatar uploads |

### Frontend (Vercel project `dentora-dental-clinic`)

| Variable | Value |
| --- | --- |
| `VITE_API_URL` | `https://dentora-backend.vercel.app` |
| `VITE_CLINIC_NAME` | `Dentora Dental Clinic` |
| `VITE_APP_NAME` | `Dentora Dental Clinic` |

### Agent worker

The worker uses the same `DATABASE_URL`, LiveKit, Sarvam, Google,
`CONFIRMATION_SECRET`, and `AGENT_GATEWAY_API_KEY` as the backend, plus:

```bat
set API_BASE_URL=https://dentora-backend.vercel.app
set API_PREFIX=/api/agent
set LIVEKIT_AGENT_NAME=dental-agent
```

Because `CONFIRMATION_SECRET` was not present in the original `.env`, a strong
random value was generated for the deployed backend and appended to the local
root `.env` (gitignored). The worker and backend must always use the same value;
if the secret is rotated, update both the Vercel backend env and `.env`, then
redeploy the backend and restart the worker.

## LiveKit Cloud agent

The worker is deployed to LiveKit Cloud on the free tier (one agent):

- Agent ID `CA_BJtZZcDj6eKJ`, region `ap-south`, dispatch name `dental-agent`.
- Image: `services/agent/Dockerfile` (pyproject install; `python -m agent.main start`).
- Secrets are applied with `lk agent deploy --id ... --secrets-file ...`; the file
  contains the same backend, gateway, confirmation, Sarvam, Google, and database
  values as the Vercel backend.
- `lk --legacy-auth` uses the project API keys from `.env`; no browser sign-in.

Redeploy after an agent change:

```bash
cd services/agent
lk --legacy-auth agent deploy --id CA_BJtZZcDj6eKJ --secrets-file <secrets.env> --yes
```

## Local fallback worker


From the repository root, Git Bash (note the path-conversion guard; without it
`/api/agent` becomes a Windows path):

```bash
cd services/agent
MSYS_NO_PATHCONV=1 \
API_BASE_URL=https://dentora-backend.vercel.app \
API_PREFIX=/api/agent \
LIVEKIT_AGENT_NAME=dental-agent \
../../.venv/Scripts/python.exe -m agent.main dev
```

Windows `cmd`:

```bat
cd services\agent
set API_BASE_URL=https://dentora-backend.vercel.app
set API_PREFIX=/api/agent
set LIVEKIT_AGENT_NAME=dental-agent
..\..\.venv\Scripts\python.exe -m agent.main dev
```

The worker registers with LiveKit Cloud as `dental-agent`. Keep it running for
the browser demo; LiveKit dispatches each room to this worker.

## Redeploy

```bash
# Backend (Backend/vercel.json sets the function timeout)
cd Backend
npx vercel@latest --prod --yes

# Frontend
cd Frontend
npx vercel@latest --prod --yes
```

## Verification

- `GET https://dentora-backend.vercel.app/api/health` → `200`, `database.connected=true`.
- `GET https://dentora-dental-clinic-lac.vercel.app` → `200`; the built bundle
  contains `dentora-backend.vercel.app`.
- CORS preflight from the frontend origin returns `Access-Control-Allow-Origin`
  and exposes `Retry-After`.
- A live WebRTC smoke call through the deployed backend and cloud worker asked
  for Saturday hours and heard “We close at six in the evening on Saturdays, and
  we open at nine.”

- Browser E2E on the live links: login → `/call` → faked microphone speech →
  cloud agent answer in the UI; screenshots, audio, video, and transcript are in
  [`../evidence/browser-live/`](../evidence/browser-live/).
- Staff visibility on the live links: sign in as an admin and open
  `/staff/appointments`; every confirmed browser or voice-agent booking is
  listed with its patient, service, dentist, slot, reference, and request time.
  `GET /api/appointments` is staff-only and scopes DOCTOR accounts to their own
  dentist profile.

## Known limits of this deployment

- Vercel Functions are per-request instances: the backend's in-process rate
  limiter and response cache are per instance, not global. The documented
  single-process semantics apply to a long-running host (Render/Railway/Fly);
  this deployment favors availability over exact global limits.
- The agent worker is hosted on LiveKit Cloud (free tier: one agent, region
  `ap-south`); the local command is a fallback. Render remains blocked by
  `payment_removed`, with `render.yaml` ready once billing is restored.
- The Render Blueprint remains in `render.yaml` for a one-command deploy after
  billing is restored.

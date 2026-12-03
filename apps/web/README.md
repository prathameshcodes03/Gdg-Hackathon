# Web client

Owned by the UI teammates. Requirements from the AI pipeline:

- React + TypeScript + `@livekit/components-react`.
- Join a LiveKit room with a server-minted token that dispatches `dental-agent`
  (see `services/agent/scripts/mint_token.py`).
- Show live transcript (`user_input_transcribed` / transcript items).
- Supervisor view: list open `handoff_tickets`, show the summary, and join the same
  room with a supervisor token.
- Metrics view: calls, per-turn latency waterfall, resolved rate, cost per resolved
  call. Read from the backend's read endpoints over the agent tables.

Do not talk to the agent over a custom WebSocket; all audio and events go through
LiveKit. Do not embed provider keys in the client.

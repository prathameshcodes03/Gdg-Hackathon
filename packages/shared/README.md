# Shared types

Generate from the real backend's `/openapi.json`:

```bash
npx openapi-typescript http://127.0.0.1:8000/openapi.json -o packages/shared/api.d.ts
```

The optional mock (`http://127.0.0.1:8001/openapi.json`) serves the agent contract
and can be used for offline work.

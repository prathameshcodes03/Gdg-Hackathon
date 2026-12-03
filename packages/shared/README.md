# Shared types

Generate from the backend's `/openapi.json` once FastAPI lands:

```bash
npx openapi-typescript http://127.0.0.1:8001/openapi.json -o packages/shared/api.d.ts
```

The mock serves the same document, so the types can be generated today and
regenerated when the real backend replaces it.

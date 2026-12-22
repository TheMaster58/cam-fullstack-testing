# Frontend

React app. Needs Node 24, and the [backend](../backend/README.md) running on port 8000.

```
npm install
npm run dev        # http://localhost:5173
```

Before a commit: `npm run check && npm test`

After changing the API: `npm run api` updates `src/api/openapi.json` and the types made from it.

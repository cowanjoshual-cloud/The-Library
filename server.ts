// Thin entrypoint. The server implementation now lives in server/
// (server/index.ts and its route modules), split out of this monolith
// on 2026-12-23. `npm run dev` / `npm start` still target this file.
import "./server/index.ts";

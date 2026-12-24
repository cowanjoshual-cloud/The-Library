// server/index.ts — entrypoint after the 2026-12-23 monolith split.
// Route modules self-register on import; the import order below preserves the
// original middleware/route ordering of the pre-split server.ts (JSON body
// parse -> token guard -> static -> feature routes -> API 404 -> error handler).
import http from "node:http";
import express, { type Request, type Response, type NextFunction } from "express";
import { app } from "./context.ts";
import { PORT, HOST } from "./paths.ts";
import { sendJsonError, safeHttpStatus, errorMessage } from "./util.ts";
import "./static.ts";
import "./memory.ts";
import "./setup.ts";
import "./chat.ts";
import "./google.ts";
import "./letters.ts";
import "./council.ts";
import "./bluegreen.ts";
import { registerWebSocket } from "./ws.ts";

// Clean JSON 404 for unknown API endpoints
app.use("/api", (_req, res) => {
  sendJsonError(res, 404, "Endpoint not found");
});

// Unified JSON error middleware (handles malformed JSON, oversized bodies, and unexpected errors)
app.use((err: Error & { status?: number; statusCode?: number; type?: string }, _req: Request, res: Response, next: NextFunction) => {
  if (res.headersSent || res.writableEnded) {
    next(err);
    return;
  }
  if (err?.type === "entity.parse.failed" || (err instanceof SyntaxError && "body" in err)) {
    sendJsonError(res, 400, "Invalid JSON request body");
    return;
  }
  if (err?.type === "entity.too.large") {
    sendJsonError(res, 413, "Request body too large");
    return;
  }
  const status = safeHttpStatus(err?.status ?? err?.statusCode, 500);
  sendJsonError(res, status, errorMessage(err));
});

const server = http.createServer(app);
registerWebSocket(server);

server.listen(PORT, HOST, () => {
  console.log(`The Library listening on http://${HOST}:${PORT}`);
});

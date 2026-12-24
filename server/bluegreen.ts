// server/bluegreen.ts — split out of the former monolithic server.ts (2026-12-23).
import path from "node:path";
import { app, blueGreen } from "./context.ts";
import { errorMessage, getBodyObject, isPlainObject, safeString, sendJsonError } from "./util.ts";

// Blue / Green Safe Staged Testing & Live Promotion API
app.get("/api/blue-green/status", (_req, res) => {
  try {
    res.json(blueGreen.getStatus());
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read Blue/Green status"));
  }
});

app.get("/api/blue-green/candidates/:id/diff", (req, res) => {
  const id = safeString(req.params.id).trim();
  if (!id) {
    sendJsonError(res, 400, "candidateId required");
    return;
  }
  try {
    res.json(blueGreen.getCandidateDiffs(id));
  } catch (err) {
    const msg = errorMessage(err, "Failed to compute candidate diff");
    sendJsonError(res, msg.includes("not found") ? 404 : 500, msg);
  }
});

app.post("/api/blue-green/stage", async (req, res) => {
  const data = getBodyObject(req);
  let changes: Array<{ path: string; content: string }> = [];
  if (Array.isArray(data.changes)) {
    for (const item of data.changes) {
      if (!isPlainObject(item) || typeof item.path !== "string" || typeof item.content !== "string") {
        sendJsonError(res, 400, "Each change must be an object with string path and content");
        return;
      }
      changes.push({ path: item.path, content: item.content });
    }
  } else if (typeof data.path === "string" && typeof data.content === "string") {
    changes = [{ path: data.path, content: data.content }];
  } else {
    sendJsonError(res, 400, "Provide path+content or changes[] array");
    return;
  }

  try {
    const reason = safeString(data.reason, "Operator staged Green candidate");
    const candidate = blueGreen.stageChanges(changes, reason);
    const result = data.autoTest === false ? candidate : await blueGreen.testCandidate(candidate.id);
    res.json({ ok: true, candidate: result, status: blueGreen.getStatus() });
  } catch (err) {
    sendJsonError(res, 400, errorMessage(err, "Failed to stage Green candidate"));
  }
});

app.post("/api/blue-green/test", async (req, res) => {
  const data = getBodyObject(req);
  const id = (safeString(data.candidateId) || safeString(data.id)).trim();
  if (!id) {
    sendJsonError(res, 400, "candidateId required");
    return;
  }
  try {
    const candidate = await blueGreen.testCandidate(id);
    res.json({ ok: candidate.status === "passed", candidate, status: blueGreen.getStatus() });
  } catch (err) {
    const msg = errorMessage(err, "Green test failed");
    sendJsonError(res, msg.includes("not found") ? 404 : 500, msg);
  }
});

app.post("/api/blue-green/promote", (req, res) => {
  const data = getBodyObject(req);
  const id = (safeString(data.candidateId) || safeString(data.id)).trim();
  if (!id) {
    sendJsonError(res, 400, "candidateId required");
    return;
  }
  try {
    const out = blueGreen.promoteCandidate(id);
    res.json({ ok: true, ...out, status: blueGreen.getStatus() });
  } catch (err) {
    const msg = errorMessage(err, "Promotion refused");
    sendJsonError(res, msg.includes("not found") ? 404 : 400, msg);
  }
});

app.post("/api/blue-green/rollback", (req, res) => {
  const data = getBodyObject(req);
  const gen = typeof data.generation === "number" ? data.generation : undefined;
  try {
    const out = blueGreen.rollback(gen);
    res.json({ ok: true, ...out, status: blueGreen.getStatus() });
  } catch (err) {
    sendJsonError(res, 400, errorMessage(err, "Rollback failed"));
  }
});


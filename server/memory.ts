// server/memory.ts — split out of the former monolithic server.ts (2026-12-23).
import fs from "node:fs";
import path from "node:path";
import { buildMemoryGraph } from "../src/memoryGraph.ts";
import { app, blueGreen, multiStreamEngine, smartRouter, store, tieredMemory } from "./context.ts";
import { extractGoogleBearerToken } from "./google.ts";
import { ROOT } from "./paths.ts";
import { getSetupStatusPayload } from "./setup.ts";
import { errorMessage, getBodyObject, isPlainObject, safeJsonStringify, safeNonNegInt, safeString, sendJsonError } from "./util.ts";

// Multi-Stream Atomic Session Engine (used by Reading Room live SSE stream)
app.post("/api/memory/multistream", async (req, res) => {
  const data = getBodyObject(req);
  const userQuery = (safeString(data.query) || safeString(data.input)).trim();
  if (!userQuery) {
    sendJsonError(res, 400, "query required");
    return;
  }
  const persona = safeString(data.persona, "concierge").toLowerCase() === "librarian" ? "librarian" : "concierge";
  const wantsSse = safeString(req.query.stream) === "1" || safeString(req.headers.accept).includes("text/event-stream");
  const maxStepsPerStream = safeNonNegInt(data.maxStepsPerStream ?? data.maxSteps, 0);
  const maxWaves = safeNonNegInt(data.maxWaves, 0);
  const checkpointEveryWaves = safeNonNegInt(data.checkpointEveryWaves, wantsSse ? 3 : 0);
  const googleAccessToken = extractGoogleBearerToken(req);

  if (wantsSse) {
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    });
    let closed = false;
    let activeSessionId: string | null = null;
    res.on("close", () => {
      if (!res.writableEnded) {
        closed = true;
        if (activeSessionId) {
          multiStreamEngine.stopSession(activeSessionId);
        }
      }
    });
    const sendEvent = (event: string, payload: unknown) => {
      if (closed || res.writableEnded) return;
      try {
        res.write(`event: ${event}\ndata: ${safeJsonStringify(payload)}\n\n`);
      } catch {
        closed = true;
      }
    };

    const recordMultiStreamTurn = (out: Awaited<ReturnType<typeof multiStreamEngine.runSession>>) => {
      const targetHist = persona === "librarian" ? store.librarianConversation : store.jarvisConversation;
      targetHist.push({
        id: store.newId("msg"),
        role: "user",
        sender: store.userName || "You",
        text: userQuery,
        ts: out.session.startedAt || new Date().toISOString(),
      });
      targetHist.push({
        id: store.newId("msg"),
        role: "assistant",
        sender: persona === "librarian" ? "The Librarian" : "Concierge",
        text: out.final_answer || "",
        model: out.model,
        provider: out.provider,
        trace: {
          steps: out.trace?.steps || [],
          streams: out.session.streams || [],
          wavesRun: out.session.wavesRun,
          totalHops: out.session.totalHops,
          totalRefinedClaims: out.session.totalRefinedClaims,
        },
        ts: out.session.completedAt || new Date().toISOString(),
      });
      if (targetHist.length > 120) targetHist.splice(0, targetHist.length - 120);
      store.saveRuntimeState();
    };

    try {
      const out = await multiStreamEngine.runSession({
        userQuery,
        persona,
        maxStepsPerStream,
        maxWaves,
        checkpointEveryWaves,
        googleAccessToken,
        onEvent: (ev) => {
          if (ev.type === "session_started") {
            activeSessionId = ev.sessionId;
          }
          sendEvent(ev.type, ev);
        },
      });
      activeSessionId = null;
      recordMultiStreamTurn(out);
      sendEvent("done", out);
    } catch (err) {
      activeSessionId = null;
      sendEvent("error", { error: errorMessage(err, "Multi-stream session failed") });
    } finally {
      if (!closed && !res.writableEnded) res.end();
    }
    return;
  }

  try {
    const out = await multiStreamEngine.runSession({
      userQuery,
      persona,
      maxStepsPerStream,
      maxWaves,
      checkpointEveryWaves,
      googleAccessToken,
    });
    const targetHist = persona === "librarian" ? store.librarianConversation : store.jarvisConversation;
    targetHist.push({
      id: store.newId("msg"),
      role: "user",
      sender: store.userName || "You",
      text: userQuery,
      ts: out.session.startedAt || new Date().toISOString(),
    });
    targetHist.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: persona === "librarian" ? "The Librarian" : "Concierge",
      text: out.final_answer || "",
      model: out.model,
      provider: out.provider,
      trace: {
        steps: out.trace?.steps || [],
        streams: out.session.streams || [],
        wavesRun: out.session.wavesRun,
        totalHops: out.session.totalHops,
        totalRefinedClaims: out.session.totalRefinedClaims,
      },
      ts: out.session.completedAt || new Date().toISOString(),
    });
    if (targetHist.length > 120) targetHist.splice(0, targetHist.length - 120);
    store.saveRuntimeState();
    res.json(out);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Multi-stream session failed"));
  }
});

app.get("/api/memory/multistream/sessions", (req, res) => {
  try {
    const rawLimit = safeNonNegInt(req.query.limit, 20);
    const limit = Math.min(Math.max(1, rawLimit || 20), 50);
    res.json({ sessions: multiStreamEngine.listSessions(limit) });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to list sessions"));
  }
});

app.post("/api/memory/multistream/sessions/:id/stop", (req, res) => {
  const id = safeString(req.params.id).trim();
  if (!id) {
    sendJsonError(res, 400, "Session id required");
    return;
  }
  try {
    const result = multiStreamEngine.stopSession(id);
    if (result.status === "not_found") {
      sendJsonError(res, 404, "Session not found");
      return;
    }
    res.json(result);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to stop session"));
  }
});

app.post("/api/memory/multistream/sessions/:id/continue", (req, res) => {
  const id = safeString(req.params.id).trim();
  if (!id) {
    sendJsonError(res, 400, "Session id required");
    return;
  }
  try {
    const result = multiStreamEngine.continueSession(id);
    if (result.status === "not_found") {
      sendJsonError(res, 404, "Session not found");
      return;
    }
    res.json(result);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to continue session"));
  }
});

// Unified Graphical Journal Atlas (Memory Web, Routing Web, Folio & Soul Pulse)
app.get("/api/journal/atlas", (_req, res) => {
  try {
    const memSnap = tieredMemory.getSnapshot();
    const routerSnap = smartRouter.getSnapshot();
    const setupSnap = getSetupStatusPayload();
    const allLetters = Array.from(store.letters.values()).sort((a, b) =>
      b.created_at.localeCompare(a.created_at)
    );
    const folios = Array.from(store.folios.values())
      .sort((a, b) => `${b.day} ${b.time}`.localeCompare(`${a.day} ${a.time}`))
      .slice(0, 30);

    let soulState: Record<string, unknown> | null = null;
    try {
      const soulPath = path.join(ROOT, ".runtime", "soul_state.json");
      if (fs.existsSync(soulPath)) {
        const parsed: unknown = JSON.parse(fs.readFileSync(soulPath, "utf-8"));
        if (isPlainObject(parsed)) soulState = parsed;
      }
    } catch {
      soulState = null;
    }

    const allSessions = multiStreamEngine.listSessions(40);
    const graph = buildMemoryGraph({
      store,
      tieredMemory,
      sessions: allSessions,
      soulState,
    });

    res.json({
      memory: memSnap,
      graph,
      blueGreen: blueGreen.getStatus(),
      router: routerSnap,
      providers: {
        geminiConfigured: setupSnap.geminiConfigured,
        customModelUrl: setupSnap.customModelUrl,
        librarianModel: setupSnap.librarianModel,
        keyStatus: setupSnap.keyStatus,
        discoveredModels: setupSnap.discoveredModels,
      },
      sessions: allSessions.slice(0, 20),
      folios: folios.map((f) => ({
        id: f.id,
        title: f.title,
        kind: f.status || "folio",
        updated_at: `${f.day} ${f.time}`.trim(),
      })),
      letters: {
        total: allLetters.length,
        unread: allLetters.filter((l) => l.status === "unread").length,
        inbox: allLetters.filter((l) => l.status !== "archived").length,
        archived: allLetters.filter((l) => l.status === "archived").length,
      },
      soulState,
      recentActivities: Array.from(store.activity.values()).flat().slice(-30).reverse(),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load journal atlas"));
  }
});

// Interactive D3 Memory Network claim actions (pin toggle + status/metadata updates)
export const ALLOWED_CLAIM_STATUSES = new Set(["active", "candidate", "needs_review", "superseded", "retracted"]);

app.post("/api/memory/claims/:id/pin", (req, res) => {
  const id = safeString(req.params.id).trim();
  if (!id) {
    sendJsonError(res, 400, "claim id required");
    return;
  }
  try {
    const updated = tieredMemory.toggleClaimPin(id);
    if (!updated) {
      sendJsonError(res, 404, `Claim not found: ${id}`);
      return;
    }
    res.json({ ok: true, claim: updated });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to toggle claim pin"));
  }
});

app.patch("/api/memory/claims/:id", (req, res) => {
  const id = safeString(req.params.id).trim();
  if (!id) {
    sendJsonError(res, 400, "claim id required");
    return;
  }
  const data = getBodyObject(req);
  const statusRaw = data.status !== undefined ? safeString(data.status).trim() : undefined;
  if (statusRaw !== undefined && !ALLOWED_CLAIM_STATUSES.has(statusRaw)) {
    sendJsonError(res, 400, `Invalid claim status. Expected one of: ${Array.from(ALLOWED_CLAIM_STATUSES).join(", ")}`);
    return;
  }
  if (data.content !== undefined && typeof data.content !== "string") {
    sendJsonError(res, 400, "content must be a string");
    return;
  }
  try {
    const updated = tieredMemory.updateClaim(id, {
      status: statusRaw as "active" | "candidate" | "needs_review" | "superseded" | "retracted" | undefined,
      content: typeof data.content === "string" ? data.content : undefined,
      claimKey: typeof data.claimKey === "string" ? data.claimKey : undefined,
      kind: typeof data.kind === "string" ? data.kind : undefined,
    });
    if (!updated) {
      sendJsonError(res, 404, `Claim not found: ${id}`);
      return;
    }
    res.json({ ok: true, claim: updated });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to update claim"));
  }
});


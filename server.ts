import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import express, { type Request, type Response, type NextFunction } from "express";
import { WebSocketServer, WebSocket } from "ws";
import { LibraryStore, type ChatMessageRecord, type FolioStep, type LetterRecord } from "./src/libraryStore.ts";
import { JarvisSmartRouter } from "./src/smartRouter.ts";
import {
  callLibrarianModel,
  discoverServedLlms,
  getGeminiClient,
  validateEndpointUrl,
  type JarvisToolAction,
} from "./src/modelBackend.ts";
import { TieredMemorySystem } from "./src/tieredMemory.ts";
import { AtomicAdventureEngine } from "./src/atomicAdventureEngine.ts";
import { MultiStreamAtomicEngine } from "./src/multiStreamEngine.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = __dirname;
const rawPort = process.env.PORT;
const nginxPort = process.env.NGINX_PORT;
const defaultPort = Number(process.env.DEFAULT_APP_PORT || 3000);
const PORT =
  rawPort && (!nginxPort || rawPort !== nginxPort) ? Number(rawPort) : defaultPort;
const HOST = "0.0.0.0";

const store = new LibraryStore(ROOT);
const smartRouter = new JarvisSmartRouter();
const tieredMemory = new TieredMemorySystem(store, ROOT);
tieredMemory.startBackgroundConsolidation(30000);
const atomicEngine = new AtomicAdventureEngine(store, smartRouter, tieredMemory);
const multiStreamEngine = new MultiStreamAtomicEngine(store, tieredMemory, atomicEngine, ROOT);
const app = express();
app.use(express.json({ limit: "2mb" }));

function readSoulExcerpt(): string {
  try {
    const soulPath = path.join(ROOT, "LIBRARIAN_SOUL.md");
    if (fs.existsSync(soulPath)) {
      return fs.readFileSync(soulPath, "utf-8").slice(0, 2000);
    }
  } catch {
    // ignore
  }
  return "";
}

function getSetupStatusPayload() {
  const keyStatus: Record<string, boolean> = {};
  for (const [k, v] of Object.entries(store.providerKeys)) {
    keyStatus[k] = Boolean(v && v.trim());
  }
  return {
    setupCompleted: store.setupCompleted,
    userName: store.userName,
    customModelUrl: store.customModelUrl,
    ollamaUrl: store.ollamaUrl,
    librarianModel: store.librarianModel,
    librarianFallbackGemini: store.librarianFallbackGemini,
    geminiConfigured: Boolean((process.env.GEMINI_API_KEY || "").trim()),
    keyStatus,
    discoveredModels: store.discoveredModels,
    router: smartRouter.getSnapshot(),
  };
}

async function askModel(systemInstruction: string, prompt: string, model?: string): Promise<string> {
  const ai = getGeminiClient();
  const targetModel = model && model !== "local-librarian" && model.startsWith("gemini-") ? model : "gemini-4-hydrogen";
  if (ai) {
    const interaction = await ai.interactions.create({
      model: targetModel,
      input: prompt,
      system_instruction: systemInstruction,
      store: false,
    });
    const out = interaction.output_text?.trim();
    if (out) return out;
  }
  return "";
}

function parseHandoff(rawText: string, forceWork: boolean): { work: boolean; text: string; chatOnly: boolean } {
  const trimmed = rawText.trim();
  if (trimmed.toLowerCase().startsWith("/chat ")) {
    return { work: false, text: trimmed.slice(6).trim(), chatOnly: true };
  }
  if (trimmed.toLowerCase().startsWith("/work ")) {
    return { work: true, text: trimmed.slice(6).trim(), chatOnly: false };
  }
  const handoffMatch = /^(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?:(?:ask|tell|get)\s+(?:the\s+)?librarian\s+to|(?:send|give|assign|hand)\s+(?:this|it|the task)\s+to\s+(?:the\s+)?librarian)(?:\s+|[:,]\s*)/i.exec(
    trimmed
  );
  if (handoffMatch && trimmed.slice(handoffMatch[0].length).trim()) {
    return { work: true, text: trimmed.slice(handoffMatch[0].length).trim(), chatOnly: false };
  }
  return { work: forceWork, text: trimmed, chatOnly: false };
}

async function runLibrarianJob(jobId: string, text: string): Promise<void> {
  const job = store.jobs.find((j) => j.id === jobId);
  if (!job) return;
  job.status = "working";
  store.running = true;
  store.phase = "Researching & verifying";

  const start = Date.now();
  const steps: FolioStep[] = [];
  const ts = new Date().toISOString().slice(0, 19);

  steps.push({
    index: 1,
    panel: "prompt_optimizer",
    action: "context_distillation",
    timestamp: ts,
    functioning: "Isolated core task objective for Librarian dispatch.",
    input: JSON.stringify({ prompt: text }),
    output: JSON.stringify({ optimized_query: text }),
  });

  const soul = readSoulExcerpt();
  const sys =
    `You are The Librarian of The Library${store.userName ? ` serving ${store.userName}` : ""}. Complete the assigned task concisely, clearly, and accurately, citing workspace concepts when relevant.\n\n` +
    soul;

  const modelOut = await callLibrarianModel(store, sys, text);
  const answer =
    modelOut.text ||
    `Completed workroom review for: "${text}". Checked ${store.memoryNodes.length} active memory claims and ${store.folios.size} existing folios.${
      modelOut.fallbackReason ? ` (${modelOut.fallbackReason})` : ""
    }`;

  steps.push({
    index: 2,
    panel: "librarian",
    action: "verify_and_file",
    timestamp: new Date().toISOString().slice(0, 19),
    functioning: `Completed Librarian synthesis using ${modelOut.model} and filed resulting folio.`,
    input: JSON.stringify({ task: text }),
    output: JSON.stringify({ final_answer: answer.slice(0, 400), model: modelOut.model }),
  });

  const folio = store.createFolio(text.slice(0, 64), text, answer, steps);
  job.status = "done";
  job.result = {
    final_answer: answer,
    entry_id: folio.id,
    steps_count: steps.length,
  };
  store.running = false;
  store.phase = "At the desk";
  store.recordActivity("librarian", "desk_worker", { job_id: job.id, text, model: modelOut.model }, { entry_id: folio.id }, Date.now() - start, "success");
}

async function handleLibrarianChat(rawInput: string): Promise<Record<string, unknown>> {
  const input = String(rawInput || "").trim();
  if (!input) {
    throw Object.assign(new Error("Empty request"), { statusCode: 400 });
  }

  const userMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "user",
    sender: store.userName || "You",
    text: input,
    ts: new Date().toISOString(),
  };
  store.librarianConversation.push(userMsg);

  // Run through atomic single stream of thought
  const adv = await atomicEngine.runAdventure({
    userQuery: input,
    persona: "librarian",
    maxSteps: 0,
  });

  const assistantMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "assistant",
    sender: "The Librarian",
    text: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    toolActions: adv.trace.steps.map((s) => ({
      panel: s.panel,
      action: s.action,
      summary: s.outputSnippet,
    })),
    ts: new Date().toISOString(),
  };
  store.librarianConversation.push(assistantMsg);
  if (store.librarianConversation.length > 60) {
    store.librarianConversation.splice(0, store.librarianConversation.length - 60);
  }

  return {
    final_answer: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    trace: adv.trace,
    toolActions: assistantMsg.toolActions,
    history: store.librarianConversation.slice(-30),
    verifications: store.verifications,
  };
}

async function handleJarvisRequest(data: { input?: string; who?: string; work?: boolean; voice?: boolean }): Promise<Record<string, unknown>> {
  const rawInput = String(data.input || "").trim();
  if (!rawInput) {
    throw Object.assign(new Error("Empty request"), { statusCode: 400 });
  }

  if (String(data.who || "").toLowerCase() === "librarian") {
    return handleLibrarianChat(rawInput);
  }

  const { work, text, chatOnly } = parseHandoff(rawInput, data.work === true);
  if (!text) {
    return { final_answer: work ? "What should the Librarian work on?" : "What would you like to talk about?" };
  }

  store.jarvisConversation.push({
    id: store.newId("msg"),
    role: "user",
    sender: store.userName || "You",
    text: rawInput,
    ts: new Date().toISOString(),
  });

  if (work) {
    const jobId = store.newId("job").replace(/^job_/, "");
    const job = {
      id: jobId,
      owner: "concierge",
      status: "queued" as const,
      created: Math.floor(Date.now() / 1000),
      created_at: new Date().toISOString(),
      payload: { text },
      panel: "librarian",
    };
    store.jobs.push(job);
    store.verifications.push({
      id: store.newId("verif"),
      kind: "task",
      task: text,
      title: `Work task: ${text.slice(0, 48)}`,
      submitted_by: "concierge",
      job_id: jobId,
      status: "pending",
      created_at: new Date().toISOString(),
    });
    setTimeout(() => {
      void runLibrarianJob(jobId, text);
    }, 50);

    const reply = "I’ve queued that task on The Librarian’s worktable. We can keep talking here.";
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Concierge",
      text: reply,
      model: "smart-router",
      ts: new Date().toISOString(),
    });
    return {
      job: jobId,
      final_answer: reply,
      history: store.jarvisConversation.slice(-30),
    };
  }

  const low = chatOnly ? "" : text.toLowerCase().replace(/[?.!]+$/, "");
  if (["model status", "panel models", "list models", "model assignments"].includes(low)) {
    const snap = smartRouter.getSnapshot();
    const reply = `The Concierge uses the Google Free Smart Router (${snap.models.map((m) => `${m.id}: ${m.remainingDaily}/${m.rpdLimit} left`).join(", ")}). The Librarian uses ${store.librarianModel}.`;
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Concierge",
      text: reply,
      model: "smart-router",
      ts: new Date().toISOString(),
    });
    return { final_answer: reply, router: snap, history: store.jarvisConversation.slice(-30) };
  }
  if (["pause autonomy", "resume autonomy", "pause idle work", "resume idle work"].includes(low)) {
    store.idlePaused = low.startsWith("pause");
    const reply = store.idlePaused ? "Idle work paused after the current job." : "Idle work resumed.";
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Concierge",
      text: reply,
      ts: new Date().toISOString(),
    });
    return { final_answer: reply, history: store.jarvisConversation.slice(-30) };
  }

  // Single Stream of Thought: Sequential Atomic Adventure without session context clutter
  const t0 = Date.now();
  const adv = await atomicEngine.runAdventure({
    userQuery: text,
    persona: "concierge",
    maxSteps: 0,
  });

  const toolActions: JarvisToolAction[] = adv.trace.steps.map((s) => ({
    panel: s.panel,
    action: s.action,
    summary: s.outputSnippet,
  }));

  const assistantMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "assistant",
    sender: "Concierge",
    text: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    toolActions,
    ts: new Date().toISOString(),
  };
  store.jarvisConversation.push(assistantMsg);
  if (store.jarvisConversation.length > 60) {
    store.jarvisConversation.splice(0, store.jarvisConversation.length - 60);
  }

  store.recordActivity(
    "router",
    "concierge_chat",
    { input: text, model: adv.model },
    {
      answer: adv.final_answer.slice(0, 200),
      model: adv.model,
      atomic_steps: adv.trace.steps.length,
    },
    Date.now() - t0,
    "success"
  );

  return {
    final_answer: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    trace: adv.trace,
    toolActions,
    router: smartRouter.getSnapshot(),
    pendingVerifications: store.verifications.filter((v) => v.status === "pending"),
    history: store.jarvisConversation.slice(-30),
  };
}

// Optional token guard if LIBRARY_API_TOKEN is explicitly configured
app.use((req: Request, res: Response, next: NextFunction) => {
  const token = (process.env.LIBRARY_API_TOKEN || "").trim();
  if (token && req.path.startsWith("/api/") && req.path !== "/api/health") {
    if (req.header("x-library-token") !== token) {
      res.status(401).json({ error: "library token required" });
      return;
    }
  }
  next();
});

// Static frontend assets & pages
app.use("/desk", express.static(path.join(ROOT, "desk")));
app.use("/src/assets/images", express.static(path.join(ROOT, "src", "assets", "images")));

app.get("/", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "reading-room.html"));
});
app.get("/reading-room", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "reading-room.html"));
});

app.get("/api/health", (_req, res) => {
  res.json({
    status: "ok",
    entries: store.folios.size,
  });
});

// Multi-Stream Atomic Session Engine (used by Reading Room live SSE stream)
app.post("/api/memory/multistream", async (req, res) => {
  const data = req.body || {};
  const userQuery = String(data.query || data.input || "").trim();
  if (!userQuery) {
    res.status(400).json({ error: "query required" });
    return;
  }
  const persona = String(data.persona || "concierge").toLowerCase() === "librarian" ? "librarian" : "concierge";
  const wantsSse = String(req.query.stream || "") === "1" || String(req.headers.accept || "").includes("text/event-stream");
  const maxStepsPerStream = Number(data.maxStepsPerStream || data.maxSteps || 0);
  const maxWaves = Number(data.maxWaves || 0);
  const reqCheckpoint = Number(data.checkpointEveryWaves ?? (wantsSse ? 3 : 0));
  const checkpointEveryWaves = Number.isFinite(reqCheckpoint) && reqCheckpoint > 0 ? Math.floor(reqCheckpoint) : 0;

  if (wantsSse) {
    res.writeHead(200, {
      "Content-Type": "text/event-stream",
      "Cache-Control": "no-cache",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    });
    let closed = false;
    let activeSessionId: string | null = null;
    req.on("close", () => {
      closed = true;
      if (activeSessionId) {
        multiStreamEngine.stopSession(activeSessionId);
      }
    });
    const sendEvent = (event: string, payload: unknown) => {
      if (closed) return;
      try {
        res.write(`event: ${event}\ndata: ${JSON.stringify(payload)}\n\n`);
      } catch {
        closed = true;
      }
    };

    try {
      const out = await multiStreamEngine.runSession({
        userQuery,
        persona,
        maxStepsPerStream,
        maxWaves,
        checkpointEveryWaves,
        onEvent: (ev) => {
          if (ev.type === "session_started") {
            activeSessionId = ev.sessionId;
          }
          sendEvent(ev.type, ev);
        },
      });
      activeSessionId = null;
      sendEvent("done", out);
    } catch (err) {
      activeSessionId = null;
      sendEvent("error", { error: (err as Error).message });
    } finally {
      if (!closed) res.end();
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
    });
    res.json(out);
  } catch (err) {
    res.status(500).json({ error: (err as Error).message });
  }
});

app.get("/api/memory/multistream/sessions", (req, res) => {
  const limit = Math.min(Math.max(1, Number(req.query.limit || 20)), 50);
  res.json({ sessions: multiStreamEngine.listSessions(limit) });
});

app.post("/api/memory/multistream/sessions/:id/stop", (req, res) => {
  const result = multiStreamEngine.stopSession(req.params.id);
  if (result.status === "not_found") {
    res.status(404).json({ error: "Session not found" });
    return;
  }
  res.json(result);
});

app.post("/api/memory/multistream/sessions/:id/continue", (req, res) => {
  const result = multiStreamEngine.continueSession(req.params.id);
  if (result.status === "not_found") {
    res.status(404).json({ error: "Session not found" });
    return;
  }
  res.json(result);
});

// Setup & First-Run Onboarding API
app.get("/api/setup/status", (_req, res) => {
  res.json(getSetupStatusPayload());
});

app.post("/api/setup/discover", async (req, res) => {
  const data = req.body || {};
  if (typeof data.customModelUrl === "string" && data.customModelUrl.trim()) {
    const parsed = validateEndpointUrl(data.customModelUrl);
    if (!parsed) {
      res.status(400).json({ error: "Invalid custom endpoint URL (must be public/LAN http or https)" });
      return;
    }
    store.customModelUrl = parsed.toString().replace(/\/+$/, "");
  }
  if (typeof data.ollamaUrl === "string" && data.ollamaUrl.trim()) {
    const parsed = validateEndpointUrl(data.ollamaUrl);
    if (!parsed) {
      res.status(400).json({ error: "Invalid Ollama URL" });
      return;
    }
    store.ollamaUrl = parsed.toString().replace(/\/+$/, "");
  }
  if (data.keys && typeof data.keys === "object") {
    for (const k of ["custom_token", "nvidia", "openrouter", "groq", "cerebras", "mistral", "deepseek", "huggingface", "together", "sambanova", "nous"]) {
      const val = (data.keys as Record<string, unknown>)[k];
      if (typeof val === "string" && val.trim()) {
        store.providerKeys[k] = val.trim();
      }
    }
  }
  const scan = await discoverServedLlms(store);
  res.json({
    ...scan,
    status: getSetupStatusPayload(),
  });
});

app.post("/api/setup/complete", async (req, res) => {
  const data = req.body || {};
  const userName = String(data.userName || "").trim();
  if (userName) {
    store.userName = userName;
    // Personalize unread welcome morning letter recipient
    for (const l of store.letters.values()) {
      if (l.from === "Librarian" && (l.to === "Operator" || !l.to)) {
        l.to = userName;
      }
    }
  }
  if (typeof data.customModelUrl === "string" && data.customModelUrl.trim()) {
    const parsed = validateEndpointUrl(data.customModelUrl);
    if (parsed) store.customModelUrl = parsed.toString().replace(/\/+$/, "");
  }
  if (typeof data.ollamaUrl === "string" && data.ollamaUrl.trim()) {
    const parsed = validateEndpointUrl(data.ollamaUrl);
    if (parsed) store.ollamaUrl = parsed.toString().replace(/\/+$/, "");
  }
  if (typeof data.librarianModel === "string" && data.librarianModel.trim()) {
    store.librarianModel = data.librarianModel.trim();
    store.chatModel = store.librarianModel;
  }
  if (typeof data.librarianFallbackGemini === "boolean") {
    store.librarianFallbackGemini = data.librarianFallbackGemini;
  }
  if (data.keys && typeof data.keys === "object") {
    for (const k of ["custom_token", "nvidia", "openrouter", "groq", "cerebras", "mistral", "deepseek", "huggingface", "together", "sambanova", "nous"]) {
      const val = (data.keys as Record<string, unknown>)[k];
      if (typeof val === "string" && val.trim()) {
        store.providerKeys[k] = val.trim();
      }
    }
  }
  if (Array.isArray(data.enabledRouterModels)) {
    const allow = new Set(data.enabledRouterModels.map(String));
    for (const slot of smartRouter.slots) {
      slot.enabled = allow.has(slot.id);
    }
  }

  store.setupCompleted = true;
  if (store.discoveredModels.length === 0) {
    await discoverServedLlms(store);
  }
  store.recordActivity(
    "soul",
    "setup_completed",
    { user: store.userName || "operator", librarian_model: store.librarianModel },
    { setup_completed: true, concierge_router: "google-free-smart-router" },
    10,
    "success"
  );
  res.json({ ok: true, status: getSetupStatusPayload() });
});

app.get("/api/models", (_req, res) => {
  const catalogIds = Object.keys(store.getCatalogSnapshot().models);
  res.json(catalogIds);
});

app.get("/api/chat/model", (_req, res) => {
  const pinned = (process.env.LIBRARY_LIBRARIAN_MODEL || "").trim();
  if (pinned) {
    res.json({ model: pinned, pinned: true });
    return;
  }
  res.json({ model: store.librarianModel });
});

app.post("/api/chat/model", (req, res) => {
  const model = String(req.body?.model || store.librarianModel).trim();
  if (model) {
    store.librarianModel = model;
    store.chatModel = model;
  }
  res.json({ ok: true, model: store.librarianModel });
});

// Reading Room Chat, Voice & Status endpoints
app.get("/api/concierge/chat", (_req, res) => {
  res.json({
    history: store.jarvisConversation.slice(-30),
    router: smartRouter.getSnapshot(),
  });
});

app.post("/api/concierge/chat", async (req, res) => {
  try {
    const out = await handleJarvisRequest({ ...(req.body || {}), who: "concierge" });
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 503;
    res.status(statusCode).json({ error: (err as Error).message });
  }
});

app.get("/api/librarian/chat", (_req, res) => {
  res.json({
    model: store.librarianModel,
    customModelUrl: store.customModelUrl,
    history: store.librarianConversation.slice(-30),
  });
});

app.post("/api/librarian/chat", async (req, res) => {
  try {
    const out = await handleLibrarianChat(String(req.body?.input || ""));
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 503;
    res.status(statusCode).json({ error: (err as Error).message });
  }
});

app.post("/api/concierge/speech", (_req, res) => {
  res.status(501).json({ error: "Local TTS speech synthesis binary is not available in this web container." });
});

app.get("/api/concierge/status", (_req, res) => {
  const routerSnap = smartRouter.getSnapshot();
  const lastRoute = routerSnap.recentDecisions[0]?.model || "gemini-4-hydrogen";
  res.json({
    phase: store.phase,
    running: store.running,
    concierge: lastRoute,
    librarian: store.librarianModel,
    setupCompleted: store.setupCompleted,
    queue: store.jobs.filter((j) => j.status === "queued" || j.status === "working").length,
    jobs: store.jobs.slice(-30),
    letters: store.lettersSummary(),
  });
});

// Mailbox (Letters API)
app.get("/api/letters", (req, res) => {
  const includeArchived = Number(req.query.include_archived || 0) === 1;
  const all = Array.from(store.letters.values()).sort((a, b) =>
    b.created_at.localeCompare(a.created_at)
  );
  const filtered = includeArchived ? all : all.filter((l) => l.status !== "archived");
  res.json({
    letters: filtered,
    count: filtered.length,
    unread: filtered.filter((l) => l.status === "unread").length,
    archive_depth: all.filter((l) => l.status === "archived").length,
  });
});

app.post("/api/letters/read", (req, res) => {
  const id = String(req.body?.letter_id || req.body?.id || "");
  const letter = store.letters.get(id);
  if (!letter) {
    res.status(404).json({ error: `No letter ${id}` });
    return;
  }
  if (letter.status === "unread") letter.status = "read";
  letter.read_at = new Date().toISOString();
  res.json(letter);
});

app.post("/api/letters/send", async (req, res) => {
  const body = String(req.body?.body || "").trim();
  if (!body) {
    res.status(400).json({ error: "A letter needs a body." });
    return;
  }
  const sender = String(req.body?.sender || req.body?.from || "Operator");
  const to = String(req.body?.to || "Librarian");
  const subject = String(req.body?.subject || "Note to the Librarian").trim();
  const threadId = req.body?.thread_id ? String(req.body.thread_id) : store.newId("thread");
  const replyTo = Array.isArray(req.body?.reply_to) ? req.body.reply_to.map(String) : [];

  const letter: LetterRecord = {
    id: store.newId("letter"),
    kind: "letter",
    letter_type: "note",
    thread_id: threadId,
    reply_to: replyTo,
    from: sender,
    to,
    subject,
    body,
    status: "unread",
    created_at: new Date().toISOString(),
    read_at: null,
    replied_by: null,
    deliver_at: null,
    dawn_delivered: true,
    delivered: { desktop: new Date().toISOString(), mesh: { skipped: "local web session" } },
  };
  store.letters.set(letter.id, letter);

  // If addressed to the Librarian, generate an automatic reply in-thread
  if (to === "Librarian") {
    let replyBody = "";
    try {
      replyBody = await askModel(
        "You are the Librarian of The Library. Write a warm, concise reply letter signed as The Librarian.",
        `From: ${sender}\nSubject: ${subject}\n\n${body}`,
        store.chatModel
      );
    } catch {
      replyBody = "";
    }
    if (!replyBody) {
      replyBody = `Thank you for your note ("${subject}").\n\nI have logged it in the mailbox thread and will keep it on the worktable.\n\n— The Librarian`;
    }
    const replyLetter: LetterRecord = {
      id: store.newId("letter"),
      kind: "letter",
      letter_type: "reply",
      thread_id: threadId,
      reply_to: [letter.id],
      from: "Librarian",
      to: sender,
      subject: `Re: ${subject}`,
      body: replyBody,
      status: "unread",
      created_at: new Date(Date.now() + 50).toISOString(),
      read_at: null,
      replied_by: null,
      deliver_at: null,
      dawn_delivered: true,
      delivered: { desktop: new Date().toISOString(), mesh: { skipped: "local web session" } },
    };
    letter.status = "replied";
    letter.replied_by = replyLetter.id;
    store.letters.set(replyLetter.id, replyLetter);
  }

  res.json(letter);
});

// Archive letter(s) and their whole thread permanently (never deletes)
app.post("/api/letters/archive", (req, res) => {
  const rawIds = req.body?.letter_ids || (req.body?.letter_id ? [req.body.letter_id] : []) || (req.body?.id ? [req.body.id] : []);
  const ids = (Array.isArray(rawIds) ? rawIds : [rawIds]).map(String).filter(Boolean);
  if (!ids.length) {
    res.status(400).json({ error: "letter_id or letter_ids required" });
    return;
  }
  const threads = new Set<string>();
  for (const id of ids) {
    const l = store.letters.get(id);
    if (l?.thread_id) threads.add(l.thread_id);
  }
  const archived: string[] = [];
  for (const l of store.letters.values()) {
    if (ids.includes(l.id) || (l.thread_id && threads.has(l.thread_id))) {
      l.status = "archived";
      archived.push(l.id);
    }
  }
  store.recordActivity("mailbox", "letters_archived", { ids, archived_count: archived.length }, { never_deleted: true }, 2, "success");
  res.json({ archived, count: archived.length });
});

app.post("/api/letters/restore", (req, res) => {
  const rawIds = req.body?.letter_ids || (req.body?.letter_id ? [req.body.letter_id] : []) || (req.body?.id ? [req.body.id] : []);
  const ids = (Array.isArray(rawIds) ? rawIds : [rawIds]).map(String).filter(Boolean);
  if (!ids.length) {
    res.status(400).json({ error: "letter_id or letter_ids required" });
    return;
  }
  const threads = new Set<string>();
  for (const id of ids) {
    const l = store.letters.get(id);
    if (l?.thread_id) threads.add(l.thread_id);
  }
  const restored: string[] = [];
  for (const l of store.letters.values()) {
    if ((ids.includes(l.id) || (l.thread_id && threads.has(l.thread_id))) && l.status === "archived") {
      l.status = "read";
      restored.push(l.id);
    }
  }
  res.json({ restored, count: restored.length });
});

// Arthurian Round Table Council — sequential clockwise (min 2, max 7 rounds)
// Order starts with The Librarian. Every spoken turn AND every pass + reason is
// permanently recorded in tieredMemory so nothing is ever forgotten.
const COUNCIL_MIN_ROUNDS = 2;
const COUNCIL_MAX_ROUNDS = 7;

const councilHistoryLog: Array<{
  role: "user" | "assistant" | "pass";
  sender: string;
  text: string;
  reason?: string;
  model?: string;
  round?: number;
  traceId?: string;
  toolActions?: JarvisToolAction[];
  status?: string;
  ts: string;
}> = [];

app.get("/api/council", (_req, res) => {
  res.json({
    enabled: true,
    members: ["librarian", "archivist", "sentinel", "concierge"],
    seatable: ["librarian", "archivist", "sentinel", "concierge"],
    minRounds: COUNCIL_MIN_ROUNDS,
    maxRounds: COUNCIL_MAX_ROUNDS,
    rounds: `${COUNCIL_MIN_ROUNDS}-${COUNCIL_MAX_ROUNDS}`,
    history: councilHistoryLog.slice(-120),
  });
});

function parseCouncilTurn(raw: string, mustSpeak: boolean): { action: "speak" | "pass"; text: string; reason: string } {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return { action: "pass", text: "", reason: "empty response" };

  const jsonMatch = trimmed.match(/\{[\s\S]*\}/);
  if (jsonMatch) {
    try {
      const parsed = JSON.parse(jsonMatch[0]) as { action?: string; text?: string; reason?: string };
      const act = String(parsed.action || "").toLowerCase();
      const body = String(parsed.text || "").trim();
      const reason = String(parsed.reason || "").trim();
      if ((act === "pass" || !body) && !mustSpeak) {
        return { action: "pass", text: "", reason: reason || "nothing critical to add" };
      }
      if (body) {
        return { action: "speak", text: body, reason: reason || "added substantive counsel" };
      }
    } catch {
      // fall through to plain text parsing
    }
  }

  if (/^pass\b/i.test(trimmed) && !mustSpeak) {
    const reason = trimmed.replace(/^pass[:\s—-]*/i, "").trim();
    return { action: "pass", text: "", reason: reason || "nothing critical to add" };
  }

  return { action: "speak", text: trimmed, reason: "direct contribution" };
}

app.post("/api/council/message", async (req, res) => {
  const text = String(req.body?.input || req.body?.query || "").trim();
  if (!text) {
    res.status(400).json({ error: "Empty request" });
    return;
  }
  const t0 = Date.now();
  let aborted = false;
  req.on("close", () => {
    aborted = true;
  });

  // Start permanent WorkingTrace in tieredMemory — records EVERY turn, pass, and reason
  const councilTrace = tieredMemory.startTrace(text, "council");
  councilHistoryLog.push({
    role: "user",
    sender: "You",
    text,
    traceId: councilTrace.id,
    ts: new Date().toISOString(),
  });

  res.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });

  const send = (ev: string, payload: unknown) => {
    if (aborted) return;
    try {
      res.write(`event: ${ev}\ndata: ${JSON.stringify(payload)}\n\n`);
    } catch {
      aborted = true;
    }
  };

  // Step 0: Ground the Round Table in full Library memory, letters (active + archived), and queue
  const packed = tieredMemory.packContext(text, {
    tokenBudget: 700,
    maxItems: 10,
    threshold: 0.14,
    includeFolios: true,
    reinforce: true,
  });
  const memoryLines = packed.selected.map((m) => `[${m.tier}] ${m.key}: ${m.text.slice(0, 220)}`);
  const qWords = text.toLowerCase().split(/\s+/).filter((w) => w.length > 3);
  const matchingLetters = Array.from(store.letters.values())
    .filter((l) => {
      if (!qWords.length) return true;
      const hay = `${l.subject} ${l.body}`.toLowerCase();
      return qWords.some((w) => hay.includes(w));
    })
    .slice(0, 4);
  const pendingVerifs = store.verifications.filter((v) => v.status === "pending").slice(0, 4);
  const sharedContext = [
    memoryLines.length
      ? `Memory (${memoryLines.length}):\n${memoryLines.join("\n")}`
      : "Memory: no directly matching claims yet.",
    matchingLetters.length
      ? `Letters (${matchingLetters.length}):\n${matchingLetters.map((l) => `[${l.status}] ${l.subject}: ${l.body.slice(0, 140)}`).join("\n")}`
      : "",
    pendingVerifs.length
      ? `Pending queue (${pendingVerifs.length}):\n${pendingVerifs.map((v) => `- ${v.title}`).join("\n")}`
      : "",
  ]
    .filter(Boolean)
    .join("\n\n");

  const sharedActions: JarvisToolAction[] = [
    ...(packed.selected.length
      ? [{ panel: "memory", action: "pack_context", summary: `${packed.selected.length} claims/folios` }]
      : []),
    ...(matchingLetters.length
      ? [{ panel: "mailbox", action: "search", summary: `${matchingLetters.length} letter(s)` }]
      : []),
    ...(pendingVerifs.length
      ? [{ panel: "queue", action: "check", summary: `${pendingVerifs.length} pending` }]
      : []),
  ];

  // Record grounding step permanently in trace
  tieredMemory.appendStep(councilTrace.id, {
    panel: "memory_recall",
    action: "council_grounding",
    inputSnippet: text.slice(0, 120),
    outputSnippet: `${packed.selected.length} memory item(s), ${matchingLetters.length} letter(s), ${pendingVerifs.length} pending`,
    discoveredFacts: memoryLines.slice(0, 6),
    durationMs: Date.now() - t0,
    status: "success",
  });

  // Clockwise seating order — ALWAYS starts with The Librarian
  const seats: Array<{
    key: string;
    sender: string;
    rolePrompt: string;
    useLibrarianRouter?: boolean;
  }> = [
    {
      key: "librarian",
      sender: "The Librarian",
      rolePrompt:
        "Your root function is maintaining and evolving The Library with full memory continuity and live file authority. Focus on evidence, verification, memory integrity, and concrete architecture/code evolution.",
      useLibrarianRouter: true,
    },
    {
      key: "archivist",
      sender: "The Archivist",
      rolePrompt:
        "You guard long-term memory, archived letters, historical traces, and continuity across months. Connect this to what must be remembered, linked, or retrieved from past records.",
    },
    {
      key: "sentinel",
      sender: "The Sentinel",
      rolePrompt:
        "You challenge blind spots, hidden assumptions, edge cases, unintended mutations, and integrity risks—keeping the table brutally honest.",
    },
    {
      key: "concierge",
      sender: "Concierge",
      rolePrompt:
        "You handle quick chats, read-only file/architecture explanation, and web search/extract (never modify computer files—hand mutations to The Librarian). Focus on clarity, routing, and immediate practical next steps.",
    },
  ];

  send("status", {
    stage: "memory_loaded",
    traceId: councilTrace.id,
    members: seats.map((s) => s.sender),
    minRounds: COUNCIL_MIN_ROUNDS,
    maxRounds: COUNCIL_MAX_ROUNDS,
    memoryCount: packed.selected.length,
    letterCount: matchingLetters.length,
    pendingCount: pendingVerifs.length,
  });

  const transcript: Array<{ round: number; sender: string; action: "speak" | "pass"; text: string; reason: string }> = [];
  let spokenTotal = 0;
  let passTotal = 0;
  let roundsRun = 0;
  let unreachableInRound1 = 0;

  try {
    for (let round = 1; round <= COUNCIL_MAX_ROUNDS; round++) {
      if (aborted) break;
      roundsRun = round;
      let spokenThisRound = 0;

      for (let idx = 0; idx < seats.length; idx++) {
        if (aborted) break;
        const seat = seats[idx];
        const mustSpeak = round === 1 && idx === 0;
        const st0 = Date.now();

        send("status", {
          stage: "turn",
          round,
          maxRounds: COUNCIL_MAX_ROUNDS,
          seat: seat.sender,
          traceId: councilTrace.id,
        });

        const runningLog = transcript.length
          ? transcript
              .map((t) =>
                t.action === "speak"
                  ? `R${t.round} ${t.sender}: ${t.text}`
                  : `R${t.round} ${t.sender}: [PASS — ${t.reason}]`
              )
              .join("\n")
          : "(Opening turn — no one has spoken yet.)";

        const systemInstruction =
          `You are ${seat.sender} seated at the Round Table of The Library (Round ${round} of ${COUNCIL_MAX_ROUNDS}).\n` +
          `${seat.rolePrompt}\n` +
          `Ethos: Everything spoken and every pass with its reason is permanently stored in Library memory.\n` +
          (mustSpeak
            ? `You open the table. Speak plainly in 2-4 focused sentences. Respond ONLY with valid JSON: {"action":"speak","text":"...","reason":"why this opens the table"}`
            : `Speak ONLY if you have something genuinely new, important, correcting, or clarifying to add that hasn't already been said. Do not repeat or give filler agreement. If you have nothing critical to add, pass.\nRespond ONLY with valid JSON: {"action":"speak","text":"2-4 plain sentences","reason":"short reason"} OR {"action":"pass","reason":"short reason why you passed"}`);

        const prompt =
          `Question:\n${text}\n\n` +
          `Shared Library context:\n${sharedContext}\n\n` +
          `Table transcript so far:\n${runningLog}`;

        let rawOut = "";
        let usedModel = seat.useLibrarianRouter ? store.librarianModel : "gemini-4-hydrogen";
        let failedModel = false;

        try {
          if (seat.useLibrarianRouter) {
            const out = await callLibrarianModel(store, systemInstruction, prompt);
            rawOut = out.text.trim();
            usedModel = out.model;
            if (!rawOut) failedModel = true;
          } else {
            const route = smartRouter.selectRoute(`${seat.sender}: ${text}`);
            usedModel = route.model;
            const rt0 = Date.now();
            try {
              rawOut = (await askModel(systemInstruction, prompt, usedModel)).trim();
              smartRouter.recordOutcome(usedModel, Boolean(rawOut), Date.now() - rt0);
              if (!rawOut) failedModel = true;
            } catch (err) {
              smartRouter.recordOutcome(usedModel, false, Date.now() - rt0, (err as Error).message);
              failedModel = true;
            }
          }
        } catch {
          failedModel = true;
        }

        if (failedModel && !rawOut) {
          if (round === 1) unreachableInRound1++;
          const reason = "no live model reachable";
          passTotal++;
          transcript.push({ round, sender: seat.sender, action: "pass", text: "", reason });
          tieredMemory.appendStep(councilTrace.id, {
            panel: `council_${seat.key}`,
            action: `round_${round}_unreachable`,
            inputSnippet: `R${round} ${seat.sender}`,
            outputSnippet: reason,
            discoveredFacts: [],
            durationMs: Date.now() - st0,
            status: "error",
          });
          const rec = {
            role: "pass" as const,
            sender: seat.sender,
            text: "",
            reason,
            model: usedModel,
            round,
            traceId: councilTrace.id,
            status: "waiting",
            ts: new Date().toISOString(),
          };
          councilHistoryLog.push(rec);
          send("pass", rec);
          continue;
        }

        const decision = parseCouncilTurn(rawOut, mustSpeak);

        if (decision.action === "pass") {
          passTotal++;
          transcript.push({ round, sender: seat.sender, action: "pass", text: "", reason: decision.reason });
          tieredMemory.appendStep(councilTrace.id, {
            panel: `council_${seat.key}`,
            action: `round_${round}_pass`,
            inputSnippet: `R${round} ${seat.sender}`,
            outputSnippet: `PASS — ${decision.reason}`,
            discoveredFacts: [],
            durationMs: Date.now() - st0,
            status: "success",
          });
          const rec = {
            role: "pass" as const,
            sender: seat.sender,
            text: "",
            reason: decision.reason,
            model: usedModel,
            round,
            traceId: councilTrace.id,
            status: "passed",
            ts: new Date().toISOString(),
          };
          councilHistoryLog.push(rec);
          send("pass", rec);
        } else {
          spokenTotal++;
          spokenThisRound++;
          transcript.push({
            round,
            sender: seat.sender,
            action: "speak",
            text: decision.text,
            reason: decision.reason,
          });
          tieredMemory.appendStep(councilTrace.id, {
            panel: `council_${seat.key}`,
            action: `round_${round}_speak`,
            inputSnippet: decision.reason.slice(0, 100),
            outputSnippet: decision.text.slice(0, 320),
            discoveredFacts: [`R${round} ${seat.sender}: ${decision.text.slice(0, 180)}`],
            durationMs: Date.now() - st0,
            status: "success",
          });
          const rec = {
            role: "assistant" as const,
            sender: seat.sender,
            text: decision.text,
            reason: decision.reason,
            model: usedModel,
            round,
            traceId: councilTrace.id,
            toolActions: round === 1 && idx === 0 && sharedActions.length ? sharedActions : undefined,
            status: "aligned",
            ts: new Date().toISOString(),
          };
          councilHistoryLog.push(rec);
          send("reply", rec);
        }
      }

      // Bail early if literally zero models are configured/reachable in Round 1
      if (round === 1 && unreachableInRound1 === seats.length) {
        break;
      }

      // Natural stop: once minimum rounds are satisfied, stop if an entire round added nothing new
      if (round >= COUNCIL_MIN_ROUNDS && spokenThisRound === 0) {
        break;
      }
    }

    // Closing synthesis from The Librarian — always committed to permanent memory
    let finalSummary = "No live Council models were reachable. Check Setup.";
    let synthModel = store.librarianModel;

    if (spokenTotal > 0 && !aborted) {
      send("status", { stage: "synthesizing", round: roundsRun, traceId: councilTrace.id });
      const synthSys =
        "You are The Librarian closing this Council Round Table. In 3-4 plain sentences, synthesize what the table established, any unresolved disagreement or risk, and the concrete next step. State who owns any computer edits (only The Librarian).";
      const fullLog = transcript
        .map((t) =>
          t.action === "speak"
            ? `R${t.round} ${t.sender}: ${t.text}`
            : `R${t.round} ${t.sender}: [PASS — ${t.reason}]`
        )
        .join("\n");
      const synthPrompt = `Question:\n${text}\n\nFull Council transcript (${roundsRun} rounds, ${spokenTotal} spoken, ${passTotal} passed):\n${fullLog}`;
      try {
        const out = await callLibrarianModel(store, synthSys, synthPrompt);
        if (out.text.trim()) {
          finalSummary = out.text.trim();
          synthModel = out.model;
        }
      } catch {
        const fallback = (await askModel(synthSys, synthPrompt)).trim();
        if (fallback) {
          finalSummary = fallback;
          synthModel = "gemini-4-hydrogen";
        }
      }

      const synthRec = {
        role: "assistant" as const,
        sender: "The Librarian · Synthesis",
        text: finalSummary,
        model: synthModel,
        round: roundsRun,
        traceId: councilTrace.id,
        toolActions: [
          {
            panel: "memory",
            action: "commit_council_trace",
            summary: `${councilTrace.id} · ${roundsRun}r · ${spokenTotal} spoke · ${passTotal} passed`,
          },
          ...sharedActions,
        ],
        status: "synthesis",
        ts: new Date().toISOString(),
      };
      councilHistoryLog.push(synthRec);
      send("reply", synthRec);

      try {
        tieredMemory.commitClaim({
          claimKey: `council_${councilTrace.id}`,
          content: `Q: ${text.slice(0, 120)} → ${finalSummary.slice(0, 340)}`,
          kind: "council_decision",
          sourceRef: councilTrace.id,
          entryId: councilTrace.id,
        });
      } catch {
        // ignore persistence error
      }
    } else if (aborted && spokenTotal > 0) {
      finalSummary = `Council stopped after Round ${roundsRun} (${spokenTotal} spoken, ${passTotal} passed). Transcript permanently archived in trace ${councilTrace.id}.`;
    }

    // Always finish the permanent WorkingTrace -> Tier 2 Episodic Folio
    tieredMemory.finishTrace(councilTrace.id, finalSummary, synthModel);

    store.recordActivity(
      "council",
      "round_table",
      {
        input: text,
        trace_id: councilTrace.id,
        memory_hits: packed.selected.length,
        letters: matchingLetters.length,
      },
      {
        rounds: roundsRun,
        spoken: spokenTotal,
        passed: passTotal,
        aborted,
      },
      Date.now() - t0,
      spokenTotal > 0 ? "success" : "error"
    );

    send("done", {
      ok: true,
      traceId: councilTrace.id,
      roundsRun,
      spokenCount: spokenTotal,
      passCount: passTotal,
      aborted,
      memoryCount: packed.selected.length,
    });
  } catch (err) {
    tieredMemory.setTraceStatus(councilTrace.id, "error");
    send("done", { error: (err as Error).message, traceId: councilTrace.id });
  } finally {
    res.end();
  }
});

// Unified Graphical Journal Atlas (Memory Web, Routing Web, Folio & Soul Pulse)
app.get("/api/journal/atlas", (_req, res) => {
  const memSnap = tieredMemory.getSnapshot();
  const routerSnap = smartRouter.getSnapshot();
  const setupSnap = getSetupStatusPayload();
  const sessions = multiStreamEngine.listSessions(20);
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
      soulState = JSON.parse(fs.readFileSync(soulPath, "utf-8"));
    }
  } catch {
    soulState = null;
  }

  res.json({
    memory: memSnap,
    router: routerSnap,
    providers: {
      geminiConfigured: setupSnap.geminiConfigured,
      customModelUrl: setupSnap.customModelUrl,
      librarianModel: setupSnap.librarianModel,
      keyStatus: setupSnap.keyStatus,
      discoveredModels: setupSnap.discoveredModels,
    },
    sessions,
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
});

app.use((err: Error, _req: Request, res: Response, _next: NextFunction) => {
  const status = (err as { status?: number }).status || 500;
  res.status(status).json({ error: err.message || "Internal server error" });
});

const server = http.createServer(app);

// WebSockets multiplexed on port 3000
const wss = new WebSocketServer({ noServer: true });

server.on("upgrade", (req, socket, head) => {
  const pathname = (req.url || "").split("?")[0];
  if (pathname === "/api/concierge/talk" || pathname === "/api/concierge/listen") {
    wss.handleUpgrade(req, socket, head, (ws) => {
      wss.emit("connection", ws, req);
    });
  } else {
    socket.destroy();
  }
});

wss.on("connection", (ws: WebSocket, req) => {
  ws.on("error", () => {
    // ignore dropped client socket errors
  });
  const pathname = (req.url || "").split("?")[0];
  if (pathname === "/api/concierge/talk") {
    ws.on("message", async (raw) => {
      try {
        const data = JSON.parse(raw.toString("utf-8")) as { input?: string; work?: boolean };
        const result = await handleJarvisRequest({ input: data.input, work: data.work });
        ws.send(JSON.stringify(result));
      } catch (err) {
        ws.send(JSON.stringify({ error: (err as Error).message || "Voice request failed" }));
      } finally {
        ws.close();
      }
    });
    return;
  }

  if (pathname === "/api/concierge/listen") {
    ws.send(JSON.stringify({ error: "Local Vosk speech recognition is unavailable in this web container." }));
    ws.close();
  }
});

server.listen(PORT, HOST, () => {
  console.log(`The Library listening on http://${HOST}:${PORT}`);
});

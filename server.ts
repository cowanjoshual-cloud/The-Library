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
  getGeminiAudioClient,
  getGeminiClient,
  validateEndpointUrl,
  type JarvisToolAction,
} from "./src/modelBackend.ts";
import { TieredMemorySystem } from "./src/tieredMemory.ts";
import { AtomicAdventureEngine } from "./src/atomicAdventureEngine.ts";
import { MultiStreamAtomicEngine } from "./src/multiStreamEngine.ts";
import { buildMemoryGraph } from "./src/memoryGraph.ts";
import { BlueGreenManager } from "./src/blueGreenManager.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = __dirname;
const rawPort = process.env.PORT;
const nginxPort = process.env.NGINX_PORT;
const defaultPort = Number(process.env.DEFAULT_APP_PORT || 3000);
const parsedRawPort = Number(rawPort && (!nginxPort || rawPort !== nginxPort) ? rawPort : defaultPort);
const PORT = Number.isFinite(parsedRawPort) && parsedRawPort > 0 ? parsedRawPort : 3000;
const HOST = "0.0.0.0";

const store = new LibraryStore(ROOT);
const smartRouter = new JarvisSmartRouter();
if (Array.isArray(store.enabledRouterModels)) {
  const allow = new Set(store.enabledRouterModels);
  for (const slot of smartRouter.slots) {
    slot.enabled = allow.has(slot.id);
  }
}
const tieredMemory = new TieredMemorySystem(store, ROOT);
tieredMemory.startBackgroundConsolidation(30000);
const blueGreen = new BlueGreenManager(store, tieredMemory, ROOT);
const atomicEngine = new AtomicAdventureEngine(store, smartRouter, tieredMemory, blueGreen);
const multiStreamEngine = new MultiStreamAtomicEngine(store, tieredMemory, atomicEngine, ROOT);
const app = express();
app.use(express.json({ limit: "2mb" }));

const PROVIDER_KEY_NAMES = [
  "custom_token",
  "nvidia",
  "openrouter",
  "groq",
  "cerebras",
  "mistral",
  "deepseek",
  "huggingface",
  "together",
  "sambanova",
  "nous",
] as const;

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function getBodyObject(req: Request): Record<string, unknown> {
  return isPlainObject(req.body) ? req.body : {};
}

function safeString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function safeNonNegInt(value: unknown, fallback = 0): number {
  const n = typeof value === "number" ? value : typeof value === "string" && value.trim() !== "" ? Number(value) : NaN;
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : fallback;
}

function safeHttpStatus(value: unknown, fallback = 500): number {
  const n = typeof value === "number" ? Math.floor(value) : NaN;
  return Number.isFinite(n) && n >= 400 && n <= 599 ? n : fallback;
}

function errorMessage(err: unknown, fallback = "Internal server error"): string {
  if (err instanceof Error && err.message.trim()) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function safeJsonStringify(value: unknown): string {
  const seen = new WeakSet<object>();
  try {
    return JSON.stringify(value, (_key, v) => {
      if (typeof v === "bigint") return v.toString();
      if (typeof v === "number" && !Number.isFinite(v)) return null;
      if (v && typeof v === "object") {
        if (seen.has(v as object)) return "[Circular]";
        seen.add(v as object);
      }
      return v;
    });
  } catch (err) {
    return JSON.stringify({ error: errorMessage(err, "Serialization error") });
  }
}

function redactSecrets(text: string): string {
  let out = String(text || "");
  const gem = (process.env.GEMINI_API_KEY || "").trim();
  if (gem) {
    out = out.split(gem).join("[REDACTED_GEMINI_KEY]");
  }
  out = out.replace(/\bya29\.[A-Za-z0-9\-_]{12,}/g, "[REDACTED_OAUTH_TOKEN]");
  out = out.replace(/\bAIza[0-9A-Za-z\-_]{20,}/g, "[REDACTED_GOOGLE_KEY]");
  return out;
}

function sendJsonError(res: Response, status: number, message: string): void {
  if (res.headersSent || res.writableEnded) return;
  res.status(safeHttpStatus(status, 500)).json({ error: redactSecrets(message || "Internal server error") });
}

function applyProviderKeys(rawKeys: unknown): void {
  if (!isPlainObject(rawKeys)) return;
  for (const k of PROVIDER_KEY_NAMES) {
    const val = rawKeys[k];
    if (typeof val === "string" && val.trim()) {
      store.providerKeys[k] = val.trim();
    }
  }
}

function extractLetterIds(body: Record<string, unknown>): string[] {
  const rawIds = body.letter_ids ?? (body.letter_id !== undefined ? [body.letter_id] : body.id !== undefined ? [body.id] : []);
  if (!Array.isArray(rawIds)) {
    return typeof rawIds === "string" && rawIds.trim() ? [rawIds.trim()] : [];
  }
  return rawIds.filter((x): x is string => typeof x === "string" && x.trim().length > 0).map((x) => x.trim());
}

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

const GOOGLE_OAUTH_SCOPES = [
  "https://www.googleapis.com/auth/userinfo.profile",
  "https://www.googleapis.com/auth/userinfo.email",
  "https://www.googleapis.com/auth/gmail.modify",
] as const;

function extractGoogleBearerToken(req: Request): string | undefined {
  const authHeader = safeString(req.header("authorization")).trim();
  const match = /^Bearer\s+(.+)$/i.exec(authHeader);
  const token = match?.[1]?.trim();
  return token && token.length > 0 ? token : undefined;
}

function getFirebasePublicConfig(): Record<string, unknown> | null {
  try {
    const cfgPath = path.join(ROOT, "firebase-applet-config.json");
    if (!fs.existsSync(cfgPath)) return null;
    const raw = JSON.parse(fs.readFileSync(cfgPath, "utf-8"));
    return isPlainObject(raw) ? raw : null;
  } catch {
    return null;
  }
}

function extractGmailBodyText(payload: unknown): string {
  if (!isPlainObject(payload)) return "";
  const decodeB64Url = (raw: string): string => {
    try {
      const norm = raw.replace(/-/g, "+").replace(/_/g, "/");
      return Buffer.from(norm, "base64").toString("utf-8");
    } catch {
      return "";
    }
  };
  const stripHtml = (html: string): string =>
    html
      .replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, "")
      .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, "")
      .replace(/<br\s*\/?>/gi, "\n")
      .replace(/<\/p>/gi, "\n\n")
      .replace(/<[^>]+>/g, " ")
      .replace(/&nbsp;/g, " ")
      .replace(/&amp;/g, "&")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"')
      .replace(/\n{3,}/g, "\n\n")
      .trim();

  const walk = (part: Record<string, unknown>, preferHtml: boolean): string => {
    const mime = safeString(part.mimeType).toLowerCase();
    const bodyObj = isPlainObject(part.body) ? part.body : null;
    const dataStr = bodyObj ? safeString(bodyObj.data) : "";
    if (!preferHtml && mime === "text/plain" && dataStr) {
      return decodeB64Url(dataStr).trim();
    }
    if (preferHtml && mime === "text/html" && dataStr) {
      return stripHtml(decodeB64Url(dataStr));
    }
    if (Array.isArray(part.parts)) {
      for (const sub of part.parts) {
        if (isPlainObject(sub)) {
          const hit = walk(sub, preferHtml);
          if (hit) return hit;
        }
      }
    }
    if (!preferHtml && mime.startsWith("text/") && dataStr) {
      return decodeB64Url(dataStr).trim();
    }
    return "";
  };

  const plain = walk(payload, false);
  if (plain) return plain.slice(0, 24000);
  const htmlFallback = walk(payload, true);
  if (htmlFallback) return htmlFallback.slice(0, 24000);
  return "";
}

function getSetupStatusPayload() {
  const keyStatus: Record<string, boolean> = {};
  for (const [k, v] of Object.entries(store.providerKeys)) {
    keyStatus[k] = Boolean(v && v.trim());
  }
  const geminiConfigured = Boolean((process.env.GEMINI_API_KEY || "").trim());
  const hasExternalOrLocal =
    Boolean(store.customModelUrl) ||
    Boolean(store.ollamaUrl) ||
    Object.values(keyStatus).some(Boolean);
  return {
    setupCompleted: store.setupCompleted,
    userName: store.userName,
    userEmail: store.userEmail,
    googlePhotoUrl: store.googlePhotoUrl,
    customModelUrl: store.customModelUrl,
    ollamaUrl: store.ollamaUrl,
    librarianModel: store.librarianModel,
    conciergeDefaultModel: "gemini-3.5-flash-lite",
    librarianFallbackGemini: store.librarianFallbackGemini,
    geminiConfigured,
    conciergeGeminiReady: geminiConfigured,
    librarianGeminiReady: geminiConfigured && (store.librarianModel.startsWith("gemini-") || store.librarianFallbackGemini),
    librarianReady: geminiConfigured || hasExternalOrLocal,
    googleAuthConfigured: Boolean(getFirebasePublicConfig()),
    keyStatus,
    discoveredModels: store.discoveredModels,
    router: smartRouter.getSnapshot(),
  };
}

async function askModel(systemInstruction: string, prompt: string, model?: string): Promise<string> {
  const ai = getGeminiClient();
  const targetModel = model && model !== "local-librarian" && model.startsWith("gemini-") ? model : "gemini-3.5-flash-lite";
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
  store.phase = "Researching & staging";

  const start = Date.now();
  const steps: FolioStep[] = [];
  const ts = new Date().toISOString().slice(0, 19);
  const beforeCandidateIds = new Set(blueGreen.getStatus().candidates.map((c) => c.id));

  try {
    steps.push({
      index: 1,
      panel: "prompt_optimizer",
      action: "context_distillation",
      timestamp: ts,
      functioning: "Isolated core task objective for Librarian dispatch.",
      input: safeJsonStringify({ prompt: text }),
      output: safeJsonStringify({ optimized_query: text }),
    });

    let answer = "";
    let modelUsed = store.librarianModel;

    try {
      const msResult = await multiStreamEngine.runSession({
        userQuery:
          `${text}\n\n` +
          `[Librarian Handoff Policy: Read relevant workspace files/memory first. If this request requires code or config edits, use blue_green_stage ("relative/path::complete file content") so changes are verified in an isolated Green workspace and reviewable via Blue/Green diff before live promotion.]`,
        persona: "librarian",
        maxWaves: 2,
        maxStepsPerStream: 6,
      });

      if (msResult && msResult.model !== "none" && msResult.final_answer?.trim()) {
        answer = msResult.final_answer.trim();
        modelUsed = msResult.model || store.librarianModel;
        for (const st of msResult.trace.steps.slice(0, 24)) {
          steps.push({
            index: steps.length + 1,
            panel: st.panel || "librarian",
            action: st.action || "hop",
            timestamp: new Date().toISOString().slice(0, 19),
            functioning: st.stream ? `Wave ${st.wave || 1} (${st.stream})` : "Librarian multi-stream step",
            input: safeJsonStringify({ wave: st.wave, stream: st.stream }),
            output: safeJsonStringify({ panel: st.panel, action: st.action }),
          });
        }
      }
    } catch {
      // Fall through cleanly to direct Librarian call
    }

    if (!answer) {
      const soul = readSoulExcerpt();
      const sys =
        `You are The Librarian of The Library${store.userName ? ` serving ${store.userName}` : ""}. Complete the assigned task concisely, clearly, and accurately, citing workspace concepts when relevant.\n\n` +
        soul;

      const modelOut = await callLibrarianModel(store, sys, text);
      modelUsed = modelOut.model;
      answer =
        modelOut.text ||
        `Completed workroom review for: "${text}". Checked ${store.memoryNodes.length} active memory claims and ${store.folios.size} existing folios.${
          modelOut.fallbackReason ? ` (${modelOut.fallbackReason})` : ""
        }`;

      steps.push({
        index: steps.length + 1,
        panel: "librarian",
        action: "verify_and_file",
        timestamp: new Date().toISOString().slice(0, 19),
        functioning: `Completed Librarian synthesis using ${modelUsed} and filed resulting folio.`,
        input: safeJsonStringify({ task: text }),
        output: safeJsonStringify({ final_answer: answer.slice(0, 400), model: modelUsed }),
      });
    }

    const newCandidate = blueGreen.getStatus().candidates.find((c) => !beforeCandidateIds.has(c.id));
    if (newCandidate) {
      steps.push({
        index: steps.length + 1,
        panel: "blue_green_stage",
        action: "auto_staged",
        timestamp: new Date().toISOString().slice(0, 19),
        functioning: `Staged Green candidate ${newCandidate.id} (${newCandidate.status}) with ${newCandidate.diffSummary.files} file(s).`,
        input: safeJsonStringify({ paths: newCandidate.paths }),
        output: safeJsonStringify({ candidate_id: newCandidate.id, status: newCandidate.status, diffSummary: newCandidate.diffSummary }),
      });
    }

    const folio = store.createFolio(text.slice(0, 64), text, answer, steps);
    job.status = "done";
    job.result = {
      final_answer: answer,
      entry_id: folio.id,
      steps_count: steps.length,
      ...(newCandidate ? { candidate_id: newCandidate.id } : {}),
    };

    if (newCandidate) {
      for (const verif of store.verifications) {
        if (verif.job_id === jobId) {
          verif.candidate_id = newCandidate.id;
        }
      }
    }

    store.recordActivity(
      "librarian",
      "desk_worker",
      { job_id: job.id, text, model: modelUsed, candidate_id: newCandidate?.id || null },
      { entry_id: folio.id },
      Date.now() - start,
      "success"
    );
  } catch (err) {
    const msg = errorMessage(err, "Librarian job failed");
    job.status = "failed";
    job.result = { final_answer: msg, entry_id: "", steps_count: steps.length };
    store.recordActivity("librarian", "desk_worker", { job_id: job.id, text }, { error: msg }, Date.now() - start, "error");
  } finally {
    store.running = false;
    store.phase = "At the desk";
    store.saveRuntimeState();
  }
}

async function handleLibrarianChat(rawInput: string, googleAccessToken?: string): Promise<Record<string, unknown>> {
  const input = safeString(rawInput).trim();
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
    googleAccessToken,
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
  if (store.librarianConversation.length > 120) {
    store.librarianConversation.splice(0, store.librarianConversation.length - 120);
  }
  store.saveRuntimeState();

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

async function handleJarvisRequest(
  data: { input?: unknown; who?: unknown; work?: unknown; voice?: unknown },
  googleAccessToken?: string
): Promise<Record<string, unknown>> {
  const rawInput = safeString(data.input).trim();
  if (!rawInput) {
    throw Object.assign(new Error("Empty request"), { statusCode: 400 });
  }

  if (safeString(data.who).toLowerCase() === "librarian") {
    return handleLibrarianChat(rawInput, googleAccessToken);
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
    store.saveRuntimeState();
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
    store.saveRuntimeState();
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
    store.saveRuntimeState();
    return { final_answer: reply, history: store.jarvisConversation.slice(-30) };
  }

  // Single Stream of Thought: Sequential Atomic Adventure without session context clutter
  const t0 = Date.now();
  const adv = await atomicEngine.runAdventure({
    userQuery: text,
    persona: "concierge",
    maxSteps: 0,
    googleAccessToken,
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
  if (store.jarvisConversation.length > 120) {
    store.jarvisConversation.splice(0, store.jarvisConversation.length - 120);
  }
  store.saveRuntimeState();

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
app.get("/vendor/d3.min.js", (_req, res) => {
  res.sendFile(path.join(ROOT, "node_modules", "d3", "dist", "d3.min.js"));
});
app.get("/vendor/firebase/firebase-app-compat.js", (_req, res) => {
  res.sendFile(path.join(ROOT, "node_modules", "firebase", "firebase-app-compat.js"));
});
app.get("/vendor/firebase/firebase-auth-compat.js", (_req, res) => {
  res.sendFile(path.join(ROOT, "node_modules", "firebase", "firebase-auth-compat.js"));
});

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

// Setup & First-Run Onboarding API
app.get("/api/setup/status", (_req, res) => {
  try {
    res.json(getSetupStatusPayload());
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read setup status"));
  }
});

app.post("/api/setup/discover", async (req, res) => {
  try {
    const data = getBodyObject(req);
    if (typeof data.customModelUrl === "string" && data.customModelUrl.trim()) {
      const parsed = validateEndpointUrl(data.customModelUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid custom endpoint URL (must be public/LAN http or https)");
        return;
      }
      store.customModelUrl = parsed.toString().replace(/\/+$/, "");
    }
    if (typeof data.ollamaUrl === "string" && data.ollamaUrl.trim()) {
      const parsed = validateEndpointUrl(data.ollamaUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid Ollama URL");
        return;
      }
      store.ollamaUrl = parsed.toString().replace(/\/+$/, "");
    }
    const rawKeys = getBodyObject(req).keys;
    if (isPlainObject(rawKeys) && ("gemini" in rawKeys || "google" in rawKeys || "GEMINI_API_KEY" in rawKeys)) {
      sendJsonError(res, 400, "Google Gemini API keys must remain in server environment variables, not client requests.");
      return;
    }
    applyProviderKeys(data.keys);
    const scan = await discoverServedLlms(store);
    store.saveRuntimeState();
    res.json({
      ...scan,
      status: getSetupStatusPayload(),
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Model discovery failed"));
  }
});

app.post("/api/setup/verify-gemini", async (_req, res) => {
  const geminiConfigured = Boolean((process.env.GEMINI_API_KEY || "").trim());
  if (!geminiConfigured) {
    res.json({
      configured: false,
      verified: false,
      conciergeReady: false,
      librarianReady: false,
      message: "Server-side GEMINI_API_KEY is not set in the runtime environment.",
    });
    return;
  }
  try {
    const ai = getGeminiClient();
    if (!ai) {
      res.json({
        configured: false,
        verified: false,
        conciergeReady: false,
        librarianReady: false,
        message: "Gemini client unavailable.",
      });
      return;
    }
    const probe = await ai.interactions.create({
      model: "gemini-3.5-flash-lite",
      input: "Reply with OK.",
      system_instruction: "Health check. Reply briefly.",
      store: false,
    });
    const verified = Boolean(probe.output_text?.trim());
    res.json({
      configured: true,
      verified,
      conciergeReady: verified,
      librarianReady: verified && (store.librarianModel.startsWith("gemini-") || store.librarianFallbackGemini),
      conciergeModel: "gemini-3.5-flash-lite",
      librarianModel: store.librarianModel,
      message: verified
        ? "Server-side Google Gemini API key verified for Concierge and The Librarian."
        : "Gemini key is set, but no text returned from health probe.",
    });
  } catch (err) {
    res.status(502).json({
      configured: true,
      verified: false,
      conciergeReady: false,
      librarianReady: false,
      message: redactSecrets(errorMessage(err, "Gemini API verification failed")),
    });
  }
});

app.post("/api/setup/complete", async (req, res) => {
  try {
    const data = getBodyObject(req);
    const userName = safeString(data.userName).trim();
    if (userName) {
      store.userName = userName;
      // Personalize unread welcome morning letter recipient
      for (const l of store.letters.values()) {
        if (l.from === "Librarian" && (l.to === "Operator" || !l.to)) {
          l.to = userName;
        }
      }
    }
    if (typeof data.userEmail === "string") {
      store.userEmail = data.userEmail.trim().slice(0, 160);
    }
    if (typeof data.googlePhotoUrl === "string") {
      store.googlePhotoUrl = data.googlePhotoUrl.trim().slice(0, 512);
    }
    if (typeof data.customModelUrl === "string" && data.customModelUrl.trim()) {
      const parsed = validateEndpointUrl(data.customModelUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid custom endpoint URL (must be public/LAN http or https)");
        return;
      }
      store.customModelUrl = parsed.toString().replace(/\/+$/, "");
    }
    if (typeof data.ollamaUrl === "string" && data.ollamaUrl.trim()) {
      const parsed = validateEndpointUrl(data.ollamaUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid Ollama URL");
        return;
      }
      store.ollamaUrl = parsed.toString().replace(/\/+$/, "");
    }
    if (typeof data.librarianModel === "string" && data.librarianModel.trim()) {
      store.librarianModel = data.librarianModel.trim();
      store.chatModel = store.librarianModel;
    }
    if (typeof data.librarianFallbackGemini === "boolean") {
      store.librarianFallbackGemini = data.librarianFallbackGemini;
    }
    if (isPlainObject(data.keys) && ("gemini" in data.keys || "google" in data.keys || "GEMINI_API_KEY" in data.keys)) {
      sendJsonError(res, 400, "Google Gemini API keys must remain in server environment variables, not client requests.");
      return;
    }
    applyProviderKeys(data.keys);
    if (Array.isArray(data.enabledRouterModels)) {
      const enabledList = data.enabledRouterModels.filter((x): x is string => typeof x === "string");
      const allow = new Set(enabledList);
      store.enabledRouterModels = enabledList;
      for (const slot of smartRouter.slots) {
        slot.enabled = allow.has(slot.id);
      }
    }

    store.setupCompleted = true;
    if (store.discoveredModels.length === 0) {
      await discoverServedLlms(store);
    }
    store.saveRuntimeState();
    store.recordActivity(
      "soul",
      "setup_completed",
      { user: store.userName || "operator", librarian_model: store.librarianModel },
      { setup_completed: true, concierge_router: "google-free-smart-router" },
      10,
      "success"
    );
    res.json({ ok: true, status: getSetupStatusPayload() });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to complete setup"));
  }
});

app.get("/api/models", (_req, res) => {
  try {
    const catalogIds = Object.keys(store.getCatalogSnapshot().models);
    res.json(catalogIds);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load models"));
  }
});

app.get("/api/chat/model", (_req, res) => {
  try {
    const pinned = (process.env.LIBRARY_LIBRARIAN_MODEL || "").trim();
    if (pinned) {
      res.json({ model: pinned, pinned: true });
      return;
    }
    res.json({ model: store.librarianModel });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read active model"));
  }
});

app.post("/api/chat/model", (req, res) => {
  const data = getBodyObject(req);
  if (data.model !== undefined && typeof data.model !== "string") {
    sendJsonError(res, 400, "model must be a string");
    return;
  }
  const model = safeString(data.model, store.librarianModel).trim();
  if (model) {
    store.librarianModel = model;
    store.chatModel = model;
    store.saveRuntimeState();
  }
  res.json({ ok: true, model: store.librarianModel });
});

// Reading Room Chat, Voice & Status endpoints
app.get("/api/concierge/chat", (_req, res) => {
  try {
    res.json({
      history: store.jarvisConversation.slice(-30),
      router: smartRouter.getSnapshot(),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load Concierge history"));
  }
});

app.post("/api/concierge/chat", async (req, res) => {
  try {
    const out = await handleJarvisRequest({ ...getBodyObject(req), who: "concierge" }, extractGoogleBearerToken(req));
    res.json(out);
  } catch (err) {
    const statusCode = safeHttpStatus((err as { statusCode?: unknown }).statusCode, 503);
    sendJsonError(res, statusCode, errorMessage(err, "Concierge request failed"));
  }
});

app.get("/api/librarian/chat", (_req, res) => {
  try {
    res.json({
      model: store.librarianModel,
      customModelUrl: store.customModelUrl,
      history: store.librarianConversation.slice(-30),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load Librarian history"));
  }
});

app.post("/api/librarian/chat", async (req, res) => {
  try {
    const data = getBodyObject(req);
    const out = await handleLibrarianChat(safeString(data.input), extractGoogleBearerToken(req));
    res.json(out);
  } catch (err) {
    const statusCode = safeHttpStatus((err as { statusCode?: unknown }).statusCode, 503);
    sendJsonError(res, statusCode, errorMessage(err, "Librarian request failed"));
  }
});

app.post("/api/chat/clear", (req, res) => {
  try {
    const data = getBodyObject(req);
    const modeParam = safeString(data.mode, "chat").trim().toLowerCase();
    if (modeParam === "chat" || modeParam === "concierge") {
      store.jarvisConversation.length = 0;
    } else if (modeParam === "work" || modeParam === "librarian") {
      store.librarianConversation.length = 0;
    } else if (modeParam === "council") {
      store.councilConversation.length = 0;
    } else if (modeParam === "all") {
      store.jarvisConversation.length = 0;
      store.librarianConversation.length = 0;
      store.councilConversation.length = 0;
    } else {
      sendJsonError(res, 400, "mode must be chat, work, council, or all");
      return;
    }
    store.saveRuntimeState();
    res.json({ ok: true, cleared: modeParam });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to clear chat history"));
  }
});

app.post("/api/concierge/speech", async (req, res) => {
  const data = getBodyObject(req);
  const rawText = safeString(data.text).replace(/```[\s\S]*?```/g, " code block omitted ").trim();
  if (!rawText) {
    sendJsonError(res, 400, "text required");
    return;
  }
  const speechText = rawText.slice(0, 1200);
  const audioAi = getGeminiAudioClient();
  if (!audioAi) {
    res.status(503).json({
      error: "Gemini API key not configured for TTS.",
      fallback: "webspeech",
    });
    return;
  }
  try {
    const interaction = await audioAi.interactions.create({
      model: "gemini-3.8-flash-lite-tts",
      input: speechText,
      response_format: { type: "audio" },
      generation_config: {
        speech_config: [{ language: "en-US", voice: "Kore" }],
      },
    });
    const outObj = interaction as unknown as {
      output_audio?: { data?: string; mime_type?: string };
      outputs?: Array<{ type?: string; data?: string; mime_type?: string }>;
    };
    const audioOutput =
      outObj.output_audio?.data
        ? outObj.output_audio
        : outObj.outputs?.find((o) => o?.type === "audio" && typeof o?.data === "string");
    if (!audioOutput?.data) {
      res.status(503).json({
        error: "Gemini TTS returned no audio stream.",
        fallback: "webspeech",
      });
      return;
    }
    const wavBytes = Buffer.from(audioOutput.data, "base64");
    res.set("Content-Type", audioOutput.mime_type || "audio/wav");
    res.set("Cache-Control", "no-store");
    res.status(200).send(wavBytes);
  } catch (err) {
    res.status(503).json({
      error: redactSecrets(errorMessage(err, "Gemini TTS failed")),
      fallback: "webspeech",
    });
  }
});

app.get("/api/concierge/status", (_req, res) => {
  try {
    const routerSnap = smartRouter.getSnapshot();
    const lastRoute = routerSnap.recentDecisions[0]?.model || "gemini-3.5-flash-lite";
    res.json({
      phase: store.phase,
      running: store.running,
      concierge: lastRoute,
      librarian: store.librarianModel,
      setupCompleted: store.setupCompleted,
      userName: store.userName,
      userEmail: store.userEmail,
      queue: store.jobs.filter((j) => j.status === "queued" || j.status === "working").length,
      pendingChangeRequests: store.verifications.filter((v) => v.status === "pending").length,
      jobs: store.jobs.slice(-30),
      letters: store.lettersSummary(),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load room status"));
  }
});

// Google Sign-In, People Profile, and Guarded Gmail APIs (Bearer token in memory on client only)
app.get("/api/google/config", (_req, res) => {
  try {
    const firebaseConfig = getFirebasePublicConfig();
    res.json({
      configured: Boolean(firebaseConfig),
      firebaseConfig,
      scopes: GOOGLE_OAUTH_SCOPES,
      geminiConfigured: Boolean((process.env.GEMINI_API_KEY || "").trim()),
      conciergeDefaultModel: "gemini-3.5-flash-lite",
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read Google config"));
  }
});

app.get("/api/google/profile", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google access token required");
    return;
  }
  try {
    const peopleRes = await fetch(
      "https://people.googleapis.com/v1/people/me?personFields=names,emailAddresses,photos",
      {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(7000),
      }
    );
    if (peopleRes.status === 401) {
      sendJsonError(res, 401, "Google access token expired or invalid");
      return;
    }
    let name = "";
    let email = "";
    let photoUrl = "";
    if (peopleRes.ok) {
      const json = (await peopleRes.json()) as {
        names?: Array<{ displayName?: string }>;
        emailAddresses?: Array<{ value?: string }>;
        photos?: Array<{ url?: string }>;
      };
      name = safeString(json.names?.[0]?.displayName).trim();
      email = safeString(json.emailAddresses?.[0]?.value).trim();
      photoUrl = safeString(json.photos?.[0]?.url).trim();
    } else {
      // Fallback to standard OAuth userinfo endpoint
      const uiRes = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(7000),
      });
      if (uiRes.status === 401) {
        sendJsonError(res, 401, "Google access token expired or invalid");
        return;
      }
      if (!uiRes.ok) {
        sendJsonError(res, uiRes.status, `Google profile lookup failed (${uiRes.status})`);
        return;
      }
      const uiJson = (await uiRes.json()) as { name?: string; email?: string; picture?: string };
      name = safeString(uiJson.name).trim();
      email = safeString(uiJson.email).trim();
      photoUrl = safeString(uiJson.picture).trim();
    }

    if (name) {
      store.userName = name;
      for (const l of store.letters.values()) {
        if (l.from === "Librarian" && (l.to === "Operator" || !l.to)) {
          l.to = name;
        }
      }
    }
    if (email) store.userEmail = email;
    if (photoUrl) store.googlePhotoUrl = photoUrl;
    store.setupCompleted = true;
    store.saveRuntimeState();

    res.json({
      name: store.userName || name,
      email: store.userEmail || email,
      photoUrl: store.googlePhotoUrl || photoUrl,
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to reach Google People API"));
  }
});

app.post("/api/google/signout", (req, res) => {
  try {
    const data = getBodyObject(req);
    store.userEmail = "";
    store.googlePhotoUrl = "";
    if (data.clearUserName === true) {
      store.userName = "";
    }
    store.saveRuntimeState();
    res.json({ ok: true, status: getSetupStatusPayload() });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to clear Google profile state"));
  }
});

app.get("/api/google/gmail/messages", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required for Gmail access");
    return;
  }
  try {
    const q = safeString(req.query.q).trim().slice(0, 180);
    const maxResults = Math.min(Math.max(1, safeNonNegInt(req.query.maxResults, 12)), 25);
    const params = new URLSearchParams({ maxResults: String(maxResults) });
    if (q) params.set("q", q);

    const listRes = await fetch(
      `https://gmail.googleapis.com/gmail/v1/users/me/messages?${params.toString()}`,
      {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(8000),
      }
    );
    if (listRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!listRes.ok) {
      const errJson = (await listRes.json().catch(() => ({}))) as { error?: { message?: string } };
      sendJsonError(res, listRes.status, errJson.error?.message || `Gmail API error (${listRes.status})`);
      return;
    }

    const listData = (await listRes.json()) as {
      messages?: Array<{ id: string; threadId?: string }>;
      resultSizeEstimate?: number;
    };
    const items = (listData.messages || []).slice(0, maxResults);
    const details = await Promise.all(
      items.map(async (item) => {
        const msgRes = await fetch(
          `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(item.id)}?format=metadata&metadataHeaders=Subject&metadataHeaders=From&metadataHeaders=To&metadataHeaders=Date`,
          {
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(7000),
          }
        );
        if (!msgRes.ok) return null;
        const msg = (await msgRes.json()) as {
          id: string;
          threadId?: string;
          snippet?: string;
          labelIds?: string[];
          internalDate?: string;
          payload?: { headers?: Array<{ name?: string; value?: string }> };
        };
        const hdrs = msg.payload?.headers || [];
        const pick = (n: string) => hdrs.find((h) => (h.name || "").toLowerCase() === n)?.value || "";
        return {
          id: msg.id,
          threadId: msg.threadId || item.threadId || "",
          subject: pick("subject") || "(No subject)",
          from: pick("from") || "Unknown sender",
          to: pick("to") || "",
          date: pick("date") || "",
          snippet: safeString(msg.snippet),
          labelIds: Array.isArray(msg.labelIds) ? msg.labelIds : [],
          unread: Array.isArray(msg.labelIds) && msg.labelIds.includes("UNREAD"),
        };
      })
    );

    res.json({
      messages: details.filter((m): m is NonNullable<typeof m> => Boolean(m)),
      resultSizeEstimate: Number(listData.resultSizeEstimate || 0),
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to fetch Gmail messages"));
  }
});

app.get("/api/google/gmail/messages/:id", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required");
    return;
  }
  const id = safeString(req.params.id).trim();
  if (!id || !/^[a-zA-Z0-9_-]+$/.test(id)) {
    sendJsonError(res, 400, "Valid Gmail message id required");
    return;
  }
  try {
    const msgRes = await fetch(
      `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(id)}?format=full`,
      {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(8000),
      }
    );
    if (msgRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!msgRes.ok) {
      sendJsonError(res, msgRes.status, `Gmail lookup failed (${msgRes.status})`);
      return;
    }
    const msg = (await msgRes.json()) as {
      id: string;
      threadId?: string;
      snippet?: string;
      labelIds?: string[];
      payload?: Record<string, unknown>;
    };
    const hdrs = Array.isArray(msg.payload?.headers) ? (msg.payload.headers as Array<{ name?: string; value?: string }>) : [];
    const pick = (n: string) => hdrs.find((h) => (h.name || "").toLowerCase() === n)?.value || "";
    const bodyText = extractGmailBodyText(msg.payload) || safeString(msg.snippet);

    res.json({
      id: msg.id,
      threadId: msg.threadId || "",
      subject: pick("subject") || "(No subject)",
      from: pick("from") || "Unknown sender",
      to: pick("to") || "",
      date: pick("date") || "",
      snippet: safeString(msg.snippet),
      body: bodyText,
      labelIds: Array.isArray(msg.labelIds) ? msg.labelIds : [],
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to load Gmail message"));
  }
});

app.post("/api/google/gmail/send", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required");
    return;
  }
  const data = getBodyObject(req);
  if (data.confirmed !== true) {
    sendJsonError(res, 400, "Explicit user confirmation (confirmed: true) is required before sending email.");
    return;
  }
  const to = safeString(data.to).trim();
  const subject = safeString(data.subject).trim();
  const body = safeString(data.body).trim();
  const threadId = safeString(data.threadId).trim();
  const verificationId = safeString(data.verificationId).trim();

  if (!to || !subject || !body) {
    sendJsonError(res, 400, "to, subject, and body are required");
    return;
  }
  if (/[\r\n]/.test(to) || /[\r\n]/.test(subject)) {
    sendJsonError(res, 400, "Invalid newline in email header field");
    return;
  }

  try {
    const rawLines = [
      `To: ${to}`,
      `Subject: ${subject}`,
      `Content-Type: text/plain; charset="UTF-8"`,
      `MIME-Version: 1.0`,
      "",
      body,
    ];
    const encoded = Buffer.from(rawLines.join("\r\n"), "utf-8")
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");

    const payload: Record<string, unknown> = { raw: encoded };
    if (threadId) payload.threadId = threadId;

    const sendRes = await fetch("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(8000),
    });
    if (sendRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!sendRes.ok) {
      const errJson = (await sendRes.json().catch(() => ({}))) as { error?: { message?: string } };
      sendJsonError(res, sendRes.status, errJson.error?.message || `Gmail send failed (${sendRes.status})`);
      return;
    }

    const sent = await sendRes.json();
    if (verificationId) {
      const verif = store.verifications.find((v) => v.id === verificationId);
      if (verif) {
        verif.status = "accepted";
        verif.decided_at = new Date().toISOString();
        verif.decided_by = "operator+librarian";
        store.saveRuntimeState();
      }
    }
    store.recordActivity("mailbox", "gmail_sent", { to, subject }, { ok: true }, 10, "success");
    res.json({ ok: true, sent });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to send Gmail message"));
  }
});

app.post("/api/google/gmail/modify", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required");
    return;
  }
  const data = getBodyObject(req);
  if (data.confirmed !== true) {
    sendJsonError(res, 400, "Explicit confirmation (confirmed: true) is required before modifying Gmail.");
    return;
  }
  const messageId = safeString(data.messageId).trim();
  const action = safeString(data.action).trim();
  if (!messageId || !/^[a-zA-Z0-9_-]+$/.test(messageId)) {
    sendJsonError(res, 400, "Valid messageId required");
    return;
  }
  try {
    let url = `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}/modify`;
    let bodyObj: Record<string, unknown> | undefined;
    if (action === "archive") {
      bodyObj = { removeLabelIds: ["INBOX"] };
    } else if (action === "markRead") {
      bodyObj = { removeLabelIds: ["UNREAD"] };
    } else if (action === "markUnread") {
      bodyObj = { addLabelIds: ["UNREAD"] };
    } else if (action === "trash") {
      url = `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}/trash`;
    } else if (action === "untrash") {
      url = `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}/untrash`;
    } else {
      sendJsonError(res, 400, "Unsupported Gmail action");
      return;
    }

    const gmRes = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      ...(bodyObj ? { body: JSON.stringify(bodyObj) } : {}),
      signal: AbortSignal.timeout(7000),
    });
    if (gmRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!gmRes.ok) {
      sendJsonError(res, gmRes.status, `Gmail modify failed (${gmRes.status})`);
      return;
    }
    res.json({ ok: true, result: await gmRes.json() });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to update Gmail message"));
  }
});

// Concierge -> Librarian Change Requests & Staged Confirmations
app.get("/api/change-requests", (_req, res) => {
  try {
    res.json({ changeRequests: store.verifications.slice().reverse() });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to list change requests"));
  }
});

app.post("/api/change-requests", (req, res) => {
  try {
    const data = getBodyObject(req);
    const title = safeString(data.title).trim();
    const task = safeString(data.task || data.details).trim();
    if (!title && !task) {
      sendJsonError(res, 400, "title or task required");
      return;
    }
    const rec = {
      id: store.newId("verif"),
      kind: "change_request" as const,
      title: title || task.slice(0, 64),
      task: task || title,
      submitted_by: safeString(data.submitted_by, "concierge").trim() || "concierge",
      status: "pending" as const,
      rationale: safeString(data.rationale).trim() || undefined,
      created_at: new Date().toISOString(),
    };
    store.verifications.push(rec);
    store.saveRuntimeState();
    res.status(201).json({ ok: true, changeRequest: rec });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to create change request"));
  }
});

app.post("/api/change-requests/:id/decide", (req, res) => {
  const id = safeString(req.params.id).trim();
  const data = getBodyObject(req);
  const action = safeString(data.action).trim().toLowerCase();
  const rec = store.verifications.find((v) => v.id === id);
  if (!rec) {
    sendJsonError(res, 404, `Change request not found: ${id}`);
    return;
  }
  if (action !== "approve" && action !== "reject") {
    sendJsonError(res, 400, "action must be approve or reject");
    return;
  }
  rec.status = action === "approve" ? "accepted" : "rejected";
  rec.decided_at = new Date().toISOString();
  rec.decided_by = "librarian";
  if (typeof data.reason === "string" && data.reason.trim()) {
    rec.rationale = data.reason.trim();
  }

  let dispatchedJobId: string | undefined;
  if (action === "approve" && (rec.kind === "change_request" || rec.kind === "task")) {
    const jobId = store.newId("job").replace(/^job_/, "");
    store.jobs.push({
      id: jobId,
      owner: "librarian",
      status: "queued",
      created: Math.floor(Date.now() / 1000),
      created_at: new Date().toISOString(),
      payload: { text: rec.task || rec.title || "Approved change request" },
      panel: "librarian",
    });
    rec.job_id = jobId;
    dispatchedJobId = jobId;
    setTimeout(() => {
      void runLibrarianJob(jobId, rec.task || rec.title || "Approved change request");
    }, 40);
  }
  store.saveRuntimeState();
  res.json({ ok: true, changeRequest: rec, jobId: dispatchedJobId });
});

// Mailbox (Letters API)
app.get("/api/letters", (req, res) => {
  try {
    const includeFlag = safeString(req.query.include_archived).toLowerCase();
    const includeArchived = includeFlag === "1" || includeFlag === "true";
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
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load letters"));
  }
});

app.post("/api/letters/read", (req, res) => {
  const data = getBodyObject(req);
  const id = (safeString(data.letter_id) || safeString(data.id)).trim();
  if (!id) {
    sendJsonError(res, 400, "letter_id required");
    return;
  }
  const letter = store.letters.get(id);
  if (!letter) {
    sendJsonError(res, 404, `No letter ${id}`);
    return;
  }
  if (letter.status === "unread") letter.status = "read";
  letter.read_at = new Date().toISOString();
  store.saveRuntimeState();
  res.json(letter);
});

app.post("/api/letters/send", async (req, res) => {
  try {
    const data = getBodyObject(req);
    const body = safeString(data.body).trim();
    if (!body) {
      sendJsonError(res, 400, "A letter needs a body.");
      return;
    }
    const sender = (safeString(data.sender) || safeString(data.from)).trim() || "Operator";
    const to = safeString(data.to).trim() || "Librarian";
    const subject = safeString(data.subject).trim() || "Note to the Librarian";
    const threadId = safeString(data.thread_id).trim() || store.newId("thread");
    const replyTo = Array.isArray(data.reply_to)
      ? data.reply_to.filter((x): x is string => typeof x === "string" && x.trim().length > 0)
      : [];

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

    store.saveRuntimeState();
    res.json(letter);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to send letter"));
  }
});

// Archive letter(s) and their whole thread permanently (never deletes)
app.post("/api/letters/archive", (req, res) => {
  const ids = extractLetterIds(getBodyObject(req));
  if (!ids.length) {
    sendJsonError(res, 400, "letter_id or letter_ids required");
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
  store.saveRuntimeState();
  store.recordActivity("mailbox", "letters_archived", { ids, archived_count: archived.length }, { never_deleted: true }, 2, "success");
  res.json({ archived, count: archived.length });
});

app.post("/api/letters/restore", (req, res) => {
  const ids = extractLetterIds(getBodyObject(req));
  if (!ids.length) {
    sendJsonError(res, 400, "letter_id or letter_ids required");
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
  store.saveRuntimeState();
  res.json({ restored, count: restored.length });
});

// Arthurian Round Table Council — sequential clockwise (min 2, max 7 rounds)
// Order starts with The Librarian. Every spoken turn AND every pass + reason is
// permanently recorded in tieredMemory so nothing is ever forgotten.
const COUNCIL_MIN_ROUNDS = 2;
const COUNCIL_MAX_ROUNDS = 7;

app.get("/api/council", (_req, res) => {
  try {
    res.json({
      enabled: true,
      members: ["librarian", "archivist", "sentinel", "concierge"],
      seatable: ["librarian", "archivist", "sentinel", "concierge"],
      minRounds: COUNCIL_MIN_ROUNDS,
      maxRounds: COUNCIL_MAX_ROUNDS,
      rounds: `${COUNCIL_MIN_ROUNDS}-${COUNCIL_MAX_ROUNDS}`,
      history: store.councilConversation.slice(-120),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load Council state"));
  }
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
  const data = getBodyObject(req);
  const text = (safeString(data.input) || safeString(data.query)).trim();
  if (!text) {
    sendJsonError(res, 400, "Empty request");
    return;
  }
  const t0 = Date.now();
  let aborted = false;
  res.on("close", () => {
    if (!res.writableEnded) {
      aborted = true;
    }
  });

  // Start permanent WorkingTrace in tieredMemory — records EVERY turn, pass, and reason
  const councilTrace = tieredMemory.startTrace(text, "council");
  store.councilConversation.push({
    role: "user",
    sender: "You",
    text,
    traceId: councilTrace.id,
    ts: new Date().toISOString(),
  });
  store.saveRuntimeState();

  res.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });

  const send = (ev: string, payload: unknown) => {
    if (aborted || res.writableEnded) return;
    try {
      res.write(`event: ${ev}\ndata: ${safeJsonStringify(payload)}\n\n`);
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
        let usedModel = seat.useLibrarianRouter ? store.librarianModel : "gemini-3.5-flash-lite";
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
          store.councilConversation.push(rec);
          store.saveRuntimeState();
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
          store.councilConversation.push(rec);
          store.saveRuntimeState();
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
          store.councilConversation.push(rec);
          store.saveRuntimeState();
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
        try {
          const fallback = (await askModel(synthSys, synthPrompt)).trim();
          if (fallback) {
            finalSummary = fallback;
            synthModel = "gemini-3.5-flash-lite";
          }
        } catch {
          // keep default summary when both librarian and fallback synthesis fail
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
      store.councilConversation.push(synthRec);
      if (store.councilConversation.length > 200) {
        store.councilConversation.splice(0, store.councilConversation.length - 200);
      }
      store.saveRuntimeState();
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
    try {
      tieredMemory.setTraceStatus(councilTrace.id, "error");
    } catch {
      // avoid masking original stream error
    }
    send("done", { error: errorMessage(err, "Council session failed"), traceId: councilTrace.id });
  } finally {
    if (!aborted && !res.writableEnded) res.end();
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
const ALLOWED_CLAIM_STATUSES = new Set(["active", "candidate", "needs_review", "superseded", "retracted"]);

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

// WebSockets multiplexed on port 3000
const wss = new WebSocketServer({ noServer: true });

function wsSendJson(ws: WebSocket, payload: unknown): void {
  if (ws.readyState !== WebSocket.OPEN) return;
  try {
    ws.send(safeJsonStringify(payload));
  } catch {
    // ignore closed/broken socket
  }
}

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
        let parsed: unknown;
        try {
          parsed = JSON.parse(raw.toString("utf-8"));
        } catch {
          wsSendJson(ws, { error: "Invalid JSON message" });
          return;
        }
        if (!isPlainObject(parsed)) {
          wsSendJson(ws, { error: "Expected JSON object message" });
          return;
        }
        const result = await handleJarvisRequest({ input: parsed.input, work: parsed.work });
        wsSendJson(ws, result);
      } catch (err) {
        wsSendJson(ws, { error: errorMessage(err, "Voice request failed") });
      } finally {
        if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
          ws.close();
        }
      }
    });
    return;
  }

  if (pathname === "/api/concierge/listen") {
    wsSendJson(ws, { error: "Local Vosk speech recognition is unavailable in this web container." });
    if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
      ws.close();
    }
  }
});

server.listen(PORT, HOST, () => {
  console.log(`The Library listening on http://${HOST}:${PORT}`);
});

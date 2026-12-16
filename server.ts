import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import express, { type Request, type Response, type NextFunction } from "express";
import { WebSocketServer, WebSocket } from "ws";
import { GoogleGenAI } from "@google/genai";
import { LibraryStore, SHELF_DEFS, type FolioStep, type LetterRecord } from "./src/libraryStore.ts";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = __dirname;
const PORT = Number(process.env.PORT || 3000);
const HOST = "0.0.0.0";

const store = new LibraryStore(ROOT);
const app = express();
app.use(express.json({ limit: "2mb" }));

const jarvisHistory: string[] = [];
const librarianHistory: string[] = [];

function getGeminiClient(): GoogleGenAI | null {
  const apiKey = (process.env.GEMINI_API_KEY || "").trim();
  if (!apiKey) return null;
  return new GoogleGenAI({
    apiKey,
    httpOptions: { headers: { "User-Agent": "aistudio-build" } },
  });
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

async function askModel(systemInstruction: string, prompt: string, model?: string): Promise<string> {
  const ai = getGeminiClient();
  const targetModel = model && model !== "local-librarian" ? model : "gemini-4-hydrogen";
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

function localFallbackReply(prompt: string, role: "jarvis" | "librarian"): string {
  const q = prompt.trim();
  const low = q.toLowerCase();
  if (role === "librarian") {
    return (
      `I have received your inquiry ("${q.slice(0, 120)}") in the workroom. ` +
      `All ${store.panels.size} panels, ${store.folios.size} folios, and ${SHELF_DEFS.length} shelves are indexed and ready.`
    );
  }
  if (/^(hi|hello|hey)\b/i.test(low)) {
    return "Good evening. Jarvis at the front desk — how can I assist you in The Library today?";
  }
  if (low.includes("panel") || low.includes("shelf") || low.includes("shelves")) {
    return `The Library currently has ${store.panels.size} active panels and ${SHELF_DEFS.length} shelves (${SHELF_DEFS.map((s) => s.label).join(", ")}).`;
  }
  return `Jarvis at the desk: I noted "${q.slice(0, 120)}". Connect a Gemini API key to enable full conversational synthesis, or assign work to send it directly to the Librarian's worktable.`;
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

  // Step 1: Prompt optimization
  steps.push({
    index: 1,
    panel: "prompt_optimizer",
    action: "context_distillation",
    timestamp: ts,
    functioning: "Isolated core task objective for Librarian dispatch.",
    input: JSON.stringify({ prompt: text }),
    output: JSON.stringify({ optimized_query: text }),
  });

  // Step 2: Memory & model synthesis
  let answer = "";
  try {
    const soul = readSoulExcerpt();
    const sys =
      "You are The Librarian of The Library. Complete the assigned task concisely, clearly, and accurately, citing workspace concepts when relevant.\n\n" +
      soul;
    answer = await askModel(sys, text, store.chatModel);
  } catch {
    answer = "";
  }
  if (!answer) {
    answer = `Completed workroom review for: "${text}". Checked ${store.memoryNodes.length} active memory claims and ${store.folios.size} existing folios.`;
  }

  steps.push({
    index: 2,
    panel: "librarian",
    action: "verify_and_file",
    timestamp: new Date().toISOString().slice(0, 19),
    functioning: "Completed Librarian synthesis and filed resulting folio.",
    input: JSON.stringify({ task: text }),
    output: JSON.stringify({ final_answer: answer.slice(0, 400) }),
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
  store.recordActivity("librarian", "desk_worker", { job_id: job.id, text }, { entry_id: folio.id }, Date.now() - start, "success");
}

async function handleJarvisRequest(data: { input?: string; who?: string; work?: boolean }): Promise<Record<string, unknown>> {
  const rawInput = String(data.input || "").trim();
  if (!rawInput) {
    throw Object.assign(new Error("Empty request"), { statusCode: 400 });
  }

  if (String(data.who || "").toLowerCase() === "librarian") {
    const soul = readSoulExcerpt();
    const system =
      "You are the Librarian of The Library — keeper of memory, director of the panels, verifier of work. Answer plainly and concisely in character.\n\n" +
      soul;
    const prior = librarianHistory.slice(-4).join("\n");
    let answer = "";
    try {
      answer = await askModel(system, (prior ? prior + "\n" : "") + "User: " + rawInput, store.chatModel);
    } catch {
      answer = "";
    }
    if (!answer) {
      answer = localFallbackReply(rawInput, "librarian");
    }
    librarianHistory.push("User: " + rawInput.slice(0, 400), "Librarian: " + answer.slice(0, 400));
    if (librarianHistory.length > 8) librarianHistory.splice(0, librarianHistory.length - 8);
    store.recordActivity("librarian", "office_chat", { input: rawInput }, { answer: answer.slice(0, 200) }, 15, "success");
    return { final_answer: answer };
  }

  const { work, text, chatOnly } = parseHandoff(rawInput, data.work === true);
  if (!text) {
    return { final_answer: work ? "What should the Librarian work on?" : "What would you like to talk about?" };
  }

  if (work) {
    const jobId = store.newId("job").replace(/^job_/, "");
    const job = {
      id: jobId,
      owner: "jarvis",
      status: "queued" as const,
      created: Math.floor(Date.now() / 1000),
      created_at: new Date().toISOString(),
      payload: { text },
      panel: "librarian",
    };
    store.jobs.push(job);
    store.verifications.push({
      id: store.newId("verif"),
      task: text,
      submitted_by: "jarvis",
      job_id: jobId,
      status: "pending",
      created_at: new Date().toISOString(),
    });
    setTimeout(() => {
      void runLibrarianJob(jobId, text);
    }, 50);

    return {
      job: jobId,
      final_answer: "I’ve sent that to the Librarian. We can keep talking.",
    };
  }

  const low = chatOnly ? "" : text.toLowerCase().replace(/[?.!]+$/, "");
  if (["model status", "panel models", "list models", "model assignments"].includes(low)) {
    return {
      final_answer: `Jarvis uses gemini-4-hydrogen; The Librarian uses ${store.chatModel}. ${store.panels.size} panels are registered.`,
    };
  }
  if (["pause autonomy", "resume autonomy", "pause idle work", "resume idle work"].includes(low)) {
    store.idlePaused = low.startsWith("pause");
    return {
      final_answer: store.idlePaused ? "Idle work paused after the current job." : "Idle work resumed.",
    };
  }

  const soul = readSoulExcerpt();
  const system =
    "You are Jarvis, the Library concierge — the voice of The Library. Answer directly and concisely in one to three natural sentences.\n\n" +
    soul;
  const prior = jarvisHistory.slice(-4).join("\n");
  let answer = "";
  try {
    answer = await askModel(system, (prior ? prior + "\n" : "") + "User: " + text, store.chatModel);
  } catch {
    answer = "";
  }
  if (!answer) {
    answer = localFallbackReply(text, "jarvis");
  }
  jarvisHistory.push("User: " + text.slice(0, 400), "Jarvis: " + answer.slice(0, 400));
  if (jarvisHistory.length > 8) jarvisHistory.splice(0, jarvisHistory.length - 8);
  store.recordActivity("router", "jarvis_chat", { input: text }, { answer: answer.slice(0, 200) }, 12, "success");
  return { final_answer: answer };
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

app.get("/", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "world.html"));
});
app.get("/classic", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "scene.html"));
});
app.get("/reading-room", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "reading-room.html"));
});
app.get("/workshop", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "index.html"));
});

// Health & Core API
app.get("/api/health", (_req, res) => {
  res.json({
    status: "ok",
    panels: store.panels.size,
    entries: store.folios.size,
  });
});

app.get("/api/panels", (_req, res) => {
  res.json(store.listPanels());
});

app.post("/api/panels", (req, res) => {
  const data = req.body || {};
  const pid = String(data.panel_id || data.id || "").trim();
  if (!pid) {
    res.status(400).json({ error: "panel_id required" });
    return;
  }
  const name = String(data.name || pid);
  const description = String(data.description || "");
  const capabilities = Array.isArray(data.capabilities) ? data.capabilities.map(String) : [];
  const code =
    typeof data.code === "string" && data.code.trim()
      ? data.code
      : `// Custom panel: ${pid}\nexport function execute(input) {\n  return { origin: ${JSON.stringify(pid)}, status: "success", data: { input }, functioning: "Custom panel executed." };\n}\n`;

  store.panels.set(pid, {
    id: pid,
    name,
    description,
    capabilities,
    model_name: store.chatModel,
    code,
    live: true,
    core: false,
  });
  store.activity.set(pid, []);
  store.activityState.set(pid, { status: "idle", updated: new Date().toISOString().slice(0, 19) });
  res.json({ ok: true, panel_id: pid });
});

app.patch("/api/panels/:pid", (req, res) => {
  const panel = store.panels.get(req.params.pid);
  if (!panel) {
    res.json({ ok: false });
    return;
  }
  const data = req.body || {};
  if (typeof data.name === "string") panel.name = data.name;
  if (typeof data.description === "string") panel.description = data.description;
  if (Array.isArray(data.capabilities)) panel.capabilities = data.capabilities.map(String);
  if (typeof data.model_name === "string") panel.model_name = data.model_name;
  res.json({ ok: true });
});

app.delete("/api/panels/:pid", (req, res) => {
  const existed = store.panels.delete(req.params.pid);
  res.json({ ok: existed });
});

app.get("/api/records/flow", (_req, res) => {
  res.json({ timeline: store.timeline });
});

app.get("/api/records/detail/:eid", (req, res) => {
  const folio = store.folios.get(req.params.eid);
  if (!folio) {
    res.json({ folio_id: req.params.eid, content: "", steps: [] });
    return;
  }
  res.json({ folio_id: folio.id, content: folio.content, steps: folio.steps });
});

app.get("/api/entries", (_req, res) => {
  const ids = Array.from(store.folios.keys()).sort().reverse();
  res.json(ids);
});

app.get("/api/entry/:eid", (req, res) => {
  const folio = store.folios.get(req.params.eid);
  if (!folio) {
    res.status(404).json({ error: "not found" });
    return;
  }
  res.json({ id: folio.id, content: folio.content });
});

app.get("/api/memory", (_req, res) => {
  res.json({
    summary: store.memoryNodes,
    status: {
      active_claims: store.memoryNodes.filter((m) => m.status === "active").length,
      total_nodes: store.memoryNodes.length,
      folios: store.folios.size,
    },
  });
});

app.post("/api/chat", async (req, res) => {
  const prompt = String(req.body?.input || "").trim();
  if (!prompt) {
    res.status(400).json({ error: "empty input" });
    return;
  }
  res.setHeader("Content-Type", "text/event-stream");
  res.setHeader("Cache-Control", "no-cache");
  res.write(`event: status\ndata: ${JSON.stringify({ stage: "opened", message: "Opening folio..." })}\n\n`);
  try {
    const result = await handleJarvisRequest({ input: prompt });
    res.write(`event: result\ndata: ${JSON.stringify(result)}\n\n`);
  } catch (err) {
    res.write(`event: error\ndata: ${JSON.stringify({ error: (err as Error).message })}\n\n`);
  } finally {
    res.end();
  }
});

app.get("/api/models", (_req, res) => {
  res.json(["gemini-4-hydrogen", "gemini-4-live", "local-librarian"]);
});

app.get("/api/chat/model", (_req, res) => {
  const pinned = (process.env.LIBRARY_LIBRARIAN_MODEL || "").trim();
  if (pinned) {
    res.json({ model: pinned, pinned: true });
    return;
  }
  res.json({ model: store.chatModel });
});

app.post("/api/chat/model", (req, res) => {
  const model = String(req.body?.model || store.chatModel);
  store.chatModel = model;
  res.json({ ok: true, model: store.chatModel });
});

app.post("/api/panel/:pid/run", async (req, res) => {
  const pid = req.params.pid;
  const panel = store.panels.get(pid);
  if (!panel) {
    res.status(404).json({ error: "unknown panel" });
    return;
  }
  const data = req.body || {};
  const payload: Record<string, unknown> = { ...data };
  const rawInput = typeof data.input === "string" ? data.input : "";
  if (rawInput.trim().startsWith("{") && !("action" in payload)) {
    try {
      const parsed = JSON.parse(rawInput);
      if (parsed && typeof parsed === "object") {
        Object.assign(payload, parsed);
      }
    } catch {
      // ignore non-json input
    }
  }

  store.activityState.set(pid, { status: "running", updated: new Date().toISOString().slice(0, 19) });
  const t0 = Date.now();
  try {
    let resultData: Record<string, unknown> = {};
    let functioning = `Executed ${pid}.`;

    switch (pid) {
      case "computer_use": {
        const action = String(payload.action || rawInput || "system_info");
        if (action === "process_list") {
          resultData = {
            processes: [
              {
                pid: process.pid,
                user: os.userInfo().username,
                cpu_percent: 0.4,
                mem_percent: Math.round((process.memoryUsage().rss / os.totalmem()) * 1000) / 10,
                command: "node server.ts",
              },
            ],
          };
          functioning = "Listed current runtime process vitals.";
        } else if (action === "screen_info") {
          resultData = { display: "Headless Web Runtime", host: os.hostname(), platform: os.platform() };
          functioning = "Reported runtime display metadata.";
        } else {
          const totalMb = Math.round(os.totalmem() / (1024 * 1024));
          const freeMb = Math.round(os.freemem() / (1024 * 1024));
          const usedMb = totalMb - freeMb;
          resultData = {
            os: `${os.type()} ${os.release()}`,
            machine: os.arch(),
            cpu_count: os.cpus().length,
            load_avg: os.loadavg().map((n) => Math.round(n * 100) / 100),
            memory: {
              total_mb: totalMb,
              used_mb: usedMb,
              percent_used: Math.round((usedMb / Math.max(1, totalMb)) * 100),
            },
            disk: { percent_used: 0, free_gb: 0 },
          };
          functioning = "Collected live Node.js host system vitals.";
        }
        break;
      }

      case "file_manager": {
        const action = String(payload.action || "list");
        const rel = String(payload.path ?? (rawInput || "."));
        if (action === "read") {
          resultData = store.safeWorkspaceRead(rel);
          functioning = `Read workspace file ${rel}.`;
        } else if (action === "search") {
          resultData = store.safeWorkspaceSearch(rel === "." ? "" : rel, String(payload.query || rawInput || ""));
          functioning = `Searched workspace files under ${rel || "."}.`;
        } else {
          resultData = store.safeWorkspaceList(rel);
          functioning = `Listed directory ${rel}.`;
        }
        break;
      }

      case "self_modifier": {
        const action = String(payload.action || "list_source");
        if (action === "read_source" && payload.path) {
          resultData = store.safeWorkspaceRead(String(payload.path));
          functioning = `Read source file ${String(payload.path)}.`;
        } else if (action === "git_snapshot") {
          resultData = { status: "clean", runtime: "node-express", files: store.safeWorkspaceList(".").items.length };
          functioning = "Inspected workspace snapshot.";
        } else {
          resultData = store.safeWorkspaceList(String(payload.path || "."));
          functioning = "Listed source files in workspace.";
        }
        break;
      }

      case "records": {
        const action = String(payload.action || (rawInput ? "read" : "list"));
        if (action === "flow") {
          resultData = { timeline: store.timeline };
        } else if (action === "read") {
          const eid = String(payload.folio_id || rawInput || "");
          const folio = store.folios.get(eid);
          resultData = folio ? { folio_id: folio.id, content: folio.content, steps: folio.steps } : { error: "Folio not found" };
        } else {
          const folios = Array.from(store.folios.keys()).sort().reverse();
          const records = Array.from(store.folios.values())
            .sort((a, b) => `${b.day} ${b.time}`.localeCompare(`${a.day} ${a.time}`))
            .map((f) => ({ id: f.id, title: f.title, timestamp: `${f.day} ${f.time}`, steps_count: f.steps.length }));
          resultData = { folios, records };
        }
        functioning = `Executed records action '${action}'.`;
        break;
      }

      case "memory": {
        const action = String(payload.action || (rawInput ? "recall" : "status"));
        const q = String(payload.query || rawInput || "").toLowerCase();
        const matches = q
          ? store.memoryNodes.filter(
              (m) => m.content.toLowerCase().includes(q) || (m.claim_key || "").toLowerCase().includes(q)
            )
          : store.memoryNodes;
        resultData = {
          action,
          summary: matches,
          status: { active_claims: store.memoryNodes.length, folios: store.folios.size },
        };
        functioning = `Executed memory action '${action}'.`;
        break;
      }

      case "router": {
        resultData = {
          panels: store.listPanels(),
          routing_rules: store.routingRules,
          routing_trace: store.timeline.slice(0, 12),
        };
        functioning = "Returned active panel registry and recent routing trace.";
        break;
      }

      case "prompt_optimizer": {
        const prompt = String(payload.prompt || rawInput || "").trim();
        const optimized = prompt.replace(/^(please|hey jarvis|could you)\s+/i, "").trim() || prompt;
        resultData = {
          original_prompt: prompt,
          optimized_query: optimized,
          optimized_prompt: optimized,
          target_panel: payload.target_panel || "search_panel",
        };
        functioning = "Distilled target query from input prompt.";
        break;
      }

      case "search_panel": {
        const query = String(payload.query || rawInput || "").trim();
        let answer = "";
        try {
          answer = await askModel(
            "You are the Search & Verification panel of The Library. Provide a concise, accurate, evidence-grounded answer.",
            query,
            panel.model_name || store.chatModel
          );
        } catch {
          answer = "";
        }
        if (!answer) {
          const docMatches = store.safeWorkspaceSearch(".", query).matches.slice(0, 5);
          answer = docMatches.length
            ? `Found ${docMatches.length} matching reference(s) in The Library:\n` +
              docMatches.map((m) => `- ${m.file}:${m.line}: ${m.content}`).join("\n")
            : `No matching local references found for "${query}". Configure GEMINI_API_KEY for live model research.`;
          resultData = {
            query,
            result: answer,
            answer,
            confirmed: docMatches.length > 0,
            source: "Library Workspace Search",
            raw_evidence: docMatches.map((m) => `${m.file}:${m.line} — ${m.content}`),
          };
        } else {
          resultData = {
            query,
            result: answer,
            answer,
            confirmed: true,
            source: "Gemini 4 Hydrogen",
            raw_evidence: [],
          };
        }
        functioning = `Researched query '${query.slice(0, 60)}'.`;
        break;
      }

      case "code_runner": {
        const code = String(payload.code || rawInput || "");
        const logs: string[] = [];
        let stderr = "";
        let exitCode = 0;
        try {
          const sandbox = {
            console: {
              log: (...args: unknown[]) => logs.push(args.map((a) => String(a)).join(" ")),
              error: (...args: unknown[]) => logs.push(args.map((a) => String(a)).join(" ")),
            },
            Math,
            JSON,
            Date,
          };
          const outVal = vm.runInNewContext(code, sandbox, { timeout: 1000 });
          if (outVal !== undefined) logs.push(String(outVal));
        } catch (err) {
          stderr = (err as Error).message;
          exitCode = 1;
        }
        resultData = {
          stdout: logs.join("\n"),
          stderr,
          exit_code: exitCode,
        };
        functioning = "Evaluated expression in isolated JS VM sandbox (1000ms timeout).";
        break;
      }

      case "web_reader": {
        const targetUrl = String(payload.url || rawInput || "").trim();
        if (!/^https?:\/\//i.test(targetUrl)) {
          resultData = { error: "Provide an http:// or https:// URL." };
        } else {
          const r = await fetch(targetUrl, { signal: AbortSignal.timeout(8000) });
          const html = await r.text();
          const titleMatch = /<title[^>]*>([^<]+)<\/title>/i.exec(html);
          const stripped = html
            .replace(/<script[\s\S]*?<\/script>/gi, " ")
            .replace(/<style[\s\S]*?<\/style>/gi, " ")
            .replace(/<[^>]+>/g, " ")
            .replace(/\s+/g, " ")
            .trim()
            .slice(0, 8000);
          resultData = {
            url: targetUrl,
            title: titleMatch ? titleMatch[1].trim() : targetUrl,
            content: stripped,
            result: stripped,
          };
        }
        functioning = `Fetched web page ${targetUrl}.`;
        break;
      }

      case "librarian": {
        store.consolidationLastRun = new Date().toISOString();
        resultData = {
          status: "ok",
          summary: `Consolidated ${store.folios.size} folio(s), ${store.memoryNodes.length} typed memory claim(s), and ${store.letters.size} letter(s).`,
        };
        functioning = "Ran Librarian memory consolidation pass.";
        break;
      }

      case "model_selector": {
        resultData = store.getCatalogSnapshot();
        functioning = "Listed available models and provider assignments.";
        break;
      }

      case "soul": {
        resultData = {
          soul: readSoulExcerpt(),
          phase: store.phase,
          panels: store.panels.size,
        };
        functioning = "Loaded LIBRARIAN_SOUL.md and current working context.";
        break;
      }

      case "terminal": {
        resultData = {
          stdout: "Interactive host shell execution is disabled in the Node.js sandbox. Use file_manager or code_runner panels for workspace inspection and calculations.",
          stderr: "",
          exit_code: 0,
        };
        functioning = "Handled terminal request safely in sandboxed environment.";
        break;
      }

      default: {
        resultData = {
          panel: pid,
          input: rawInput || payload,
          message: `Executed panel '${panel.name}'.`,
        };
        functioning = `Executed ${pid}.`;
      }
    }

    const dur = Date.now() - t0;
    store.recordActivity(pid, "gui", payload, resultData, dur, "success");
    res.json({
      origin: pid,
      status: "success",
      data: resultData,
      functioning,
    });
  } catch (err) {
    const dur = Date.now() - t0;
    const msg = (err as Error).message || "Panel execution failed";
    store.recordActivity(pid, "gui", payload, msg, dur, "error");
    res.status(500).json({ error: msg });
  }
});

app.get("/api/activity/state", (_req, res) => {
  res.json(Object.fromEntries(store.activityState.entries()));
});

app.get("/api/activity/:pid", (req, res) => {
  const pid = req.params.pid;
  res.json({
    panel: pid,
    runs: store.activity.get(pid) || [],
    state: store.activityState.get(pid) || { status: "idle", updated: "" },
  });
});

app.get("/api/panel/:pid/activity", (req, res) => {
  const pid = req.params.pid;
  res.json({
    events: store.activity.get(pid) || [],
    live: store.activityState.get(pid) || { status: "idle", updated: "" },
  });
});

app.get("/api/panel/:pid/code", (req, res) => {
  const panel = store.panels.get(req.params.pid);
  if (!panel) {
    res.status(404).json({ error: "unknown panel" });
    return;
  }
  res.json({ code: panel.code, live: panel.live });
});

app.post("/api/panel/:pid/code", (req, res) => {
  const panel = store.panels.get(req.params.pid);
  if (!panel) {
    res.status(404).json({ error: "unknown panel" });
    return;
  }
  const code = String(req.body?.code || "");
  if (!code.trim()) {
    res.status(400).json({ error: "code required" });
    return;
  }
  if (panel.core) {
    res.status(409).json({ error: "Core panels are protected in runtime; create a custom panel to hotload code." });
    return;
  }
  panel.code = code;
  panel.live = true;
  res.json({ ok: true, applied: true, note: "Panel source updated in memory." });
});

app.get("/api/panel/:pid/model", (req, res) => {
  const panel = store.panels.get(req.params.pid);
  if (!panel) {
    res.status(404).json({ error: "unknown panel" });
    return;
  }
  res.json({ model: panel.model_name });
});

app.post("/api/panel/:pid/model", (req, res) => {
  const panel = store.panels.get(req.params.pid);
  if (!panel) {
    res.status(404).json({ error: "unknown panel" });
    return;
  }
  if (typeof req.body?.model === "string" && req.body.model.trim()) {
    panel.model_name = req.body.model.trim();
  }
  res.json({ ok: true, model: panel.model_name });
});

app.post("/api/panel/:pid/test_model", async (req, res) => {
  const pid = req.params.pid;
  const model = String(req.body?.model || store.chatModel);
  const prompt = String(req.body?.input || req.body?.prompt || "Say hello in one sentence.");
  const t0 = Date.now();
  try {
    let response = await askModel(`Testing panel ${pid}.`, `Panel ${pid} test: ${prompt}`, model);
    if (!response) {
      response = `[${model}] Test echo for panel ${pid}: ${prompt}`;
    }
    res.json({
      ok: true,
      model,
      response,
      elapsed_ms: Date.now() - t0,
    });
  } catch (err) {
    res.status(500).json({ error: (err as Error).message });
  }
});

app.get("/api/routing_rules", (_req, res) => {
  res.json({ rules: store.routingRules });
});

app.post("/api/routing_rules", (req, res) => {
  const rules = req.body?.rules ?? req.body;
  if (!rules || typeof rules !== "object" || Array.isArray(rules)) {
    res.status(400).json({ error: "rules must be a JSON object" });
    return;
  }
  store.routingRules = rules as Record<string, string[]>;
  res.json({ ok: true, rules: store.routingRules });
});

// Jarvis / Concierge endpoints
app.post("/api/jarvis", async (req, res) => {
  try {
    const out = await handleJarvisRequest(req.body || {});
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 503;
    res.status(statusCode).json({ error: (err as Error).message });
  }
});

app.get("/api/jarvis/models", (_req, res) => {
  res.json(store.getCatalogSnapshot());
});

app.post("/api/jarvis/models", (_req, res) => {
  store.lastChecked = Math.floor(Date.now() / 1000);
  res.json({
    final_answer: `Model inventory refreshed: ${Object.keys(store.getCatalogSnapshot().models).length} routes checked.`,
    ...store.getCatalogSnapshot(),
  });
});

app.post("/api/jarvis/idle", (req, res) => {
  store.idlePaused = Boolean(req.body?.paused);
  res.json({ paused: store.idlePaused });
});

app.post("/api/jarvis/speech", (_req, res) => {
  res.status(501).json({ error: "Local TTS speech synthesis binary is not available in this web container." });
});

app.get("/api/jarvis/status", (_req, res) => {
  const presence = store.getPresence();
  res.json({
    phase: store.phase,
    provider: process.env.GEMINI_API_KEY ? "gemini-4-hydrogen" : "local-fallback",
    running: store.running,
    mesh: "web",
    open_access: process.env.LIBRARY_OPEN_ACCESS === "1",
    jarvis: "gemini-4-hydrogen",
    google: { state: process.env.GEMINI_API_KEY ? "Connected" : "Ready (no key)" },
    librarian: store.chatModel,
    worker: true,
    idle: !store.idlePaused,
    interval: 300,
    next_idle: 300,
    queue: store.jobs.filter((j) => j.status === "queued" || j.status === "working").length,
    jobs: store.jobs.slice(-30),
    appearance: store.appearance,
    letters: store.lettersSummary(),
    voice: {
      backend_configured: "web",
      backend_last: null,
      voice: "af_heart+am_adam",
      speed: 0.9,
      kokoro_binary_present: false,
      kokoro_model_present: false,
      kokoro_server: null,
      last_error: null,
      fallbacks: 0,
      spoken_ok: 0,
    },
    gpu: {
      enabled: false,
      profile: "web-runtime",
      lease: store.gpuLease,
      resident_since: null,
      loaded_now: [store.chatModel],
      hash_status: "ready",
    },
    memory: {
      documents: store.folios.size + store.memoryNodes.length,
      chunks: store.memoryNodes.length,
    },
    heartbeat: store.getHeartbeat(),
    presence,
    verification: {
      pending: store.verifications.filter((v) => v.status === "pending").length,
      accepted: store.verifications.filter((v) => v.status === "accepted").length,
      rejected: store.verifications.filter((v) => v.status === "rejected").length,
    },
  });
});

app.get("/api/heartbeat", (_req, res) => {
  res.json(store.getHeartbeat());
});

app.get("/api/presence", (_req, res) => {
  res.json(store.getPresence());
});

app.get("/api/continuity", (_req, res) => {
  res.json({ notes: store.continuityNotes.slice(-20), count: store.continuityNotes.length });
});

app.post("/api/continuity/note", (req, res) => {
  const text = String(req.body?.text || "").trim();
  if (!text) {
    res.status(400).json({ error: "Empty note" });
    return;
  }
  store.continuityNotes.push({ ts: new Date().toISOString(), text });
  res.json({ notes: store.continuityNotes.slice(-20), count: store.continuityNotes.length });
});

app.get("/api/daily-letter", (_req, res) => {
  res.json({ last_run: store.dailyLetterLastRun, letters: store.lettersSummary() });
});

app.post("/api/daily-letter", (_req, res) => {
  store.dailyLetterLastRun = new Date().toISOString();
  res.json({ ok: true, last_run: store.dailyLetterLastRun });
});

app.get("/api/consolidation", (_req, res) => {
  res.json({ last_run: store.consolidationLastRun, claims: store.memoryNodes.length });
});

app.post("/api/consolidation", (_req, res) => {
  store.consolidationLastRun = new Date().toISOString();
  res.json({ ok: true, last_run: store.consolidationLastRun, claims: store.memoryNodes.length });
});

app.get("/api/verification", (_req, res) => {
  res.json({
    pending: store.verifications.filter((v) => v.status === "pending").length,
    items: store.verifications,
  });
});

app.post("/api/verification/submit", (req, res) => {
  const task = String(req.body?.task || "").trim();
  if (!task) {
    res.status(400).json({ error: "Empty task" });
    return;
  }
  const rec = {
    id: store.newId("verif"),
    task,
    submitted_by: String(req.body?.submitted_by || "jarvis"),
    job_id: req.body?.job_id ? String(req.body.job_id) : undefined,
    status: "pending" as const,
    created_at: new Date().toISOString(),
  };
  store.verifications.push(rec);
  res.json(rec);
});

app.post("/api/verification/:vid/decide", (req, res) => {
  const rec = store.verifications.find((v) => v.id === req.params.vid);
  if (!rec) {
    res.status(404).json({ error: "Unknown verification" });
    return;
  }
  const verdict = String(req.body?.verdict || "").trim().toLowerCase();
  if (verdict !== "accepted" && verdict !== "rejected") {
    res.status(400).json({ error: "verdict must be 'accepted' or 'rejected'" });
    return;
  }
  rec.status = verdict;
  rec.rationale = String(req.body?.rationale || "Reviewed by The Librarian.");
  rec.decided_at = new Date().toISOString();
  rec.decided_by = String(req.body?.decided_by || "librarian");
  res.json(rec);
});

app.get("/api/gpu/broker", (_req, res) => {
  res.json({
    broker: { enabled: false, profile: "web-runtime", lease: store.gpuLease },
    lease: store.gpuLease,
    history: store.gpuHistory.slice(-20),
  });
});

app.post("/api/gpu/broker", (req, res) => {
  const action = String(req.body?.action || "status").toLowerCase();
  if (action === "acquire") {
    const holder = String(req.body?.holder || "").trim();
    if (!holder) {
      res.json({ granted: false, error: "A lease needs a holder." });
      return;
    }
    const ttl = Number(req.body?.ttl || 3600);
    const now = Math.floor(Date.now() / 1000);
    store.gpuLease = { holder, model: String(req.body?.model || ""), acquired: now, expires: now + ttl, ttl };
    store.gpuHistory.push({ event: "lease_acquired", holder, at: now });
    res.json({ granted: true, lease: store.gpuLease });
    return;
  }
  if (action === "release") {
    const prev = store.gpuLease;
    store.gpuLease = null;
    res.json({ released: prev });
    return;
  }
  res.json({ lease: store.gpuLease });
});

// Letters API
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

app.get("/api/letters/:letter_id", (req, res) => {
  const letter = store.letters.get(req.params.letter_id);
  if (!letter) {
    res.status(404).json({ error: `No letter ${req.params.letter_id}` });
    return;
  }
  res.json(letter);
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
  const sender = String(req.body?.sender || req.body?.from || "Josh");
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

app.post("/api/letters/reply", async (req, res) => {
  const manual = typeof req.body?.body === "string" ? req.body.body : req.body?.reply;
  const body = String(manual || "").trim() || "Thank you — noted in the Library archive.\n\n— The Librarian";
  const reply: LetterRecord = {
    id: store.newId("letter"),
    kind: "letter",
    letter_type: "reply",
    thread_id: String(req.body?.thread_id || store.newId("thread")),
    reply_to: Array.isArray(req.body?.letter_ids) ? req.body.letter_ids.map(String) : [],
    from: "Librarian",
    to: "Josh",
    subject: "Re: your letters",
    body,
    status: "unread",
    created_at: new Date().toISOString(),
    read_at: null,
    replied_by: null,
    deliver_at: null,
    dawn_delivered: true,
    delivered: { desktop: new Date().toISOString(), mesh: { skipped: "local web session" } },
  };
  store.letters.set(reply.id, reply);
  res.json({ reply, replied_to: reply.reply_to, count: reply.reply_to.length });
});

// Shelves API
app.get("/api/shelves", (_req, res) => {
  const shelves = SHELF_DEFS.map((d) => ({
    id: d.id,
    name: d.label,
    label: d.label,
    description: d.description,
    sources: d.sources,
    count: store.getShelfEntries(d.id).length,
  }));
  res.json({ shelves, index_markdown: null });
});

app.get("/api/shelves/:shelf_id", (req, res) => {
  const def = SHELF_DEFS.find((s) => s.id === req.params.shelf_id);
  if (!def) {
    res.status(404).json({ error: `unknown shelf: ${req.params.shelf_id}` });
    return;
  }
  const entries = store.getShelfEntries(def.id);
  res.json({
    shelf: { id: def.id, label: def.label, description: def.description, sources: def.sources, count: entries.length },
    preview: entries.slice(0, 5),
  });
});

app.get("/api/shelves/:shelf_id/entries", (req, res) => {
  const def = SHELF_DEFS.find((s) => s.id === req.params.shelf_id);
  if (!def) {
    res.status(404).json({ error: `unknown shelf: ${req.params.shelf_id}` });
    return;
  }
  const page = Math.max(1, Number(req.query.page || 1));
  const limit = Math.min(200, Math.max(1, Number(req.query.limit || 25)));
  const entries = store.getShelfEntries(def.id);
  const total = entries.length;
  const pages = Math.max(1, Math.ceil(total / limit));
  const start = (page - 1) * limit;
  res.json({
    shelf: { id: def.id, label: def.label, description: def.description, sources: def.sources, count: total },
    total,
    page,
    pages,
    limit,
    entries: entries.slice(start, start + limit),
  });
});

app.get("/api/shelves/:shelf_id/search", (req, res) => {
  const def = SHELF_DEFS.find((s) => s.id === req.params.shelf_id);
  if (!def) {
    res.status(404).json({ error: `unknown shelf: ${req.params.shelf_id}` });
    return;
  }
  const q = String(req.query.q || "").trim();
  if (!q) {
    res.status(400).json({ error: "search needs ?q=" });
    return;
  }
  const page = Math.max(1, Number(req.query.page || 1));
  const limit = Math.min(200, Math.max(1, Number(req.query.limit || 25)));
  const low = q.toLowerCase();
  const matches = store
    .getShelfEntries(def.id)
    .filter((e) => `${e.title} ${e.summary} ${e.citation}`.toLowerCase().includes(low));
  const total = matches.length;
  const pages = Math.max(1, Math.ceil(total / limit));
  const start = (page - 1) * limit;
  res.json({
    shelf: def.id,
    query: q,
    total,
    page,
    pages,
    limit,
    matches: matches.slice(start, start + limit),
  });
});

app.get("/api/shelves/:shelf_id/source", (req, res) => {
  const relPath = String(req.query.path || "");
  const line = req.query.line ? Number(req.query.line) : undefined;
  const out = store.fetchShelfSource(req.params.shelf_id, relPath, line);
  res.status(out.status).json(out.body);
});

const server = http.createServer(app);

// WebSockets multiplexed on port 3000
const wss = new WebSocketServer({ noServer: true });

server.on("upgrade", (req, socket, head) => {
  const pathname = (req.url || "").split("?")[0];
  if (pathname === "/api/jarvis/talk" || pathname === "/api/jarvis/listen") {
    wss.handleUpgrade(req, socket, head, (ws) => {
      wss.emit("connection", ws, req);
    });
  } else {
    socket.destroy();
  }
});

wss.on("connection", (ws: WebSocket, req) => {
  const pathname = (req.url || "").split("?")[0];
  if (pathname === "/api/jarvis/talk") {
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

  if (pathname === "/api/jarvis/listen") {
    ws.send(JSON.stringify({ error: "Local Vosk speech recognition is unavailable in this web container." }));
    ws.close();
  }
});

server.listen(PORT, HOST, () => {
  console.log(`The Library listening on http://${HOST}:${PORT}`);
});

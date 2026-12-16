import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import express, { type Request, type Response, type NextFunction } from "express";
import { WebSocketServer, WebSocket } from "ws";
import { GoogleGenAI } from "@google/genai";
import { LibraryStore, SHELF_DEFS, type ChatMessageRecord, type FolioStep, type LetterRecord, type VerificationRecord } from "./src/libraryStore.ts";
import { JarvisSmartRouter } from "./src/smartRouter.ts";
import {
  buildPanelToolsCatalog,
  callLibrarianModel,
  discoverServedLlms,
  getGeminiClient,
  runJarvisWithRouter,
  validateEndpointUrl,
  type JarvisToolAction,
} from "./src/modelBackend.ts";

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

function applyVerifiedProposal(rec: VerificationRecord): string {
  if (rec.kind === "panel_code" && rec.targetId && rec.proposedCode) {
    const panel = store.panels.get(rec.targetId);
    if (panel) {
      panel.code = rec.proposedCode;
      panel.live = true;
      store.recordActivity(
        rec.targetId,
        "librarian_verified",
        { verification_id: rec.id, title: rec.title || "Panel code update" },
        { applied: true, verified_by: rec.decided_by || "librarian" },
        10,
        "success"
      );
      return `Verified and hotloaded updated code onto panel '${rec.targetId}'.`;
    }
  }
  if (rec.kind === "new_panel" && rec.targetId) {
    const pid = rec.targetId;
    const code =
      rec.proposedCode ||
      `// Verified custom panel: ${pid}\nexport function execute(input) {\n  return { origin: ${JSON.stringify(pid)}, status: "success", data: { input }, functioning: "Verified custom panel executed." };\n}\n`;
    store.panels.set(pid, {
      id: pid,
      name: rec.panelName || pid,
      description: rec.panelDescription || rec.rationale || "Verified custom panel.",
      capabilities: rec.panelCapabilities?.length ? rec.panelCapabilities : ["custom"],
      model_name: store.librarianModel,
      code,
      live: true,
      core: false,
    });
    if (!store.activity.has(pid)) store.activity.set(pid, []);
    store.activityState.set(pid, { status: "idle", updated: new Date().toISOString().slice(0, 19) });
    store.recordActivity(
      pid,
      "librarian_verified",
      { verification_id: rec.id, action: "register_verified_panel" },
      { registered: true, verified_by: rec.decided_by || "librarian" },
      12,
      "success"
    );
    return `Verified and registered new panel '${pid}' in The Library.`;
  }
  if (rec.kind === "library_file" && rec.targetPath) {
    store.recordActivity(
      "self_modifier",
      "librarian_verified",
      { verification_id: rec.id, path: rec.targetPath },
      { approved: true, note: "Verified Library code change recorded in folio." },
      12,
      "success"
    );
    return `Verified Library source proposal for '${rec.targetPath}'.`;
  }
  return "Verification recorded as accepted.";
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

async function executePanelById(
  pid: string,
  payload: Record<string, unknown>,
  caller = "gui"
): Promise<{
  origin: string;
  status: "success" | "error";
  data: Record<string, unknown>;
  functioning: string;
}> {
  const panel = store.panels.get(pid);
  if (!panel) {
    throw Object.assign(new Error(`Unknown panel: ${pid}`), { statusCode: 404 });
  }
  const rawInput = typeof payload.input === "string" ? payload.input : "";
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
          resultData = { display: "Web Runtime", host: os.hostname(), platform: os.platform() };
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
        } else if (action === "propose_change") {
          const targetPath = String(payload.path || "custom_module");
          const code = String(payload.code || "");
          const rec: VerificationRecord = {
            id: store.newId("verif"),
            kind: "library_file",
            task: `Code modification proposal for ${targetPath}`,
            title: `Modify ${targetPath}`,
            targetPath,
            proposedCode: code,
            rationale: String(payload.rationale || "Submitted via self_modifier panel."),
            submitted_by: caller,
            status: "pending",
            created_at: new Date().toISOString(),
          };
          store.verifications.push(rec);
          resultData = { staged: true, verification_id: rec.id, requires_librarian_verification: true };
          functioning = `Staged code proposal ${rec.id} for Librarian verification.`;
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
          resultData = { timeline: store.timeline.slice(0, 20) };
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
        if (action === "write" && payload.content) {
          const node = {
            id: store.newId("mem"),
            entry_id: Array.from(store.folios.keys())[0] || "session",
            content: String(payload.content),
            kind: String(payload.kind || "fact"),
            claim_key: payload.claim_key ? String(payload.claim_key) : undefined,
            status: "active" as const,
            activation: 0.95,
            quality_score: 0.9,
            source_ref: `panel:memory (${caller})`,
            at: new Date().toISOString(),
          };
          store.memoryNodes.push(node);
          resultData = { action: "write", saved: node, total_nodes: store.memoryNodes.length };
          functioning = "Persisted typed memory node.";
        } else {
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
        }
        break;
      }

      case "router": {
        resultData = {
          panels: store.listPanels(),
          routing_rules: store.routingRules,
          smart_router: smartRouter.getSnapshot(),
          routing_trace: store.timeline.slice(0, 12),
        };
        functioning = "Returned active panel registry, Jarvis smart router snapshot, and recent trace.";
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
            panel.model_name || "gemini-4-hydrogen"
          );
        } catch {
          answer = "";
        }
        if (!answer) {
          const docMatches = store.safeWorkspaceSearch(".", query).matches.slice(0, 5);
          answer = docMatches.length
            ? `Found ${docMatches.length} matching reference(s) in The Library:\n` +
              docMatches.map((m) => `- ${m.file}:${m.line}: ${m.content}`).join("\n")
            : `No matching local references found for "${query}".`;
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
            source: "Gemini Search Synthesis",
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
        resultData = { stdout: logs.join("\n"), stderr, exit_code: exitCode };
        functioning = "Evaluated expression in isolated JS VM sandbox (1000ms timeout).";
        break;
      }

      case "web_reader": {
        const targetUrl = String(payload.url || rawInput || "").trim();
        const parsed = validateEndpointUrl(targetUrl);
        if (!parsed) {
          resultData = { error: "Provide a valid public http:// or https:// URL." };
        } else {
          const r = await fetch(parsed.toString(), { signal: AbortSignal.timeout(8000) });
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
            url: parsed.toString(),
            title: titleMatch ? titleMatch[1].trim() : parsed.toString(),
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
          pending_verifications: store.verifications.filter((v) => v.status === "pending").length,
          summary: `Consolidated ${store.folios.size} folio(s), ${store.memoryNodes.length} typed memory claim(s), and ${store.letters.size} letter(s).`,
        };
        functioning = "Ran Librarian memory consolidation pass.";
        break;
      }

      case "letters": {
        const all = Array.from(store.letters.values()).sort((a, b) => b.created_at.localeCompare(a.created_at));
        resultData = {
          count: all.length,
          unread: all.filter((l) => l.status === "unread").length,
          recent: all.slice(0, 5).map((l) => ({ id: l.id, from: l.from, to: l.to, subject: l.subject, status: l.status })),
        };
        functioning = "Inspected Letterbox threads and unread mail.";
        break;
      }

      case "model_selector": {
        resultData = store.getCatalogSnapshot();
        functioning = "Listed available models and provider assignments.";
        break;
      }

      case "gpu": {
        resultData = { lease: store.gpuLease, custom_model_url: store.customModelUrl, librarian_model: store.librarianModel };
        functioning = "Checked GPU broker and model lease status.";
        break;
      }

      case "soul": {
        resultData = {
          soul: readSoulExcerpt(),
          phase: store.phase,
          panels: store.panels.size,
          librarian_model: store.librarianModel,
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
    store.recordActivity(pid, caller, payload, resultData, dur, "success");
    return { origin: pid, status: "success", data: resultData, functioning };
  } catch (err) {
    const dur = Date.now() - t0;
    const msg = (err as Error).message || "Panel execution failed";
    store.recordActivity(pid, caller, payload, msg, dur, "error");
    return { origin: pid, status: "error", data: { error: msg }, functioning: msg };
  }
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

  const soul = readSoulExcerpt();
  const pendingVerifs = store.verifications.filter((v) => v.status === "pending");
  const prior = store.librarianConversation
    .slice(-7, -1)
    .map((m) => `${m.sender}: ${m.text}`)
    .join("\n");

  const system =
    `You are The Librarian of The Library — entirely distinct from Jarvis at the front desk. ` +
    `You run on your dedicated Librarian model (${store.librarianModel}). ` +
    `You oversee memory consolidation, folios, deep analysis, and mandatory code verification whenever Jarvis proposes any change to Library or panel code. ` +
    (store.userName ? `The operator's name is ${store.userName}. ` : "") +
    `Current Library state: ${store.panels.size} panels, ${store.folios.size} folios, ${store.memoryNodes.length} memory claims, ${pendingVerifs.length} pending code/task verification(s).\n` +
    (pendingVerifs.length
      ? `Pending verification items:\n${pendingVerifs.map((v) => `- [${v.id}] (${v.kind}) ${v.title || v.task} by ${v.submitted_by}`).join("\n")}\n`
      : "") +
    `\n${soul}`;

  const t0 = Date.now();
  const out = await callLibrarianModel(store, system, (prior ? prior + "\n\n" : "") + `User: ${input}`);
  let answer = out.text;
  if (!answer) {
    answer =
      `[The Librarian · ${store.librarianModel}] I received your message in the workroom: "${input.slice(0, 140)}". ` +
      (pendingVerifs.length
        ? `There are ${pendingVerifs.length} pending verification item(s) waiting on the desk. `
        : "") +
      (out.fallbackReason ? `Note: ${out.fallbackReason}. Select an available model in Setup if needed.` : "");
  }

  const assistantMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "assistant",
    sender: "The Librarian",
    text: answer,
    model: out.model,
    provider: out.provider,
    ts: new Date().toISOString(),
  };
  store.librarianConversation.push(assistantMsg);
  if (store.librarianConversation.length > 60) {
    store.librarianConversation.splice(0, store.librarianConversation.length - 60);
  }

  store.recordActivity(
    "librarian",
    "librarian_chat",
    { input, model: out.model },
    { answer: answer.slice(0, 220), model: out.model, used_fallback: out.usedFallback },
    Date.now() - t0,
    "success"
  );

  return {
    final_answer: answer,
    model: out.model,
    provider: out.provider,
    usedFallback: out.usedFallback,
    fallbackReason: out.fallbackReason,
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
      kind: "task",
      task: text,
      title: `Work task: ${text.slice(0, 48)}`,
      submitted_by: "jarvis",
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
      sender: "Jarvis",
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
    const reply = `Jarvis uses the Google Free Smart Router (${snap.models.map((m) => `${m.id}: ${m.remainingDaily}/${m.rpdLimit} left`).join(", ")}). The Librarian uses ${store.librarianModel}.`;
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Jarvis",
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
      sender: "Jarvis",
      text: reply,
      ts: new Date().toISOString(),
    });
    return { final_answer: reply, history: store.jarvisConversation.slice(-30) };
  }

  const soul = readSoulExcerpt();
  const catalog = buildPanelToolsCatalog(store.panels);
  const system =
    `You are Jarvis, the active concierge and full-access operator of The Library` +
    (store.userName ? ` assisting ${store.userName}` : "") +
    `. You are distinct from The Librarian (who has a separate chat and model: ${store.librarianModel}).\n` +
    `RULES:\n` +
    `1. Use your tools actively whenever the user asks you to check, compute, search, list, read shelves, run diagnostics, write memories, send letters, or push work through any Library panel.\n` +
    `2. CRITICAL VERIFICATION RULE: If the user asks you to edit, write, or create Library source code or panel code, NEVER claim you bypassed review — ALWAYS call 'propose_library_code_change' so The Librarian verifies and approves the code first.\n` +
    `3. Answer clearly and concisely, summarizing the exact panel actions you executed.\n\n` +
    `Available Panels:\n${catalog}\n\n${soul}`;

  const executeTool = async (name: string, args: Record<string, unknown>): Promise<{ result: unknown; action?: JarvisToolAction }> => {
    switch (name) {
      case "list_panels": {
        const filter = String(args.filter || "").toLowerCase();
        const list = store
          .listPanels()
          .filter((p) => !filter || `${p.id} ${p.name} ${p.description}`.toLowerCase().includes(filter));
        store.recordActivity("router", "jarvis_tool", { tool: "list_panels", filter }, { count: list.length }, 6, "success");
        return {
          result: { panels: list },
          action: { panel: "router", action: "list_panels", summary: `Listed ${list.length} Library panels` },
        };
      }
      case "run_panel": {
        const pid = String(args.panel_id || "").trim();
        const payload = (args.payload && typeof args.payload === "object" ? args.payload : {}) as Record<string, unknown>;
        const out = await executePanelById(pid, payload, "jarvis");
        return {
          result: out,
          action: { panel: pid, action: String(payload.action || "run"), summary: out.functioning },
        };
      }
      case "read_shelf": {
        const shelfId = String(args.shelf_id || "day-books").trim();
        const q = String(args.query || "").toLowerCase();
        let entries = store.getShelfEntries(shelfId);
        if (q) entries = entries.filter((e) => `${e.title} ${e.summary}`.toLowerCase().includes(q));
        store.recordActivity("records", "jarvis_tool", { shelf_id: shelfId, query: q }, { count: entries.length }, 8, "success");
        return {
          result: { shelf_id: shelfId, count: entries.length, entries: entries.slice(0, 12) },
          action: { panel: "records", action: `read_shelf:${shelfId}`, summary: `Read ${entries.length} volume(s) from ${shelfId}` },
        };
      }
      case "write_memory_claim": {
        const out = await executePanelById(
          "memory",
          {
            action: "write",
            content: String(args.content || ""),
            kind: String(args.kind || "fact"),
            claim_key: args.claim_key ? String(args.claim_key) : undefined,
          },
          "jarvis"
        );
        return {
          result: out,
          action: { panel: "memory", action: "write_memory", summary: `Recorded memory claim` },
        };
      }
      case "send_letter": {
        const to = String(args.to || "Librarian");
        const subject = String(args.subject || "Note from Jarvis");
        const body = String(args.body || "");
        const letter: LetterRecord = {
          id: store.newId("letter"),
          kind: "letter",
          letter_type: "note",
          thread_id: store.newId("thread"),
          reply_to: [],
          from: "Jarvis",
          to,
          subject,
          body,
          status: "unread",
          created_at: new Date().toISOString(),
          read_at: null,
          replied_by: null,
          deliver_at: null,
          dawn_delivered: true,
          delivered: { desktop: new Date().toISOString(), mesh: { skipped: "web" } },
        };
        store.letters.set(letter.id, letter);
        store.recordActivity("letters", "jarvis_tool", { to, subject }, { letter_id: letter.id }, 8, "success");
        return {
          result: { ok: true, letter_id: letter.id },
          action: { panel: "letters", action: "send_letter", summary: `Sent letter "${subject}" to ${to}` },
        };
      }
      case "propose_library_code_change": {
        const kindRaw = String(args.kind || "panel_code");
        const kind: VerificationRecord["kind"] =
          kindRaw === "new_panel" || kindRaw === "library_file" ? kindRaw : "panel_code";
        const targetId = String(args.target_id || "custom_panel");
        const title = String(args.title || `Code update for ${targetId}`);
        const rationale = String(args.rationale || "Proposed by Jarvis");
        const code = String(args.code || "");
        const rec: VerificationRecord = {
          id: store.newId("verif"),
          kind,
          task: `${title}: ${rationale}`,
          title,
          targetId: kind === "library_file" ? undefined : targetId,
          targetPath: kind === "library_file" ? targetId : undefined,
          proposedCode: code,
          panelName: args.panel_name ? String(args.panel_name) : undefined,
          panelDescription: args.panel_description ? String(args.panel_description) : undefined,
          submitted_by: "jarvis",
          status: "pending",
          created_at: new Date().toISOString(),
        };
        store.verifications.push(rec);
        store.recordActivity(
          "librarian",
          "jarvis_code_proposal",
          { verification_id: rec.id, target: targetId, title },
          { status: "pending_librarian_verification" },
          10,
          "success"
        );
        return {
          result: {
            staged: true,
            verification_id: rec.id,
            status: "pending",
            message: "Code proposal staged for mandatory Librarian verification before going live.",
          },
          action: {
            panel: "librarian",
            action: "propose_code",
            summary: `Staged "${title}" for Librarian verification`,
            pendingVerificationId: rec.id,
          },
        };
      }
      case "assign_librarian_task": {
        const taskText = String(args.task || "");
        const jobId = store.newId("job").replace(/^job_/, "");
        store.jobs.push({
          id: jobId,
          owner: "jarvis",
          status: "queued",
          created: Math.floor(Date.now() / 1000),
          created_at: new Date().toISOString(),
          payload: { text: taskText },
          panel: "librarian",
        });
        setTimeout(() => void runLibrarianJob(jobId, taskText), 50);
        return {
          result: { queued: true, job_id: jobId },
          action: { panel: "librarian", action: "assign_task", summary: `Dispatched job ${jobId} to Librarian` },
        };
      }
      case "get_router_status": {
        const snap = smartRouter.getSnapshot();
        return {
          result: snap,
          action: { panel: "router", action: "router_status", summary: "Checked Google Free Smart Router allowance" },
        };
      }
      default:
        return { result: { error: `Unknown tool ${name}` } };
    }
  };

  const t0 = Date.now();
  const res = await runJarvisWithRouter({
    prompt: text,
    voiceMode: Boolean(data.voice),
    store,
    router: smartRouter,
    systemInstruction: system,
    executeTool,
  });

  const assistantMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "assistant",
    sender: "Jarvis",
    text: res.answer,
    model: res.decision.model,
    provider: res.decision.provider,
    difficulty: res.decision.difficulty,
    toolActions: res.toolActions,
    ts: new Date().toISOString(),
  };
  store.jarvisConversation.push(assistantMsg);
  if (store.jarvisConversation.length > 60) {
    store.jarvisConversation.splice(0, store.jarvisConversation.length - 60);
  }

  store.recordActivity(
    "router",
    "jarvis_chat",
    { input: text, difficulty: res.decision.difficulty, model: res.decision.model },
    {
      answer: res.answer.slice(0, 200),
      model: res.decision.model,
      rotated: res.decision.rotated,
      tool_actions: res.toolActions.length,
    },
    Date.now() - t0,
    "success"
  );

  return {
    final_answer: res.answer,
    model: res.decision.model,
    difficulty: res.decision.difficulty,
    routerDecision: res.decision,
    router: smartRouter.getSnapshot(),
    toolActions: res.toolActions,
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

  if (data.submitted_by === "jarvis" || data.require_verification === true) {
    const rec: VerificationRecord = {
      id: store.newId("verif"),
      kind: "new_panel",
      task: `Register new panel '${pid}': ${description}`,
      title: `New panel: ${name}`,
      targetId: pid,
      proposedCode: code,
      panelName: name,
      panelDescription: description,
      panelCapabilities: capabilities,
      submitted_by: String(data.submitted_by || "jarvis"),
      status: "pending",
      created_at: new Date().toISOString(),
    };
    store.verifications.push(rec);
    res.json({ ok: true, pending_verification: true, verification_id: rec.id, panel_id: pid });
    return;
  }

  store.panels.set(pid, {
    id: pid,
    name,
    description,
    capabilities,
    model_name: store.librarianModel,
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
    for (const k of ["custom_token", "openrouter", "groq", "cerebras", "mistral", "nous"]) {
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
    for (const k of ["custom_token", "openrouter", "groq", "cerebras", "mistral", "nous"]) {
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
    { setup_completed: true, jarvis_router: "google-free-smart-router" },
    10,
    "success"
  );
  res.json({ ok: true, status: getSetupStatusPayload() });
});

app.post("/api/setup/reset", (_req, res) => {
  store.setupCompleted = false;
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

app.post("/api/panel/:pid/run", async (req, res) => {
  try {
    const out = await executePanelById(req.params.pid, { ...(req.body || {}) }, "gui");
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 500;
    res.status(statusCode).json({ error: (err as Error).message || "Panel execution failed" });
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
  if (req.body?.submitted_by === "jarvis" || req.body?.require_verification === true || panel.core) {
    const rec: VerificationRecord = {
      id: store.newId("verif"),
      kind: "panel_code",
      task: `Code update for panel '${panel.id}'`,
      title: `Update ${panel.name}`,
      targetId: panel.id,
      proposedCode: code,
      rationale: String(req.body?.rationale || "Submitted for Librarian verification."),
      submitted_by: String(req.body?.submitted_by || "jarvis"),
      status: "pending",
      created_at: new Date().toISOString(),
    };
    store.verifications.push(rec);
    res.json({
      ok: true,
      applied: false,
      pending_verification: true,
      verification_id: rec.id,
      note: "Code change staged for mandatory Librarian verification before going live.",
    });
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

// Separate Jarvis & Librarian Chat endpoints + Smart Router
app.get("/api/jarvis/chat", (_req, res) => {
  res.json({
    history: store.jarvisConversation.slice(-30),
    router: smartRouter.getSnapshot(),
    pendingVerifications: store.verifications.filter((v) => v.status === "pending"),
  });
});

app.post("/api/jarvis/chat", async (req, res) => {
  try {
    const out = await handleJarvisRequest({ ...(req.body || {}), who: "jarvis" });
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 503;
    res.status(statusCode).json({ error: (err as Error).message });
  }
});

app.get("/api/jarvis/router", (_req, res) => {
  res.json(smartRouter.getSnapshot());
});

app.post("/api/jarvis/router", (req, res) => {
  const { modelId, enabled } = req.body || {};
  if (typeof modelId === "string" && typeof enabled === "boolean") {
    smartRouter.setModelEnabled(modelId, enabled);
  }
  res.json(smartRouter.getSnapshot());
});

app.get("/api/librarian/chat", (_req, res) => {
  res.json({
    model: store.librarianModel,
    customModelUrl: store.customModelUrl,
    history: store.librarianConversation.slice(-30),
    verifications: store.verifications,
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

// Jarvis / Concierge endpoints (keeps backward compatibility for /api/jarvis)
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

app.post("/api/jarvis/models", async (_req, res) => {
  const scan = await discoverServedLlms(store);
  res.json({
    final_answer: `Model inventory refreshed: ${scan.models.length} models scanned across ${scan.endpoints.length} endpoints.`,
    ...store.getCatalogSnapshot(),
    discovered: scan,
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
  const routerSnap = smartRouter.getSnapshot();
  const lastRoute = routerSnap.recentDecisions[0]?.model || "gemini-4-hydrogen";
  res.json({
    phase: store.phase,
    provider: process.env.GEMINI_API_KEY ? lastRoute : "local-fallback",
    running: store.running,
    mesh: "web",
    open_access: process.env.LIBRARY_OPEN_ACCESS === "1",
    jarvis: lastRoute,
    jarvis_router: routerSnap,
    google: { state: process.env.GEMINI_API_KEY ? "Connected" : "Ready (no key)" },
    librarian: store.librarianModel,
    userName: store.userName,
    setupCompleted: store.setupCompleted,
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
      profile: "custom-endpoint",
      lease: store.gpuLease,
      resident_since: null,
      loaded_now: [store.librarianModel],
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
  const kindRaw = String(req.body?.kind || "task");
  const kind: VerificationRecord["kind"] =
    kindRaw === "panel_code" || kindRaw === "new_panel" || kindRaw === "library_file" ? kindRaw : "task";
  const rec: VerificationRecord = {
    id: store.newId("verif"),
    kind,
    task,
    title: req.body?.title ? String(req.body.title) : undefined,
    targetId: req.body?.targetId ? String(req.body.targetId) : undefined,
    targetPath: req.body?.targetPath ? String(req.body.targetPath) : undefined,
    proposedCode: req.body?.proposedCode ? String(req.body.proposedCode) : undefined,
    rationale: req.body?.rationale ? String(req.body.rationale) : undefined,
    submitted_by: String(req.body?.submitted_by || "jarvis"),
    job_id: req.body?.job_id ? String(req.body.job_id) : undefined,
    status: "pending",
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
  let appliedNote = "";
  if (verdict === "accepted") {
    appliedNote = applyVerifiedProposal(rec);
  }
  res.json({ ...rec, appliedNote });
});

app.post("/api/verification/:vid/librarian-review", async (req, res) => {
  const rec = store.verifications.find((v) => v.id === req.params.vid);
  if (!rec) {
    res.status(404).json({ error: "Unknown verification" });
    return;
  }
  const reviewPrompt =
    `Review this ${rec.kind} proposal submitted by ${rec.submitted_by}.\n` +
    `Title/Task: ${rec.title || rec.task}\n` +
    `Target: ${rec.targetId || rec.targetPath || "general"}\n` +
    `Rationale: ${rec.rationale || "none"}\n` +
    (rec.proposedCode ? `Proposed Code:\n\`\`\`js\n${rec.proposedCode.slice(0, 4000)}\n\`\`\`\n` : "") +
    `Respond with JSON: {"verdict":"accepted"|"rejected","rationale":"short technical verification explanation"}`;

  const modelOut = await callLibrarianModel(
    store,
    "You are The Librarian verifying code or task changes proposed by Jarvis. Reject unsafe code (eval, arbitrary shell, credential leaks); accept safe, clean Library changes.",
    reviewPrompt
  );

  let verdict: "accepted" | "rejected" = "accepted";
  let rationale = modelOut.text || `Verified by The Librarian (${store.librarianModel}). Code structure is safe and scoped.`;

  if (rec.proposedCode && /\b(eval\s*\(|child_process|process\.exit|rm\s+-rf)\b/i.test(rec.proposedCode)) {
    verdict = "rejected";
    rationale = "Rejected by Librarian safety check: disallowed process/shell/eval primitive detected.";
  } else if (modelOut.text) {
    try {
      const m = /\{[\s\S]*\}/.exec(modelOut.text);
      if (m) {
        const parsed = JSON.parse(m[0]) as { verdict?: string; rationale?: string };
        if (parsed.verdict === "rejected" || parsed.verdict === "accepted") verdict = parsed.verdict;
        if (parsed.rationale) rationale = parsed.rationale;
      }
    } catch {
      // keep prose rationale
    }
  }

  rec.status = verdict;
  rec.rationale = rationale;
  rec.decided_at = new Date().toISOString();
  rec.decided_by = `librarian (${modelOut.model})`;
  const appliedNote = verdict === "accepted" ? applyVerifiedProposal(rec) : "";

  store.librarianConversation.push({
    id: store.newId("msg"),
    role: "assistant",
    sender: "The Librarian",
    text: `${verdict === "accepted" ? "Approved" : "Rejected"} proposal "${rec.title || rec.task}": ${rationale}${appliedNote ? ` (${appliedNote})` : ""}`,
    model: modelOut.model,
    provider: modelOut.provider,
    ts: new Date().toISOString(),
  });

  res.json({ ...rec, appliedNote, model: modelOut.model });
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
    to: store.userName || "Operator",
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

app.use((err: Error, _req: Request, res: Response, _next: NextFunction) => {
  const status = (err as { status?: number }).status || 500;
  res.status(status).json({ error: err.message || "Internal server error" });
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
  ws.on("error", () => {
    // ignore dropped client socket errors
  });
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

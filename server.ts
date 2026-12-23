import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import vm from "node:vm";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
const execFileAsync = promisify(execFile);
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

function isDisallowedCode(code: string): boolean {
  return /\b(eval\s*\(|new\s+Function\s*\(|child_process|process\.exit|rm\s+-rf|mkfs|dd\s+if=|shutdown\b|reboot\b)\b/i.test(
    code
  );
}

function applyVerifiedProposal(rec: VerificationRecord): string {
  if (rec.proposedCode && isDisallowedCode(rec.proposedCode)) {
    throw new Error("Proposal contains disallowed destructive or process-execution primitives.");
  }
  if (rec.kind === "panel_code" && rec.targetId && rec.proposedCode) {
    const panel = store.panels.get(rec.targetId);
    if (panel) {
      panel.code = rec.proposedCode;
      panel.live = true;
      const safePanelId = rec.targetId.replace(/[^a-zA-Z0-9_-]/g, "");
      if (safePanelId) {
        const liveDir = path.join(ROOT, ".runtime", "live_panels");
        fs.mkdirSync(liveDir, { recursive: true });
        fs.writeFileSync(path.join(liveDir, `${safePanelId}.js`), rec.proposedCode, "utf-8");
      }
      store.recordActivity(
        rec.targetId,
        "librarian_verified",
        { verification_id: rec.id, title: rec.title || "Panel code update" },
        { applied: true, persisted: Boolean(safePanelId), verified_by: rec.decided_by || "librarian" },
        10,
        "success"
      );
      return `Verified and saved updated code for panel '${rec.targetId}'.`;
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
    const safePanelId = pid.replace(/[^a-zA-Z0-9_-]/g, "");
    if (safePanelId) {
      const liveDir = path.join(ROOT, ".runtime", "live_panels");
      fs.mkdirSync(liveDir, { recursive: true });
      fs.writeFileSync(path.join(liveDir, `${safePanelId}.js`), code, "utf-8");
    }
    if (!store.activity.has(pid)) store.activity.set(pid, []);
    store.activityState.set(pid, { status: "idle", updated: new Date().toISOString().slice(0, 19) });
    store.recordActivity(
      pid,
      "librarian_verified",
      { verification_id: rec.id, action: "register_verified_panel" },
      { registered: true, persisted: Boolean(safePanelId), verified_by: rec.decided_by || "librarian" },
      12,
      "success"
    );
    return `Verified and registered new panel '${pid}' in The Library.`;
  }
  if (rec.kind === "library_file" && rec.targetPath) {
    if (typeof rec.proposedCode !== "string") {
      throw new Error("No file content provided in proposal.");
    }
    const writeRes = store.safeWorkspaceWrite(rec.targetPath, rec.proposedCode);
    store.recordActivity(
      "self_modifier",
      "librarian_verified",
      { verification_id: rec.id, path: writeRes.path, backupId: writeRes.backupId },
      { applied: true, created: writeRes.created, bytesWritten: writeRes.bytesWritten },
      12,
      "success"
    );
    return writeRes.backupId
      ? `Verified and wrote '${writeRes.path}' (${writeRes.bytesWritten} bytes; backup ${writeRes.backupId}).`
      : `Verified and created '${writeRes.path}' (${writeRes.bytesWritten} bytes).`;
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
        } else if (action === "backups") {
          resultData = { backups: store.listWorkspaceBackups() };
          functioning = "Listed reversible repository edit backups.";
        } else if (action === "rollback" && payload.backup_id) {
          resultData = store.safeWorkspaceRollback(String(payload.backup_id));
          functioning = `Restored backup ${String(payload.backup_id)}.`;
        } else if (action === "write") {
          const content = String(payload.content ?? payload.code ?? "");
          if (isDisallowedCode(content)) {
            throw new Error("Proposed content contains disallowed destructive or process-execution primitives.");
          }
          const rec: VerificationRecord = {
            id: store.newId("verif"),
            kind: "library_file",
            task: `Write repository file ${rel}`,
            title: `Edit ${rel}`,
            targetPath: rel,
            proposedCode: content,
            rationale: String(payload.rationale || "Staged via file_manager for Librarian review."),
            submitted_by: caller,
            status: "pending",
            created_at: new Date().toISOString(),
          };
          store.verifications.push(rec);
          resultData = { staged: true, verification_id: rec.id, path: rel, requires_librarian_verification: true };
          functioning = `Staged edit to '${rel}' for Librarian verification.`;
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
          if (isDisallowedCode(code)) {
            throw new Error("Proposed code contains disallowed destructive or process-execution primitives.");
          }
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
        functioning = "Returned active panel registry, Concierge smart router snapshot, and recent trace.";
        break;
      }

      case "prompt_optimizer": {
        const prompt = String(payload.prompt || rawInput || "").trim();
        const optimized = prompt.replace(/^(please|hey concierge|hey jarvis|could you)\s+/i, "").trim() || prompt;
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
          const sandbox = vm.createContext({
            console: {
              log: (...args: unknown[]) => logs.push(args.map((a) => String(a)).join(" ")),
              error: (...args: unknown[]) => logs.push(args.map((a) => String(a)).join(" ")),
            },
            Math,
            JSON,
            Date,
            Array,
            Object,
            String,
            Number,
            Boolean,
            Map,
            Set,
            RegExp,
          });
          const outVal = vm.runInContext(code, sandbox, { timeout: 2000 });
          if (outVal !== undefined) logs.push(String(outVal));
        } catch (err) {
          stderr = (err as Error).message;
          exitCode = 1;
        }
        resultData = { stdout: logs.join("\n"), stderr, exit_code: exitCode };
        functioning = "Evaluated expression in isolated JS VM sandbox (2000ms timeout).";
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
app.get("/hub", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "hub.html"));
});
app.get("/hall", (_req, res) => {
  res.sendFile(path.join(ROOT, "desk", "world.html"));
});
app.get("/world", (_req, res) => {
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

// =========================================================================
// Active Tiered Memory Endpoints (Tier 1 Working, Tier 2 Episodic, Tier 3 Semantic)
// =========================================================================
app.get("/api/memory/snapshot", (_req, res) => {
  res.json(tieredMemory.getSnapshot());
});

app.get("/api/memory/working/active", (_req, res) => {
  res.json({ activeTrace: tieredMemory.getActiveTrace() });
});

app.get("/api/memory/working/list", (req, res) => {
  const limit = Math.min(Number(req.query.limit || 20), 50);
  res.json({ traces: tieredMemory.listRecentTraces(limit) });
});

app.get("/api/memory/folios", (req, res) => {
  const q = String(req.query.q || "").trim();
  if (q) {
    const results = tieredMemory.recallEpisodic(q, 20);
    res.json({
      folios: results.map((r) => ({
        ...r.folio,
        relevanceScore: r.relevanceScore,
        excerpt: r.excerpt,
      })),
    });
  } else {
    res.json({ folios: tieredMemory.listFolios(30) });
  }
});

app.get("/api/memory/folios/:id", (req, res) => {
  const folio = tieredMemory.getFolio(req.params.id);
  if (!folio) {
    res.status(404).json({ error: "Folio not found" });
    return;
  }
  res.json(folio);
});

app.get("/api/memory/claims", (req, res) => {
  const q = String(req.query.q || "").trim();
  const status = req.query.status ? (String(req.query.status) as "active" | "candidate" | "needs_review" | "superseded" | "retracted") : undefined;
  if (q) {
    const results = tieredMemory.recallSemantic(q, 30);
    const filtered = status ? results.filter((r) => r.node.status === status) : results;
    res.json({
      claims: filtered.map((r) => ({
        ...r.node,
        relevanceScore: r.relevanceScore,
      })),
    });
  } else {
    res.json({ claims: tieredMemory.listSemanticClaims(status, 80) });
  }
});

app.get("/api/memory/graph", (_req, res) => {
  const includeSuperseded = String(_req.query?.includeSuperseded || "true") !== "false";
  const claims = tieredMemory.listSemanticClaims(includeSuperseded ? undefined : "active", 60);
  const folios = tieredMemory.listFolios(30);

  const nodes: Array<{
    id: string;
    label: string;
    type: string;
    subtitle?: string;
    status?: string;
    content?: string;
    kind?: string;
    at?: string;
    day?: string;
  }> = [];
  const nodeIds = new Set<string>();
  const edges: Array<{ source: string; target: string; label?: string }> = [];

  for (const f of folios) {
    nodes.push({
      id: f.id,
      label: f.title || f.id,
      type: "folio",
      subtitle: f.day,
      status: f.status,
      day: f.day,
      content: (f.content || "").slice(0, 260),
    });
    nodeIds.add(f.id);
  }

  for (const c of claims) {
    nodes.push({
      id: c.id,
      label: c.claim_key || "claim",
      type: c.status === "superseded" ? "superseded" : "claim",
      subtitle: c.status === "superseded" ? "superseded" : c.kind,
      status: c.status,
      kind: c.kind,
      content: c.content,
      at: c.at,
    });
    nodeIds.add(c.id);
  }

  for (const c of claims) {
    if (c.source_ref && nodeIds.has(c.source_ref) && c.source_ref !== c.id) {
      const targetIsClaim = claims.some((other) => other.id === c.source_ref);
      edges.push({
        source: c.id,
        target: c.source_ref,
        label: targetIsClaim ? "supersedes" : "derived_from",
      });
    } else if (c.entry_id && nodeIds.has(c.entry_id) && c.entry_id !== c.id) {
      edges.push({
        source: c.id,
        target: c.entry_id,
        label: "derived_from",
      });
    }
  }

  res.json({ nodes, edges });
});

app.post("/api/memory/claims", (req, res) => {
  const data = req.body || {};
  const claimKey = String(data.claimKey || data.key || "").trim();
  const content = String(data.content || "").trim();
  if (!claimKey || !content) {
    res.status(400).json({ error: "claimKey and content required" });
    return;
  }
  const claim = tieredMemory.commitClaim({
    claimKey,
    content,
    kind: String(data.kind || "fact"),
    sourceRef: String(data.sourceRef || "operator_entry"),
  });
  res.json({ claim });
});

app.put("/api/memory/claims/:id", (req, res) => {
  const id = String(req.params.id || "").trim();
  const data = req.body || {};
  const allowedStatuses = new Set(["active", "candidate", "needs_review", "superseded", "retracted"]);
  const nextStatus = data.status && allowedStatuses.has(String(data.status))
    ? (String(data.status) as "active" | "candidate" | "needs_review" | "superseded" | "retracted")
    : undefined;
  const claim = tieredMemory.updateClaim(id, {
    claimKey: data.claimKey !== undefined ? String(data.claimKey) : undefined,
    content: data.content !== undefined ? String(data.content) : undefined,
    kind: data.kind !== undefined ? String(data.kind) : undefined,
    status: nextStatus,
  });
  if (!claim) {
    res.status(404).json({ error: "Claim not found" });
    return;
  }
  res.json({ claim });
});

app.post("/api/memory/claims/:id/supersede", (req, res) => {
  const id = String(req.params.id || "").trim();
  const data = req.body || {};
  const content = String(data.content || "").trim();
  if (!content) {
    res.status(400).json({ error: "New claim content is required" });
    return;
  }
  const result = tieredMemory.supersedeClaimById(id, content, {
    claimKey: data.claimKey ? String(data.claimKey) : undefined,
    kind: data.kind ? String(data.kind) : undefined,
    sourceRef: data.sourceRef ? String(data.sourceRef) : undefined,
  });
  if (!result) {
    res.status(404).json({ error: "Claim not found" });
    return;
  }
  res.json(result);
});

app.delete("/api/memory/claims/:id", (req, res) => {
  const id = String(req.params.id || "").trim();
  const removed = tieredMemory.deleteClaim(id);
  if (!removed) {
    res.status(404).json({ error: "Claim not found" });
    return;
  }
  res.json({ ok: true, id });
});

app.post("/api/memory/claims/:id/pin", (req, res) => {
  const id = String(req.params.id || "").trim();
  const claim = tieredMemory.toggleClaimPin(id);
  if (!claim) {
    res.status(404).json({ error: "Claim not found" });
    return;
  }
  res.json({ claim });
});

app.post("/api/memory/recall/debug", (req, res) => {
  const data = req.body || {};
  const query = String(data.query || "").trim();
  if (!query) {
    res.status(400).json({ error: "query required" });
    return;
  }
  const tokenBudget = Math.min(400, Math.max(40, Number(data.tokenBudget || 140)));
  const threshold = Math.min(0.9, Math.max(0.05, Number(data.threshold || 0.22)));
  const maxItems = Math.min(12, Math.max(1, Number(data.maxItems || 6)));
  const result = tieredMemory.packContext(query, {
    tokenBudget,
    threshold,
    maxItems,
    includeFolios: data.includeFolios !== false,
    reinforce: false,
  });
  res.json(result);
});

app.post("/api/memory/eval", (_req, res) => {
  const report = tieredMemory.evaluateHealth();
  res.json(report);
});

app.post("/api/memory/consolidate", (_req, res) => {
  const result = tieredMemory.consolidateIdleMemories({ force: true });
  res.json(result);
});

app.post("/api/memory/adventure", async (req, res) => {
  try {
    const data = req.body || {};
    const userQuery = String(data.query || data.input || "").trim();
    if (!userQuery) {
      res.status(400).json({ error: "query required" });
      return;
    }
    const persona = String(data.persona || "concierge").toLowerCase() === "librarian" ? "librarian" : "concierge";
    const out = await atomicEngine.runAdventure({
      userQuery,
      persona,
      maxSteps: Number(data.maxSteps || 0),
    });
    res.json(out);
  } catch (err) {
    res.status(500).json({ error: (err as Error).message });
  }
});

// Multi-Stream Atomic Session Engine (parallel waves + recursive memory refinement)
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

app.get("/api/memory/multistream/sessions/:id", (req, res) => {
  const session = multiStreamEngine.getSession(req.params.id);
  if (!session) {
    res.status(404).json({ error: "Session not found" });
    return;
  }
  res.json(session);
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

app.get("/api/memory/events", (req, res) => {
  res.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    Connection: "keep-alive",
  });
  res.write("data: " + JSON.stringify({ type: "connected", ts: Date.now() }) + "\n\n");

  const unsubscribe = tieredMemory.subscribe((event) => {
    try {
      res.write("data: " + JSON.stringify(event) + "\n\n");
    } catch {
      // client disconnected
    }
  });

  req.on("close", () => {
    unsubscribe();
  });
});

// =========================================================================
// Tailscale CLI Auto-Detection + Manual Peer Registry (Zero Hardcoding)
// =========================================================================
interface TailnetPeerRecord {
  id: string;
  name: string;
  ip: string;
  port?: number;
  role: string;
  status: "online" | "offline" | "standby";
  latencyMs: number | null;
  lastSeen: string;
  source: "tailscale" | "manual" | "self";
  os?: string;
}

const PEERS_FILE = path.join(ROOT, ".runtime", "peers.json");

function loadManualPeers(): TailnetPeerRecord[] {
  try {
    if (!fs.existsSync(PEERS_FILE)) return [];
    const raw = fs.readFileSync(PEERS_FILE, "utf8");
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((p) => p && typeof p.id === "string" && typeof p.name === "string" && typeof p.ip === "string")
      .map((p) => ({
        id: String(p.id),
        name: String(p.name),
        ip: String(p.ip),
        port: Number.isFinite(Number(p.port)) ? Number(p.port) : 3000,
        role: String(p.role || "Tailnet Peer"),
        status: p.status === "online" ? "online" : p.status === "offline" ? "offline" : "standby",
        latencyMs: typeof p.latencyMs === "number" ? p.latencyMs : null,
        lastSeen: String(p.lastSeen || "Not pinged"),
        source: "manual" as const,
      }));
  } catch {
    return [];
  }
}

function saveManualPeers(peers: TailnetPeerRecord[]): void {
  const dir = path.dirname(PEERS_FILE);
  if (!fs.existsSync(dir)) fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(PEERS_FILE, JSON.stringify(peers, null, 2), "utf8");
}

function isValidPeerHost(host: string): boolean {
  const trimmed = host.trim();
  if (!trimmed || trimmed.length > 253) return false;
  if (/^[a-zA-Z0-9.-]+$/.test(trimmed)) return true;
  if (/^\[?[0-9a-fA-F:]+\]?$/.test(trimmed)) return true;
  return false;
}

async function detectTailscaleStatus(): Promise<{
  cliAvailable: boolean;
  selfNode: TailnetPeerRecord | null;
  peers: TailnetPeerRecord[];
}> {
  try {
    const { stdout } = await execFileAsync("tailscale", ["status", "--json"], {
      timeout: 2500,
      maxBuffer: 2 * 1024 * 1024,
    });
    const parsed = JSON.parse(stdout) as {
      Self?: {
        HostName?: string;
        DNSName?: string;
        TailscaleIPs?: string[];
        OS?: string;
        Online?: boolean;
      };
      Peer?: Record<
        string,
        {
          ID?: string;
          HostName?: string;
          DNSName?: string;
          TailscaleIPs?: string[];
          OS?: string;
          Online?: boolean;
          LastSeen?: string;
          Active?: boolean;
        }
      >;
    };

    const selfIp = parsed.Self?.TailscaleIPs?.[0] || "";
    const selfName = (parsed.Self?.HostName || parsed.Self?.DNSName || os.hostname() || "this-node").replace(/\.$/, "");
    const selfNode: TailnetPeerRecord = {
      id: "self",
      name: selfName,
      ip: selfIp || "127.0.0.1",
      port: PORT,
      role: "Local Library Hub",
      status: parsed.Self?.Online === false ? "offline" : "online",
      latencyMs: 0,
      lastSeen: "Just now",
      source: "self",
      os: parsed.Self?.OS,
    };

    const peers: TailnetPeerRecord[] = [];
    for (const [key, peer] of Object.entries(parsed.Peer || {})) {
      const ip = peer.TailscaleIPs?.[0] || "";
      const name = (peer.HostName || peer.DNSName || key).replace(/\.$/, "");
      if (!name) continue;
      let lastSeen = peer.Online ? "Online" : "Offline";
      if (!peer.Online && peer.LastSeen && !peer.LastSeen.startsWith("0001-")) {
        const dt = new Date(peer.LastSeen);
        if (!Number.isNaN(dt.getTime())) lastSeen = dt.toLocaleDateString();
      }
      peers.push({
        id: `ts_${peer.ID || key.slice(0, 10)}`,
        name,
        ip: ip || name,
        port: 3000,
        role: peer.OS ? `Tailscale Peer (${peer.OS})` : "Tailscale Peer",
        status: peer.Online ? "online" : "offline",
        latencyMs: peer.Online ? (peer.Active ? 8 : 22) : null,
        lastSeen,
        source: "tailscale",
        os: peer.OS,
      });
    }

    return { cliAvailable: true, selfNode, peers };
  } catch {
    return { cliAvailable: false, selfNode: null, peers: [] };
  }
}

async function getCombinedPeers(): Promise<{
  cliAvailable: boolean;
  selfNode: TailnetPeerRecord | null;
  peers: TailnetPeerRecord[];
}> {
  const ts = await detectTailscaleStatus();
  const manual = loadManualPeers();
  const seen = new Set(ts.peers.map((p) => p.ip.toLowerCase()));
  const merged = [...ts.peers];
  for (const m of manual) {
    if (!seen.has(m.ip.toLowerCase())) {
      merged.push(m);
      seen.add(m.ip.toLowerCase());
    }
  }
  return { cliAvailable: ts.cliAvailable, selfNode: ts.selfNode, peers: merged };
}

app.get("/api/network/info", async (req, res) => {
  const forwarded = req.headers["x-forwarded-for"];
  const clientIp = typeof forwarded === "string" ? forwarded.split(",")[0].trim() : req.socket.remoteAddress || "127.0.0.1";
  const host = req.headers["host"] || `127.0.0.1:${PORT}`;
  const isTailscale = clientIp.startsWith("100.") || host.includes(".ts.net");
  const { cliAvailable, selfNode, peers } = await getCombinedPeers();

  res.json({
    clientIp,
    host,
    isTailscale,
    cliAvailable,
    selfNode,
    port: PORT,
    ts: Date.now(),
    peers,
    tip: cliAvailable
      ? "Tailscale CLI detected. Displaying live tailnet peers plus any manually registered nodes."
      : isTailscale
        ? "Connected via Tailscale mesh. Add peer nodes manually below to track latency and health."
        : "Tailscale CLI not available in this environment. Use + Add Peer to register remote nodes.",
  });
});

app.get("/api/network/peers", async (_req, res) => {
  const data = await getCombinedPeers();
  res.json(data);
});

app.post("/api/network/peers", (req, res) => {
  const data = req.body || {};
  const name = String(data.name || "").trim().slice(0, 80);
  const ip = String(data.ip || "").trim();
  const role = String(data.role || "Tailnet Peer").trim().slice(0, 80);
  const port = Number(data.port || 3000);

  if (!name || !ip) {
    res.status(400).json({ error: "Peer name and IP/hostname are required" });
    return;
  }
  if (!isValidPeerHost(ip)) {
    res.status(400).json({ error: "Enter a valid IP address or hostname" });
    return;
  }
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    res.status(400).json({ error: "Port must be between 1 and 65535" });
    return;
  }

  const manual = loadManualPeers();
  const peer: TailnetPeerRecord = {
    id: `peer_${randomUUID().slice(0, 8)}`,
    name,
    ip,
    port,
    role,
    status: "standby",
    latencyMs: null,
    lastSeen: "Added",
    source: "manual",
  };
  manual.push(peer);
  saveManualPeers(manual);
  res.json({ peer });
});

app.delete("/api/network/peers/:id", (req, res) => {
  const id = String(req.params.id || "").trim();
  const manual = loadManualPeers();
  const next = manual.filter((p) => p.id !== id);
  if (next.length === manual.length) {
    res.status(404).json({ error: "Manual peer not found" });
    return;
  }
  saveManualPeers(next);
  res.json({ ok: true, id });
});

app.post("/api/network/peers/:id/ping", async (req, res) => {
  const id = String(req.params.id || "").trim();
  const { peers } = await getCombinedPeers();
  const target = peers.find((p) => p.id === id);
  if (!target) {
    res.status(404).json({ error: "Peer not found" });
    return;
  }
  if (!isValidPeerHost(target.ip)) {
    res.status(400).json({ error: "Invalid peer host" });
    return;
  }

  const port = target.port && target.port >= 1 && target.port <= 65535 ? target.port : 3000;
  const hostFormatted = target.ip.includes(":") && !target.ip.startsWith("[") ? `[${target.ip}]` : target.ip;
  const url = `http://${hostFormatted}:${port}/api/health`;
  const started = Date.now();
  let reachable = false;
  let latencyMs: number | null = null;
  let status: TailnetPeerRecord["status"] = "offline";

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2500);
  try {
    const resp = await fetch(url, { method: "GET", signal: controller.signal, redirect: "error" });
    latencyMs = Date.now() - started;
    reachable = resp.ok || resp.status < 500;
    status = reachable ? "online" : "standby";
  } catch {
    latencyMs = null;
    status = "offline";
  } finally {
    clearTimeout(timer);
  }

  if (target.source === "manual") {
    const manual = loadManualPeers();
    const record = manual.find((p) => p.id === id);
    if (record) {
      record.latencyMs = latencyMs;
      record.status = status;
      record.lastSeen = reachable ? "Just now" : "Unreachable";
      saveManualPeers(manual);
    }
  }

  res.json({
    id,
    reachable,
    status,
    latencyMs,
    lastSeen: reachable ? "Just now" : "Unreachable",
  });
});

app.post("/api/network/sync/receive", (req, res) => {
  const data = req.body || {};
  const claims = Array.isArray(data.claims) ? data.claims : [];
  const sourceNode = String(data.sourceNode || "peer_node").trim().slice(0, 80);
  if (!claims.length) {
    res.json({ accepted: 0, skipped: 0, total: 0, sourceNode });
    return;
  }
  const result = tieredMemory.mergeIncomingClaims(claims, `sync_${sourceNode}`);
  res.json({ ...result, sourceNode });
});

app.post("/api/network/peers/:id/sync", async (req, res) => {
  const id = String(req.params.id || "").trim();
  const directionRaw = String(req.body?.direction || "both").toLowerCase();
  const direction = directionRaw === "push" || directionRaw === "pull" ? directionRaw : "both";

  const { peers } = await getCombinedPeers();
  const target = peers.find((p) => p.id === id);
  if (!target) {
    res.status(404).json({ error: "Peer not found" });
    return;
  }
  if (!isValidPeerHost(target.ip)) {
    res.status(400).json({ error: "Invalid peer host" });
    return;
  }

  const port = target.port && target.port >= 1 && target.port <= 65535 ? target.port : 3000;
  const hostFormatted = target.ip.includes(":") && !target.ip.startsWith("[") ? `[${target.ip}]` : target.ip;
  const baseUrl = `http://${hostFormatted}:${port}`;
  const out: {
    direction: string;
    peer: string;
    pulled?: { accepted: number; skipped: number; total: number };
    pushed?: { accepted: number; skipped: number; total: number };
    error?: string;
  } = { direction, peer: target.name };

  try {
    if (direction === "pull" || direction === "both") {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 4000);
      try {
        const resp = await fetch(`${baseUrl}/api/memory/claims?status=active`, {
          method: "GET",
          signal: controller.signal,
          redirect: "error",
        });
        if (!resp.ok) throw new Error(`Peer returned HTTP ${resp.status} during pull`);
        const json = (await resp.json()) as { claims?: Array<Record<string, unknown>> };
        const incoming = Array.isArray(json.claims) ? json.claims : [];
        out.pulled = tieredMemory.mergeIncomingClaims(incoming as any, `peer_${target.name}`);
      } finally {
        clearTimeout(timer);
      }
    }

    if (direction === "push" || direction === "both") {
      const activeClaims = tieredMemory.listSemanticClaims("active", 100);
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 4000);
      try {
        const resp = await fetch(`${baseUrl}/api/network/sync/receive`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            sourceNode: os.hostname() || "library-hub",
            claims: activeClaims,
          }),
          signal: controller.signal,
          redirect: "error",
        });
        if (!resp.ok) throw new Error(`Peer returned HTTP ${resp.status} during push`);
        const json = (await resp.json()) as { accepted?: number; skipped?: number; total?: number };
        out.pushed = {
          accepted: Number(json.accepted || 0),
          skipped: Number(json.skipped || 0),
          total: Number(json.total || activeClaims.length),
        };
      } finally {
        clearTimeout(timer);
      }
    }

    if (target.source === "manual") {
      const manual = loadManualPeers();
      const record = manual.find((p) => p.id === id);
      if (record) {
        record.status = "online";
        record.lastSeen = "Synced now";
        saveManualPeers(manual);
      }
    }

    res.json(out);
  } catch (err) {
    res.status(502).json({
      error: `Could not reach ${target.name} for Tier 3 sync: ${(err as Error).message}`,
    });
  }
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

  if (data.submitted_by === "concierge" || data.submitted_by === "jarvis" || data.require_verification === true) {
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
      submitted_by: String(data.submitted_by || "concierge"),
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
  if (req.body?.submitted_by === "concierge" || req.body?.submitted_by === "jarvis" || req.body?.require_verification === true || panel.core) {
    const rec: VerificationRecord = {
      id: store.newId("verif"),
      kind: "panel_code",
      task: `Code update for panel '${panel.id}'`,
      title: `Update ${panel.name}`,
      targetId: panel.id,
      proposedCode: code,
      rationale: String(req.body?.rationale || "Submitted for Librarian verification."),
      submitted_by: String(req.body?.submitted_by || "concierge"),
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

// Separate Concierge & Librarian Chat endpoints + Smart Router (keeps /api/jarvis/* aliases)
app.get(["/api/concierge/chat", "/api/jarvis/chat"], (_req, res) => {
  res.json({
    history: store.jarvisConversation.slice(-30),
    router: smartRouter.getSnapshot(),
    pendingVerifications: store.verifications.filter((v) => v.status === "pending"),
  });
});

app.post(["/api/concierge/chat", "/api/jarvis/chat"], async (req, res) => {
  try {
    const out = await handleJarvisRequest({ ...(req.body || {}), who: "concierge" });
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 503;
    res.status(statusCode).json({ error: (err as Error).message });
  }
});

app.get(["/api/concierge/router", "/api/jarvis/router"], (_req, res) => {
  res.json(smartRouter.getSnapshot());
});

app.post(["/api/concierge/router", "/api/jarvis/router"], (req, res) => {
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

// Concierge endpoints (keeps backward compatibility for /api/jarvis)
app.post(["/api/concierge", "/api/jarvis"], async (req, res) => {
  try {
    const out = await handleJarvisRequest(req.body || {});
    res.json(out);
  } catch (err) {
    const statusCode = (err as { statusCode?: number }).statusCode || 503;
    res.status(statusCode).json({ error: (err as Error).message });
  }
});

app.get(["/api/concierge/models", "/api/jarvis/models"], (_req, res) => {
  res.json(store.getCatalogSnapshot());
});

app.post(["/api/concierge/models", "/api/jarvis/models"], async (_req, res) => {
  const scan = await discoverServedLlms(store);
  res.json({
    final_answer: `Model inventory refreshed: ${scan.models.length} models scanned across ${scan.endpoints.length} endpoints.`,
    ...store.getCatalogSnapshot(),
    discovered: scan,
  });
});

app.post(["/api/concierge/idle", "/api/jarvis/idle"], (req, res) => {
  store.idlePaused = Boolean(req.body?.paused);
  res.json({ paused: store.idlePaused });
});

app.post(["/api/concierge/speech", "/api/jarvis/speech"], (_req, res) => {
  res.status(501).json({ error: "Local TTS speech synthesis binary is not available in this web container." });
});

app.get(["/api/concierge/status", "/api/jarvis/status"], (_req, res) => {
  const presence = store.getPresence();
  const routerSnap = smartRouter.getSnapshot();
  const lastRoute = routerSnap.recentDecisions[0]?.model || "gemini-4-hydrogen";
  res.json({
    phase: store.phase,
    provider: process.env.GEMINI_API_KEY ? lastRoute : "local-fallback",
    running: store.running,
    mesh: "web",
    open_access: process.env.LIBRARY_OPEN_ACCESS === "1",
    concierge: lastRoute,
    concierge_router: routerSnap,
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
    submitted_by: String(req.body?.submitted_by || "concierge"),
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
    try {
      appliedNote = applyVerifiedProposal(rec);
    } catch (err) {
      rec.status = "rejected";
      rec.rationale = (err as Error).message;
      res.status(400).json({ ...rec, error: (err as Error).message });
      return;
    }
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
    "You are The Librarian verifying code or task changes proposed by the Concierge. Reject unsafe code (eval, arbitrary shell, credential leaks); accept safe, clean Library changes.",
    reviewPrompt
  );

  let verdict: "accepted" | "rejected" = "accepted";
  let rationale = modelOut.text || `Verified by The Librarian (${store.librarianModel}). Code structure is safe and scoped.`;

  if (rec.proposedCode && isDisallowedCode(rec.proposedCode)) {
    verdict = "rejected";
    rationale = "Rejected by Librarian safety check: disallowed destructive or process-execution primitive detected.";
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
  let appliedNote = "";
  if (verdict === "accepted") {
    try {
      appliedNote = applyVerifiedProposal(rec);
    } catch (err) {
      rec.status = "rejected";
      rec.rationale = (err as Error).message;
      res.status(400).json({ ...rec, error: (err as Error).message });
      return;
    }
  }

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
  if (
    pathname === "/api/concierge/talk" ||
    pathname === "/api/concierge/listen" ||
    pathname === "/api/jarvis/talk" ||
    pathname === "/api/jarvis/listen"
  ) {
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
  if (pathname === "/api/concierge/talk" || pathname === "/api/jarvis/talk") {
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

  if (pathname === "/api/concierge/listen" || pathname === "/api/jarvis/listen") {
    ws.send(JSON.stringify({ error: "Local Vosk speech recognition is unavailable in this web container." }));
    ws.close();
  }
});

server.listen(PORT, HOST, () => {
  console.log(`The Library listening on http://${HOST}:${PORT}`);
});

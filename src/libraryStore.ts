import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { randomUUID } from "node:crypto";

// Single source of truth for the default concierge/chat model. The store's
// chatModel field, health probes, and status endpoints all reference this so
// the literal lives in exactly one place (config/models.json "chat_model"
// still overrides it at seed time).
export const DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite";

export interface PanelDef {
  id: string;
  name: string;
  description: string;
  capabilities: string[];
  model_name: string | null;
  code: string;
  live: boolean;
  core: boolean;
}

export interface ActivityEvent {
  ts: string;
  panel: string;
  caller: string;
  input: unknown;
  output: unknown;
  duration_ms: number;
  status: "success" | "error";
}

export interface JobRecord {
  id: string;
  owner: string;
  status: "queued" | "dispatched" | "working" | "done" | "failed";
  created: number;
  created_at: string;
  payload: { text: string };
  panel?: string;
  result?: {
    final_answer: string;
    entry_id: string;
    steps_count: number;
    candidate_id?: string;
  };
}

export interface FolioStep {
  index: number;
  panel: string;
  action: string;
  timestamp: string;
  functioning: string;
  input: string;
  output: string;
}

export interface FolioRecord {
  id: string;
  title: string;
  day: string;
  time: string;
  status: string;
  content: string;
  steps: FolioStep[];
}

export interface LetterRecord {
  id: string;
  kind: "letter";
  letter_type: "note" | "reply" | "morning" | "daily";
  thread_id: string;
  reply_to: string[];
  from: string;
  to: string;
  subject: string;
  body: string;
  status: "unread" | "read" | "replied" | "archived";
  created_at: string;
  read_at: string | null;
  replied_by: string | null;
  deliver_at: string | null;
  dawn_delivered: boolean;
  delivered: { desktop: string | null; mesh: unknown };
}

export interface MemoryNode {
  id: string;
  entry_id: string;
  content: string;
  kind: string;
  claim_key?: string;
  status: "active" | "candidate" | "needs_review" | "superseded" | "retracted";
  activation: number;
  quality_score: number;
  source_ref: string;
  at: string;
  recall_count?: number;
  last_recalled_at?: string;
  pinned?: boolean;
}

export interface ShelfEntry {
  id: string;
  title: string;
  kind: string;
  day: string;
  time: string;
  status: string;
  summary: string;
  citation: string;
  source: { path: string; line?: number | null };
  fields: Record<string, unknown>;
}

export interface ShelfDef {
  id: string;
  label: string;
  description: string;
  sources: string[];
}

export const SHELF_DEFS: ShelfDef[] = [
  {
    id: "day-books",
    label: "Day Books",
    description:
      "One page per day — the time spine. Tasks, panel activity, letters, memory events and folios, every line cited.",
    sources: ["library/shelves/days"],
  },
  {
    id: "dossiers",
    label: "Dossiers",
    description:
      "One page per task: every occurrence cited, day pages linked both ways, latest result on the last page.",
    sources: ["library/shelves/dossiers"],
  },
  {
    id: "conversations",
    label: "Conversations",
    description: "Session folios — the raw conversation records, newest first.",
    sources: ["library/entries"],
  },
  {
    id: "mailroom",
    label: "Mailroom",
    description: "Letters in and out: notes, morning letters, replies, threads.",
    sources: ["library/letters"],
  },
  {
    id: "projects",
    label: "Projects",
    description:
      "Durable jobs grouped into task families — the standing threads of work, with statuses and span.",
    sources: ["library/jobs.json", "library/shelves/dossiers"],
  },
  {
    id: "study",
    label: "Study",
    description: "Knowledge pages compiled from folios and guides by domain.",
    sources: ["library/knowledge", "INFRASTRUCTURE.md", "README.md"],
  },
  {
    id: "ledger",
    label: "Ledger",
    description:
      "The typed memory ledger — every memory event, oldest to newest on the spine, cited by line.",
    sources: ["library/memory_records.jsonl"],
  },
  {
    id: "traces",
    label: "Traces",
    description: "Panel activity traces, one book per panel.",
    sources: ["library/activity"],
  },
  {
    id: "librarian",
    label: "Librarian's Own Shelf",
    description:
      "The Librarian's identity: the soul documents, the current state, and versioned soul entries.",
    sources: ["library/soul", "LIBRARIAN_SOUL.md", "LIBRARIAN_SELF_GUIDE.md"],
  },
];

function nowIso(): string {
  return new Date().toISOString().slice(0, 19);
}

function todayDay(): string {
  return new Date().toISOString().slice(0, 10);
}

function todayTime(): string {
  return new Date().toISOString().slice(11, 19);
}

function readJsonSafe<T>(filePath: string, fallback: T): T {
  try {
    if (fs.existsSync(filePath)) {
      return JSON.parse(fs.readFileSync(filePath, "utf-8")) as T;
    }
  } catch {
    // ignore corrupt config
  }
  return fallback;
}

function readTextSafe(filePath: string): string | null {
  try {
    if (fs.existsSync(filePath) && fs.statSync(filePath).isFile()) {
      return fs.readFileSync(filePath, "utf-8");
    }
  } catch {
    // ignore
  }
  return null;
}

function panelTemplate(id: string, name: string, description: string, caps: string[]): string {
  return `// Panel module: ${id}
// Name: ${name}
// Capabilities: ${caps.join(", ")}
export function execute(input, context) {
  return {
    origin: ${JSON.stringify(id)},
    status: "success",
    data: { input, summary: ${JSON.stringify(description)} },
    functioning: "Executed panel ${id}."
  };
}
`;
}

export interface ChatMessageRecord {
  id: string;
  role: "user" | "assistant" | "system";
  sender: string;
  text: string;
  model?: string;
  provider?: string;
  difficulty?: string;
  toolActions?: Array<{ panel: string; action: string; summary: string; pendingVerificationId?: string }>;
  trace?: Record<string, unknown>;
  ts: string;
}

export interface CouncilMessageRecord {
  role: "user" | "assistant" | "pass";
  sender: string;
  text: string;
  reason?: string;
  model?: string;
  round?: number;
  traceId?: string;
  toolActions?: Array<{ panel: string; action: string; summary: string; pendingVerificationId?: string }>;
  status?: string;
  ts: string;
}

export interface DiscoveredLlm {
  id: string;
  label: string;
  provider: string;
  endpoint: string;
  status: "reachable" | "offline" | "configured";
  tier: string;
  recommendedFor?: "librarian" | "concierge" | "both";
  details?: string;
}

export interface VerificationRecord {
  id: string;
  kind: "task" | "panel_code" | "new_panel" | "library_file" | "change_request" | "gmail_send";
  task: string;
  title?: string;
  targetId?: string;
  targetPath?: string;
  proposedCode?: string;
  panelName?: string;
  panelDescription?: string;
  panelCapabilities?: string[];
  gmailDraft?: {
    to: string;
    subject: string;
    body: string;
    threadId?: string;
  };
  submitted_by: string;
  job_id?: string;
  candidate_id?: string;
  status: "pending" | "accepted" | "rejected";
  rationale?: string;
  decided_at?: string;
  decided_by?: string;
  created_at: string;
}

export class LibraryStore {
  readonly rootDir: string;
  readonly panels = new Map<string, PanelDef>();
  readonly activity = new Map<string, ActivityEvent[]>();
  readonly activityState = new Map<string, { status: string; updated: string }>();
  readonly timeline: ActivityEvent[] = [];
  readonly folios = new Map<string, FolioRecord>();
  readonly letters = new Map<string, LetterRecord>();
  readonly jobs: JobRecord[] = [];
  readonly memoryNodes: MemoryNode[] = [];
  readonly verifications: VerificationRecord[] = [];
  readonly continuityNotes: Array<{ ts: string; text: string }> = [];
  readonly heartbeatLog: Array<Record<string, unknown>> = [];
  readonly jarvisConversation: ChatMessageRecord[] = [];
  readonly librarianConversation: ChatMessageRecord[] = [];
  readonly councilConversation: CouncilMessageRecord[] = [];

  setupCompleted: boolean = false;
  userName: string = "";
  userEmail: string = "";
  googlePhotoUrl: string = "";
  customModelUrl: string = process.env.LIBRARY_CUSTOM_MODEL_URL || process.env.LIBRARY_OPENAI_COMPATIBLE_BASE_URL || "";
  ollamaUrl: string = process.env.OLLAMA_HOST || "http://127.0.0.1:11434";
  librarianModel: string = process.env.LIBRARY_LIBRARIAN_MODEL || "gemini-4-hydrogen";
  librarianFallbackGemini: boolean = true;
  discoveredModels: DiscoveredLlm[] = [];
  enabledRouterModels: string[] | null = null;
  readonly providerKeys: Record<string, string> = {
    custom_token: process.env.LIBRARY_CUSTOM_API_KEY || "",
    nvidia: process.env.NVIDIA_API_KEY || "",
    openrouter: process.env.OPENROUTER_API_KEY || "",
    groq: process.env.GROQ_API_KEY || "",
    cerebras: process.env.CEREBRAS_API_KEY || "",
    mistral: process.env.MISTRAL_API_KEY || "",
    deepseek: process.env.DEEPSEEK_API_KEY || "",
    huggingface: process.env.HUGGINGFACE_API_KEY || "",
    together: process.env.TOGETHER_API_KEY || "",
    sambanova: process.env.SAMBANOVA_API_KEY || "",
    nous: process.env.NOUS_API_KEY || "",
  };

  chatModel: string = DEFAULT_CHAT_MODEL;
  routingRules: Record<string, string[]> = {};
  // Optional "difficulty" section of config/routing_rules.json, consumed by
  // JarvisSmartRouter.setDifficultyConfig (shared keyword source, both lanes).
  routerDifficulty: Record<string, unknown> | null = null;
  idlePaused: boolean = false;
  appearance = {
    accent: "#5b8cff",
    background: "#0b0d12",
    text: "#e6e8ee",
    panel: "#13161e",
    chatSize: 14,
    buttonSize: 14,
    inputSize: 14,
  };
  gpuLease: { holder: string; model: string; acquired: number; expires: number; ttl: number } | null = null;
  gpuHistory: Array<Record<string, unknown>> = [];
  beatCount = 1;
  phase = "At the desk";
  running = false;
  lastChecked = Math.floor(Date.now() / 1000);
  consolidationLastRun: string | null = null;
  dailyLetterLastRun: string | null = null;

  constructor(rootDir: string) {
    this.rootDir = path.resolve(rootDir);
    this.seedDefaults();
    this.loadRuntimeState();
  }

  private get stateLedgerFile(): string {
    return path.join(this.rootDir, ".runtime", "state_ledger.json");
  }

  loadRuntimeState(): void {
    try {
      if (!fs.existsSync(this.stateLedgerFile)) return;
      const raw = fs.readFileSync(this.stateLedgerFile, "utf-8");
      const parsed = JSON.parse(raw) as {
        setup?: {
          setupCompleted?: boolean;
          userName?: string;
          userEmail?: string;
          googlePhotoUrl?: string;
          customModelUrl?: string;
          ollamaUrl?: string;
          librarianModel?: string;
          librarianFallbackGemini?: boolean;
          chatModel?: string;
          idlePaused?: boolean;
          discoveredModels?: DiscoveredLlm[];
          enabledRouterModels?: string[] | null;
          providerKeys?: Record<string, string>;
        };
        jarvisConversation?: ChatMessageRecord[];
        librarianConversation?: ChatMessageRecord[];
        councilConversation?: CouncilMessageRecord[];
        letters?: LetterRecord[];
        jobs?: JobRecord[];
        verifications?: VerificationRecord[];
      };

      if (parsed.setup && typeof parsed.setup === "object") {
        const s = parsed.setup;
        if (typeof s.setupCompleted === "boolean") this.setupCompleted = s.setupCompleted;
        if (typeof s.userName === "string") this.userName = s.userName;
        if (typeof s.userEmail === "string") this.userEmail = s.userEmail;
        if (typeof s.googlePhotoUrl === "string") this.googlePhotoUrl = s.googlePhotoUrl;
        if (typeof s.customModelUrl === "string" && s.customModelUrl.trim()) {
          this.customModelUrl = s.customModelUrl.trim();
        }
        if (typeof s.ollamaUrl === "string" && s.ollamaUrl.trim()) {
          this.ollamaUrl = s.ollamaUrl.trim();
        }
        if (typeof s.librarianModel === "string" && s.librarianModel.trim()) {
          this.librarianModel = s.librarianModel.trim();
        }
        if (typeof s.chatModel === "string" && s.chatModel.trim()) {
          this.chatModel = s.chatModel.trim();
        }
        if (typeof s.librarianFallbackGemini === "boolean") {
          this.librarianFallbackGemini = s.librarianFallbackGemini;
        }
        if (typeof s.idlePaused === "boolean") {
          this.idlePaused = s.idlePaused;
        }
        if (Array.isArray(s.discoveredModels)) {
          this.discoveredModels = s.discoveredModels.filter((m) => m && typeof m.id === "string");
        }
        if (Array.isArray(s.enabledRouterModels)) {
          this.enabledRouterModels = s.enabledRouterModels.filter((x) => typeof x === "string");
        }
        if (s.providerKeys && typeof s.providerKeys === "object") {
          for (const [k, v] of Object.entries(s.providerKeys)) {
            if (Object.prototype.hasOwnProperty.call(this.providerKeys, k) && typeof v === "string" && v.trim()) {
              this.providerKeys[k] = v.trim();
            }
          }
        }
      }

      if (Array.isArray(parsed.jarvisConversation)) {
        this.jarvisConversation.splice(
          0,
          this.jarvisConversation.length,
          ...parsed.jarvisConversation.filter((m) => m && typeof m.text === "string").slice(-120)
        );
      }

      if (Array.isArray(parsed.librarianConversation)) {
        this.librarianConversation.splice(
          0,
          this.librarianConversation.length,
          ...parsed.librarianConversation.filter((m) => m && typeof m.text === "string").slice(-120)
        );
      }

      if (Array.isArray(parsed.councilConversation)) {
        this.councilConversation.splice(
          0,
          this.councilConversation.length,
          ...parsed.councilConversation.filter((m) => m && typeof m.sender === "string").slice(-200)
        );
      }

      if (Array.isArray(parsed.letters) && parsed.letters.length > 0) {
        this.letters.clear();
        for (const l of parsed.letters) {
          if (l && typeof l.id === "string" && typeof l.body === "string") {
            this.letters.set(l.id, l);
          }
        }
      }

      if (Array.isArray(parsed.jobs)) {
        const cleaned = parsed.jobs
          .filter((j) => j && typeof j.id === "string")
          .slice(-100)
          .map((j) =>
            j.status === "queued" || j.status === "dispatched" || j.status === "working"
              ? { ...j, status: "failed" as const, result: j.result ?? { final_answer: "Interrupted by server restart.", entry_id: "", steps_count: 0 } }
              : j
          );
        this.jobs.splice(0, this.jobs.length, ...cleaned);
      }

      if (Array.isArray(parsed.verifications)) {
        this.verifications.splice(
          0,
          this.verifications.length,
          ...parsed.verifications.filter((v) => v && typeof v.id === "string").slice(-120)
        );
      }
    } catch {
      // Recover cleanly if runtime state file is absent or unreadable
    }
  }

  saveRuntimeState(): void {
    try {
      const dir = path.dirname(this.stateLedgerFile);
      fs.mkdirSync(dir, { recursive: true });
      const payload = {
        version: 1,
        savedAt: new Date().toISOString(),
        setup: {
          setupCompleted: this.setupCompleted,
          userName: this.userName,
          userEmail: this.userEmail,
          googlePhotoUrl: this.googlePhotoUrl,
          customModelUrl: this.customModelUrl,
          ollamaUrl: this.ollamaUrl,
          librarianModel: this.librarianModel,
          librarianFallbackGemini: this.librarianFallbackGemini,
          chatModel: this.chatModel,
          idlePaused: this.idlePaused,
          discoveredModels: this.discoveredModels,
          enabledRouterModels: this.enabledRouterModels,
          providerKeys: this.providerKeys,
        },
        jarvisConversation: this.jarvisConversation.slice(-120),
        librarianConversation: this.librarianConversation.slice(-120),
        councilConversation: this.councilConversation.slice(-200),
        letters: Array.from(this.letters.values()),
        jobs: this.jobs.slice(-100),
        verifications: this.verifications.slice(-120),
      };
      const tmp = `${this.stateLedgerFile}.${process.pid}.${randomUUID().slice(0, 6)}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), "utf-8");
      fs.renameSync(tmp, this.stateLedgerFile);
    } catch {
      // Best-effort atomic local ledger save
    }
  }

  private seedDefaults(): void {
    const modelsCfg = readJsonSafe<{ chat_model?: string; panels?: Record<string, string> }>(
      path.join(this.rootDir, "config", "models.json"),
      {}
    );
    if (modelsCfg.chat_model) {
      this.chatModel = modelsCfg.chat_model;
      this.librarianModel = modelsCfg.chat_model;
    }

    const rulesCfg = readJsonSafe<{ rules?: Record<string, string[]>; difficulty?: Record<string, unknown> }>(
      path.join(this.rootDir, "config", "routing_rules.json"),
      { rules: {} }
    );
    this.routingRules = rulesCfg.rules || {};
    this.routerDifficulty = rulesCfg.difficulty || null;

    const builtInPanels: Array<Omit<PanelDef, "code" | "live" | "core" | "model_name"> & { core?: boolean }> = [
      {
        id: "prompt_optimizer",
        name: "Prompt Optimizer",
        description: "Refines, distills, and optimizes queries with living memory injection for downstream execution panels.",
        capabilities: ["prompt_optimization", "context_distillation", "memory_injection", "intent_isolation"],
        core: true,
      },
      {
        id: "search_panel",
        name: "Search Panel",
        description: "Smart answer machine that researches, cross-references, and confirms facts.",
        capabilities: ["web_search", "crypto_price", "live_data", "smart_answer", "fact_confirmation"],
        core: true,
      },
      {
        id: "memory",
        name: "Memory & Document Library",
        description: "Recalls folios and source-linked typed memories; searches and manages persistent document sources.",
        capabilities: ["memory_recall", "memory_evolve", "document_search", "document_sources"],
        core: true,
      },
      {
        id: "soul",
        name: "Soul and Working Context",
        description: "Reloads identity and self-editing guidance and records location and next need.",
        capabilities: ["identity_load", "working_state"],
        core: true,
      },
      {
        id: "code_runner",
        name: "Code Runner",
        description: "Evaluates JavaScript computations and algorithm verification in a bounded sandbox.",
        capabilities: ["code_execute", "computation", "simulation"],
        core: true,
      },
      {
        id: "file_manager",
        name: "Workspace File System",
        description: "Lists, reads, and searches files inside the Library workspace.",
        capabilities: ["file_read", "file_list", "file_search", "file_info"],
        core: true,
      },
      {
        id: "web_reader",
        name: "Web Deep Reader",
        description: "Fetches web pages and extracts clean readable article text.",
        capabilities: ["web_fetch_page", "article_extraction"],
        core: true,
      },
      {
        id: "model_selector",
        name: "Model Selection",
        description: "Inspects available models and verifies provider capabilities.",
        capabilities: ["model_discovery", "weight_verification"],
        core: true,
      },
      {
        id: "records",
        name: "Records & Decision Flow",
        description: "Houses folios and provides auditable inspection of passes, decisions, and outputs.",
        capabilities: ["records_index", "portfolio_list", "flow_inspect", "timeline_view"],
        core: true,
      },
      {
        id: "librarian",
        name: "The Librarian Consolidation Panel",
        description: "Performs memory consolidation, topic synthesis, and verification oversight.",
        capabilities: ["memory_consolidation", "knowledge_synthesis", "verification"],
        core: true,
      },
      {
        id: "router",
        name: "Autonomous Router Panel",
        description: "Displays the router's panel registry, routing rules, and routing trace.",
        capabilities: ["routing", "orchestration"],
        core: true,
      },
      {
        id: "self_modifier",
        name: "Self-Modification Panel",
        description: "Inspects workspace source files and repository layout.",
        capabilities: ["source_list", "source_read"],
        core: true,
      },
      {
        id: "computer_use",
        name: "System Diagnostics Panel",
        description: "Inspects runtime host CPU, memory, and process vitals.",
        capabilities: ["system_info", "process_list", "screen_info"],
        core: true,
      },
      {
        id: "letters",
        name: "Letterbox Panel",
        description: "The magic mailbox: letters are folios with threads and grouped replies.",
        capabilities: ["letter_send", "letter_list", "letter_read", "letter_reply"],
        core: true,
      },
      {
        id: "gpu",
        name: "GPU Broker Panel",
        description: "Arbiter in front of model workloads with exclusive lease tracking.",
        capabilities: ["gpu_status", "gpu_lease", "gpu_attest"],
        core: true,
      },
      {
        id: "voice",
        name: "Voice Panel",
        description: "Voice status and speech synthesis configuration.",
        capabilities: ["voice_status", "voice_speak"],
        core: true,
      },
      {
        id: "terminal",
        name: "Terminal Inspector",
        description: "Safe read-only workspace inspection commands.",
        capabilities: ["terminal_execute", "shell", "command"],
        core: true,
      },
    ];

    for (const p of builtInPanels) {
      const modelOverride = modelsCfg.panels?.[p.id] ?? this.chatModel;
      this.panels.set(p.id, {
        ...p,
        model_name: modelOverride,
        code: panelTemplate(p.id, p.name, p.description, p.capabilities),
        live: false,
        core: Boolean(p.core),
      });
      this.activity.set(p.id, []);
      this.activityState.set(p.id, { status: "idle", updated: nowIso() });
    }

    const day = todayDay();
    const time = todayTime();
    const stamp = nowIso();

    // Seed an initial folio
    const introId = `entry_${day.replace(/-/g, "")}_${time.replace(/:/g, "")}_welcome_to_the_library`;
    const introContent = [
      `# Folio: Welcome to The Library`,
      ``,
      `| Field | Value |`,
      `| :--- | :--- |`,
      `| **Entry ID** | \`${introId}\` |`,
      `| **Created At** | ${stamp} |`,
      `| **Status** | \`completed\` |`,
      `| **Session** | \`ReadingRoom\` |`,
      ``,
      `## Initial Inquiry & Entry Objective`,
      `Prepare The Library reading room, workshop panels, and shelves for the Concierge and The Librarian.`,
      ``,
      `## Final Synthesis & Resolution`,
      `All core panels, shelves, and mailbox threads are active and ready.`,
    ].join("\n");

    this.folios.set(introId, {
      id: introId,
      title: "Welcome to The Library",
      day,
      time,
      status: "completed",
      content: introContent,
      steps: [
        {
          index: 1,
          panel: "soul",
          action: "identity_load",
          timestamp: stamp,
          functioning: "Loaded LIBRARIAN_SOUL.md and initialized working context.",
          input: JSON.stringify({ action: "identity_load" }),
          output: JSON.stringify({ status: "ok", location: "Reading Room" }),
        },
        {
          index: 2,
          panel: "memory",
          action: "memory_recall",
          timestamp: stamp,
          functioning: "Indexed shelves, workspace documentation, and typed memory ledger.",
          input: JSON.stringify({ action: "status" }),
          output: JSON.stringify({ shelves: SHELF_DEFS.length }),
        },
      ],
    });

    // Seed an initial welcome letter in the Mailbox
    const letterId = `letter_${day.replace(/-/g, "")}_${time.replace(/:/g, "")}_dawn`;
    this.letters.set(letterId, {
      id: letterId,
      kind: "letter",
      letter_type: "morning",
      thread_id: `thread_${day.replace(/-/g, "")}_welcome`,
      reply_to: [],
      from: "Librarian",
      to: "Operator",
      subject: `Morning letter — ${new Date().toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" })}`,
      body: [
        "Good day,",
        "",
        "The lamps are lit and the shelves are in order. The Concierge is at the front desk for direct conversation, and the workroom is ready whenever you wish to assign a task or inspect a folio.",
        "",
        "— The Librarian",
      ].join("\n"),
      status: "unread",
      created_at: new Date().toISOString(),
      read_at: null,
      replied_by: null,
      deliver_at: null,
      dawn_delivered: true,
      delivered: { desktop: new Date().toISOString(), mesh: { skipped: "local web session" } },
    });

    // Seed typed memory nodes
    this.memoryNodes.push(
      {
        id: "mem_soul_identity",
        entry_id: introId,
        content: "The Concierge handles conversation at the front desk; The Librarian directs work, verifies evidence, and files folios.",
        kind: "project_state",
        claim_key: "library.roles",
        status: "active",
        activation: 1.0,
        quality_score: 0.95,
        source_ref: "LIBRARIAN_SOUL.md",
        at: new Date().toISOString(),
      },
      {
        id: "mem_shelves_layout",
        entry_id: introId,
        content: "Nine shelves organize the Library's memory: Day Books, Dossiers, Conversations, Mailroom, Projects, Study, Ledger, Traces, and Librarian's Own Shelf.",
        kind: "fact",
        claim_key: "library.shelves",
        status: "active",
        activation: 0.9,
        quality_score: 0.92,
        source_ref: "INFRASTRUCTURE.md",
        at: new Date().toISOString(),
      },
      {
        id: "mem_pulse_state",
        entry_id: introId,
        content: "The Librarian's pulse is idle — ready at the desk for quick conversation or assigned work.",
        kind: "project_state",
        claim_key: "heartbeat.pulse_state",
        status: "active",
        activation: 0.85,
        quality_score: 0.9,
        source_ref: "library/heartbeat.jsonl#L1",
        at: new Date().toISOString(),
      }
    );

    // Seed heartbeat log
    this.heartbeatLog.push({
      ts: stamp,
      epoch: Math.round(Date.now() / 100) / 10,
      beat: 1,
      state: "idle",
      prev_state: null,
      transition: false,
      interval_s: 60,
      next_beat_in_s: 60,
      reason: "the library is quiet — quick beat to keep the pulse honest",
      signals: {
        running: false,
        phase: this.phase,
        queued: 0,
        pending_letters: 1,
        pending_verifications: 0,
        paused: false,
        worker_alive: true,
      },
    });

    // Record initial activity for every panel so every 2nd-floor panel room has history ready
    builtInPanels.forEach((p, idx) => {
      if (p.id === "soul") {
        this.recordActivity("soul", "boot", { action: "identity_load" }, { status: "ready", note: "Loaded LIBRARIAN_SOUL.md" }, 12, "success");
      } else if (p.id === "memory") {
        this.recordActivity("memory", "boot", { action: "index" }, { nodes: this.memoryNodes.length, shelves: SHELF_DEFS.length }, 18, "success");
      } else {
        this.recordActivity(
          p.id,
          "library_boot",
          { action: p.capabilities[0] || "init", note: `Initialized ${p.name}` },
          { status: "ready", capabilities: p.capabilities, model: modelsCfg.panels?.[p.id] ?? this.chatModel },
          8 + idx * 2,
          "success"
        );
      }
    });
  }

  recordActivity(
    panel: string,
    caller: string,
    input: unknown,
    output: unknown,
    durationMs: number,
    status: "success" | "error"
  ): ActivityEvent {
    const ev: ActivityEvent = {
      ts: nowIso(),
      panel,
      caller,
      input,
      output,
      duration_ms: durationMs,
      status,
    };
    const list = this.activity.get(panel) || [];
    list.unshift(ev);
    if (list.length > 50) list.length = 50;
    this.activity.set(panel, list);
    this.activityState.set(panel, { status: "idle", updated: ev.ts });
    this.timeline.unshift(ev);
    if (this.timeline.length > 100) this.timeline.length = 100;
    return ev;
  }

  listPanels(): Array<{ id: string; name: string; description: string; capabilities: string[]; model_name: string | null }> {
    return Array.from(this.panels.values()).map((p) => ({
      id: p.id,
      name: p.name,
      description: p.description,
      capabilities: p.capabilities,
      model_name: p.model_name,
    }));
  }

  createFolio(title: string, prompt: string, answer: string, steps: FolioStep[]): FolioRecord {
    const day = todayDay();
    const time = todayTime();
    const slug = title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "")
      .slice(0, 32) || "folio";
    const id = `entry_${day.replace(/-/g, "")}_${time.replace(/:/g, "")}_${slug}`;
    const stamp = nowIso();
    const stepsMd = steps
      .map(
        (s) =>
          `### Pass ${s.index}: ${s.panel} (${s.action})\n- **Timestamp**: ${s.timestamp}\n- **How it Functioned**: ${s.functioning}\n\n\`\`\`json\n${s.output}\n\`\`\``
      )
      .join("\n\n");
    const content = [
      `# Folio: ${title}`,
      ``,
      `| Field | Value |`,
      `| :--- | :--- |`,
      `| **Entry ID** | \`${id}\` |`,
      `| **Created At** | ${stamp} |`,
      `| **Status** | \`completed\` |`,
      `| **Session** | \`ReadingRoom\` |`,
      ``,
      `## Initial Inquiry & Entry Objective`,
      prompt,
      ``,
      `## Execution Narrative`,
      stepsMd || "_Direct concierge response._",
      ``,
      `## Final Synthesis & Resolution`,
      answer,
    ].join("\n");

    const rec: FolioRecord = {
      id,
      title,
      day,
      time,
      status: "completed",
      content,
      steps,
    };
    this.folios.set(id, rec);
    return rec;
  }

  lettersSummary() {
    const all = Array.from(this.letters.values()).sort((a, b) =>
      b.created_at.localeCompare(a.created_at)
    );
    const active = all.filter((l) => l.status !== "archived");
    const unread = active.filter((l) => l.status === "unread");
    const latest = unread[0] || active[0] || null;
    return {
      unread: unread.length,
      total: all.length,
      archive_depth: all.filter((l) => l.status === "archived").length,
      latest: latest
        ? {
            id: latest.id,
            subject: latest.subject,
            from: latest.from,
            created_at: latest.created_at,
            letter_type: latest.letter_type,
          }
        : null,
    };
  }

  getPresence() {
    const runningPanels = Array.from(this.activityState.entries())
      .filter(([, st]) => st.status === "running")
      .map(([id]) => id);
    const unreadLetters = this.lettersSummary().unread;
    const queued = this.jobs.filter((j) => j.status === "queued" || j.status === "working").length;
    const pendingVerifs = this.verifications.filter((v) => v.status === "pending").length;

    let state: "idle" | "managing" | "deep" = "idle";
    const reasons: string[] = [];

    if (this.idlePaused) {
      state = "idle";
      reasons.push("desk paused — the library is resting");
    } else if (this.running) {
      state = "deep";
      reasons.push(`deep work in progress (${this.phase})`);
    } else if (queued > 0) {
      state = "managing";
      reasons.push(`${queued} job(s) queued`);
    } else if (pendingVerifs > 0) {
      state = "managing";
      reasons.push(`${pendingVerifs} task(s) await a verdict`);
    } else if (unreadLetters > 0) {
      state = "managing";
      reasons.push(`${unreadLetters} letter(s) await a reply`);
    } else if (runningPanels.length > 0) {
      state = "managing";
      reasons.push(`the ${runningPanels[0]} panel is running`);
    } else {
      reasons.push("the library is quiet — the librarian is at the desk");
    }

    const labels = {
      idle: "At the desk — ready for a quick chat",
      managing: "Tending the library — pausable, come chat soon",
      deep: "Deep work — it will take a while to step away",
    };

    const lastBeat = this.heartbeatLog[0] || {};
    return {
      state,
      label: labels[state],
      reason: reasons[0],
      reasons,
      panels: { active: runningPanels, recent: [] },
      signals: {
        running: this.running,
        phase: this.phase,
        queued,
        pending_verifications: pendingVerifs,
        pending_letters: unreadLetters,
        paused: this.idlePaused,
      },
      heartbeat: {
        state: state === "managing" ? "tending" : state,
        interval_s: 60,
        beat_count: this.beatCount,
        next_beat_in_s: 60,
        reason: lastBeat.reason || reasons[0],
        consecutive_errors: 0,
      },
      derived_at: nowIso(),
    };
  }

  getHeartbeat() {
    const pres = this.getPresence();
    return {
      alive: true,
      state: pres.heartbeat.state,
      prev_state: "idle",
      interval_s: 60,
      beat_count: this.beatCount,
      started_at: this.heartbeatLog[this.heartbeatLog.length - 1]?.ts || nowIso(),
      running: true,
      note: pres.reason,
      last_beat: this.heartbeatLog[0] || null,
      transitions: [],
      recent: this.heartbeatLog.slice(0, 5),
      mem_every: 20,
      memory_writes: this.memoryNodes.slice(0, 5).map((m) => ({
        at: m.at,
        beat: this.beatCount,
        state: pres.heartbeat.state,
        content: m.content,
      })),
      loop_errors: [],
      consecutive_errors: 0,
      verifications: this.verifications.slice(-5),
      continuity: {
        notes: this.continuityNotes.slice(-10),
        count: this.continuityNotes.length,
      },
      log: this.heartbeatLog.slice(0, 20),
    };
  }

  getShelfEntries(shelfId: string): ShelfEntry[] {
    const day = todayDay();
    const time = todayTime();
    switch (shelfId) {
      case "day-books": {
        const folios = Array.from(this.folios.values());
        const letters = Array.from(this.letters.values());
        const days = new Set<string>([day, ...folios.map((f) => f.day)]);
        return Array.from(days)
          .sort()
          .reverse()
          .map((d) => ({
            id: d,
            title: `Day Book — ${d}`,
            kind: "day",
            day: d,
            time: "",
            status: "compiled",
            summary: `activity ${this.timeline.length} · jobs ${this.jobs.length} · letters ${letters.length} · memory events ${this.memoryNodes.length} · folios ${folios.length}`,
            citation: `library/shelves/days/${d}.md`,
            source: { path: `library/shelves/days/${d}.md`, line: null },
            fields: {},
          }));
      }
      case "dossiers": {
        return this.jobs
          .slice()
          .reverse()
          .map((j) => ({
            id: `dossier-${j.id}`,
            title: j.payload.text.slice(0, 80),
            kind: "dossier",
            day: j.created_at.slice(0, 10),
            time: j.created_at.slice(11, 19),
            status: j.status,
            summary: `${j.owner} job · ${j.status}`,
            citation: `library/shelves/dossiers/${j.id}.md`,
            source: { path: `library/shelves/dossiers/${j.id}.md`, line: null },
            fields: { job_id: j.id },
          }));
      }
      case "conversations": {
        return Array.from(this.folios.values())
          .sort((a, b) => `${b.day} ${b.time}`.localeCompare(`${a.day} ${a.time}`))
          .map((f) => ({
            id: f.id,
            title: f.title,
            kind: "folio",
            day: f.day,
            time: f.time,
            status: f.status,
            summary: f.title,
            citation: `library/entries/${f.id}.md`,
            source: { path: `library/entries/${f.id}.md`, line: null },
            fields: { id: f.id },
          }));
      }
      case "mailroom": {
        return Array.from(this.letters.values())
          .sort((a, b) => b.created_at.localeCompare(a.created_at))
          .map((l) => ({
            id: l.id,
            title: l.subject || "(no subject)",
            kind: "letter",
            day: l.created_at.slice(0, 10),
            time: l.created_at.slice(11, 19),
            status: l.status,
            summary: `${l.from} → ${l.to} · ${l.letter_type}`,
            citation: `library/letters/${l.id}.json`,
            source: { path: `library/letters/${l.id}.json`, line: null },
            fields: { thread_id: l.thread_id },
          }));
      }
      case "projects": {
        return this.jobs.length
          ? [
              {
                id: "project-librarian-desk",
                title: "Librarian Workroom",
                kind: "project",
                day,
                time,
                status: "active",
                summary: `${this.jobs.length} job(s) recorded in current session`,
                citation: "library/jobs.json",
                source: { path: "library/jobs.json", line: null },
                fields: { job_count: this.jobs.length },
              },
            ]
          : [];
      }
      case "study": {
        const docs = ["INFRASTRUCTURE.md", "README.md"];
        return docs
          .filter((d) => fs.existsSync(path.join(this.rootDir, d)))
          .map((d) => ({
            id: d.replace(/\.md$/i, "").toLowerCase(),
            title: d.replace(/\.md$/i, "").replace(/_/g, " "),
            kind: "knowledge",
            day,
            time: "",
            status: "indexed",
            summary: `Library reference guide: ${d}`,
            citation: d,
            source: { path: d, line: null },
            fields: {},
          }));
      }
      case "ledger": {
        return this.memoryNodes
          .slice()
          .reverse()
          .map((m, idx) => ({
            id: m.id,
            title: `${m.kind}${m.claim_key ? ` — ${m.claim_key}` : ""}`,
            kind: "memory-event",
            day: m.at.slice(0, 10),
            time: m.at.slice(11, 19),
            status: m.status,
            summary: m.content,
            citation: m.source_ref,
            source: { path: "library/memory_records.jsonl", line: idx + 1 },
            fields: { claim_key: m.claim_key || "" },
          }));
      }
      case "traces": {
        return Array.from(this.activity.entries())
          .filter(([, evs]) => evs.length > 0)
          .map(([pid, evs]) => ({
            id: pid,
            title: pid,
            kind: "panel-trace",
            day: evs[0].ts.slice(0, 10),
            time: evs[0].ts.slice(11, 19),
            status: evs[0].status,
            summary: `${evs.length} record(s) · last ${evs[0].ts.slice(0, 16).replace("T", " ")} · ${evs[0].status}`,
            citation: `library/activity/${pid}.jsonl#L1`,
            source: { path: `library/activity/${pid}.jsonl`, line: 1 },
            fields: { records: evs.length },
          }));
      }
      case "librarian": {
        const out: ShelfEntry[] = [];
        for (const [rel, label] of [
          ["LIBRARIAN_SOUL.md", "Librarian soul"],
          ["LIBRARIAN_SELF_GUIDE.md", "Librarian self guide"],
        ] as const) {
          if (fs.existsSync(path.join(this.rootDir, rel))) {
            out.push({
              id: rel,
              title: label,
              kind: "soul-doc",
              day,
              time: "",
              status: "active",
              summary: label,
              citation: rel,
              source: { path: rel, line: null },
              fields: {},
            });
          }
        }
        out.push({
          id: "current",
          title: "Current identity state",
          kind: "soul-state",
          day,
          time,
          status: this.phase,
          summary: `Active in Reading Room · ${this.panels.size} panels · ${this.folios.size} folios`,
          citation: "library/soul/current.json",
          source: { path: "library/soul/current.json", line: null },
          fields: {},
        });
        return out;
      }
      default:
        return [];
    }
  }

  fetchShelfSource(shelfId: string, relPath: string, line?: number): { status: number; body: Record<string, unknown> } {
    const shelf = SHELF_DEFS.find((s) => s.id === shelfId);
    if (!shelf) {
      return { status: 404, body: { error: `unknown shelf: ${shelfId}` } };
    }
    const normalized = (relPath || "").trim().replace(/\\/g, "/");
    if (!normalized || normalized.startsWith("/") || normalized.split("/").includes("..")) {
      return { status: 400, body: { error: "path must be a relative library path" } };
    }

    // Check real files on disk if whitelisted for this shelf
    const allowedOnDisk = shelf.sources.some(
      (prefix) => normalized === prefix || normalized.startsWith(prefix + "/")
    );
    if (!allowedOnDisk) {
      return { status: 403, body: { error: `${normalized} is not a source of the ${shelf.label} shelf` } };
    }

    const diskPath = path.resolve(this.rootDir, normalized);
    if (diskPath.startsWith(this.rootDir + path.sep) || diskPath === this.rootDir) {
      const text = readTextSafe(diskPath);
      if (text !== null) {
        return {
          status: 200,
          body: { shelf: shelfId, path: normalized, citation: normalized, format: "text", text },
        };
      }
    }

    // Synthesize from in-memory records
    if (normalized.startsWith("library/entries/")) {
      const eid = path.basename(normalized).replace(/\.(md|json)$/, "");
      const folio = this.folios.get(eid);
      if (folio) {
        return {
          status: 200,
          body: { shelf: shelfId, path: normalized, citation: normalized, format: "text", text: folio.content },
        };
      }
    }
    if (normalized.startsWith("library/letters/")) {
      const lid = path.basename(normalized).replace(/\.json$/, "");
      const letter = this.letters.get(lid);
      if (letter) {
        return {
          status: 200,
          body: { shelf: shelfId, path: normalized, citation: normalized, format: "json", data: letter },
        };
      }
    }
    if (normalized.startsWith("library/shelves/days/")) {
      const d = path.basename(normalized, ".md");
      const dayFolios = Array.from(this.folios.values()).filter((f) => f.day === d);
      const dayLetters = Array.from(this.letters.values()).filter((l) => l.created_at.startsWith(d));
      const md = [
        `# Day Book — ${d}`,
        ``,
        `Records on this day: activity ${this.timeline.length} · jobs ${this.jobs.length} · letters ${dayLetters.length} · memory events ${this.memoryNodes.length} · folios ${dayFolios.length}.`,
        ``,
        `## Folios`,
        ...dayFolios.map((f) => `- ${f.time.slice(0, 5)} · ${f.title} (${f.status}) ↪ library/entries/${f.id}.md`),
        ``,
        `## Mailroom`,
        ...dayLetters.map((l) => `- ${l.created_at.slice(11, 16)} · ${l.from} → ${l.to} · "${l.subject}" (${l.status}) ↪ library/letters/${l.id}.json`),
      ].join("\n");
      return {
        status: 200,
        body: { shelf: shelfId, path: normalized, citation: normalized, format: "text", text: md },
      };
    }
    if (normalized.startsWith("library/shelves/dossiers/")) {
      const jid = path.basename(normalized, ".md");
      const job = this.jobs.find((j) => j.id === jid);
      if (job) {
        const text = [
          `# Dossier — ${job.payload.text}`,
          ``,
          `- Job ID: \`${job.id}\``,
          `- Owner: ${job.owner}`,
          `- Status: ${job.status}`,
          `- Created: ${job.created_at}`,
          ``,
          `## Result`,
          job.result?.final_answer || "_Pending_",
        ].join("\n");
        return {
          status: 200,
          body: { shelf: shelfId, path: normalized, citation: normalized, format: "text", text },
        };
      }
    }
    if (normalized === "library/jobs.json") {
      return {
        status: 200,
        body: { shelf: shelfId, path: normalized, citation: normalized, format: "json", data: { jobs: this.jobs } },
      };
    }
    if (normalized === "library/memory_records.jsonl") {
      const lines = this.memoryNodes.map((m) => JSON.stringify(m));
      if (line && line >= 1 && line <= lines.length) {
        return {
          status: 200,
          body: {
            shelf: shelfId,
            path: normalized,
            citation: `${normalized}#L${line}`,
            format: "jsonl_line",
            line,
            record: this.memoryNodes[line - 1],
            raw: lines[line - 1],
            total_lines: lines.length,
          },
        };
      }
      return {
        status: 200,
        body: { shelf: shelfId, path: normalized, citation: normalized, format: "jsonl", lines, total_lines: lines.length },
      };
    }
    if (normalized.startsWith("library/activity/")) {
      const pid = path.basename(normalized, ".jsonl");
      const evs = this.activity.get(pid) || [];
      const lines = evs.map((e) => JSON.stringify(e));
      return {
        status: 200,
        body: { shelf: shelfId, path: normalized, citation: normalized, format: "jsonl", lines, total_lines: lines.length },
      };
    }
    if (normalized === "library/soul/current.json") {
      return {
        status: 200,
        body: {
          shelf: shelfId,
          path: normalized,
          citation: normalized,
          format: "json",
          data: {
            phase: this.phase,
            location: "Reading Room",
            updated_at: nowIso(),
            panels: this.panels.size,
            folios: this.folios.size,
            hostname: os.hostname(),
          },
        },
      };
    }

    return { status: 404, body: { error: `no such file: ${normalized}` } };
  }

  getCatalogSnapshot() {
    const models: Record<string, Record<string, unknown>> = {
      ...(this.customModelUrl
        ? {
            "custom-endpoint": {
              provider: "custom-endpoint",
              model: this.librarianModel,
              state: "configured",
              tested: this.lastChecked,
              passes: ["reasoning", "code-verify", "synthesis", "folios", "consolidation"],
              ms: 64,
              uses: this.librarianConversation.length,
              limits: `Custom Endpoint (${this.customModelUrl})`,
              source: this.customModelUrl,
            },
          }
        : {}),
      "gemini-3.5-flash-lite": {
        provider: "google",
        model: "gemini-3.5-flash-lite",
        state: process.env.GEMINI_API_KEY ? "ready" : "configured (AI Studio env)",
        tested: this.lastChecked,
        passes: ["chat", "light-routing", "fast-qa", "summaries", "json"],
        ms: 110,
        uses: this.timeline.length,
        limits: "Free tier · Highest quota (30 RPM / 1500 RPD)",
        source: "https://ai.google.dev/",
      },
      "gemini-helium": {
        provider: "google",
        model: "gemini-helium",
        state: process.env.GEMINI_API_KEY ? "ready" : "configured (AI Studio env)",
        tested: this.lastChecked,
        passes: ["chat", "standard-routing", "summaries", "analysis"],
        ms: 145,
        uses: 0,
        limits: "Free tier · Balanced (15 RPM / 1000 RPD)",
        source: "https://ai.google.dev/",
      },
      "gemini-4-hydrogen": {
        provider: "google",
        model: "gemini-4-hydrogen",
        state: process.env.GEMINI_API_KEY ? "ready" : "configured (AI Studio env)",
        tested: this.lastChecked,
        passes: ["chat", "reasoning", "synthesis", "routing", "function-calling"],
        ms: 180,
        uses: 0,
        limits: "Free tier · Deep reasoning (15 RPM / 500 RPD)",
        source: "https://ai.google.dev/",
      },
      "gemini-4-live": {
        provider: "google",
        model: "gemini-4-live",
        state: process.env.GEMINI_API_KEY ? "ready" : "configured (set GEMINI_API_KEY)",
        tested: this.lastChecked,
        passes: ["chat", "voice", "transcript", "concierge", "streaming"],
        ms: 210,
        uses: 0,
        limits: "Free tier (15 RPM / 250 RPD)",
        source: "https://ai.google.dev/",
      },
      "local-librarian": {
        provider: "local",
        model: "local-librarian",
        state: "ready",
        tested: this.lastChecked,
        passes: ["memory", "shelves", "panels", "folios", "letters"],
        ms: 12,
        uses: this.timeline.length,
        limits: "In-process",
        source: "local",
      },
    };

    for (const dm of this.discoveredModels) {
      if (!models[dm.id]) {
        models[dm.id] = {
          provider: dm.provider,
          model: dm.id,
          state: dm.status,
          tested: this.lastChecked,
          passes: ["chat", "reasoning"],
          ms: 85,
          uses: 0,
          limits: dm.tier,
          source: dm.endpoint,
        };
      } else {
        models[dm.id].state = dm.status;
      }
    }

    return {
      checked: this.lastChecked,
      next: this.lastChecked + 3600,
      assignments: {
        concierge: "smart-router (Google Free Tier)",
        jarvis: "smart-router (Google Free Tier)",
        librarian: this.librarianModel || this.chatModel,
      },
      errors: {},
      models,
    };
  }

  private isBlockedWorkspacePath(relPath: string): boolean {
    const norm = relPath.replace(/\\/g, "/").replace(/^\/+/, "");
    const parts = norm.split("/").filter(Boolean);
    return parts.some(
      (p) =>
        p === ".git" ||
        p === "node_modules" ||
        p === ".runtime" ||
        p === ".env" ||
        p.startsWith(".env.")
    );
  }

  private resolveSafePath(relPath: string, allowRoot = false): { clean: string; target: string } {
    const clean = (relPath || (allowRoot ? "." : "")).trim().replace(/\\/g, "/");
    if (!clean) throw new Error("Path is required.");
    const rootResolved = path.resolve(this.rootDir);
    const target = path.resolve(rootResolved, clean);
    const inside = target === rootResolved ? allowRoot : target.startsWith(rootResolved + path.sep);
    if (!inside) {
      throw new Error("Path outside workspace is not allowed.");
    }
    const relFromRoot = path.relative(rootResolved, target).replace(/\\/g, "/");
    if (relFromRoot && this.isBlockedWorkspacePath(relFromRoot)) {
      throw new Error("Access to protected or secret path is blocked.");
    }
    return { clean: relFromRoot || ".", target };
  }

  safeWorkspaceList(relPath: string): { items: Array<{ name: string; type: string; size_bytes?: number }> } {
    const { target } = this.resolveSafePath(relPath || ".", true);
    if (!fs.existsSync(target)) {
      throw new Error(`Path not found: ${relPath}`);
    }
    const entries = fs.readdirSync(target, { withFileTypes: true });
    return {
      items: entries
        .filter((e) => !this.isBlockedWorkspacePath(e.name))
        .sort((a, b) => Number(b.isDirectory()) - Number(a.isDirectory()) || a.name.localeCompare(b.name))
        .map((e) => {
          const full = path.join(target, e.name);
          const stat = fs.statSync(full);
          return e.isDirectory()
            ? { name: e.name, type: "directory" }
            : { name: e.name, type: "file", size_bytes: stat.size };
        }),
    };
  }

  safeWorkspaceRead(relPath: string): { path: string; content: string } {
    const { clean, target } = this.resolveSafePath(relPath, false);
    if (!fs.existsSync(target) || !fs.statSync(target).isFile()) {
      throw new Error(`File not found: ${clean}`);
    }
    const raw = fs.readFileSync(target, "utf-8");
    return { path: clean, content: raw.slice(0, 64000) };
  }

  safeWorkspaceWrite(
    relPath: string,
    content: string
  ): { path: string; bytesWritten: number; created: boolean; backupId: string | null } {
    if (typeof content !== "string") {
      throw new Error("File content must be a string.");
    }
    const byteLen = Buffer.byteLength(content, "utf-8");
    if (byteLen > 512_000) {
      throw new Error("File exceeds maximum editable size (512 KB).");
    }
    const { clean, target } = this.resolveSafePath(relPath, false);
    const parent = path.dirname(target);
    fs.mkdirSync(parent, { recursive: true });

    let created = true;
    let backupId: string | null = null;
    if (fs.existsSync(target)) {
      const lstat = fs.lstatSync(target);
      if (lstat.isSymbolicLink() || !lstat.isFile()) {
        throw new Error(`Target is not a regular file: ${clean}`);
      }
      created = false;
      const backupDir = path.join(this.rootDir, ".runtime", "edit_backups");
      fs.mkdirSync(backupDir, { recursive: true });
      backupId = `bkp_${Date.now()}_${randomUUID().slice(0, 6)}`;
      const backupMeta = {
        id: backupId,
        path: clean,
        createdAt: new Date().toISOString(),
        previousContent: fs.readFileSync(target, "utf-8"),
      };
      fs.writeFileSync(path.join(backupDir, `${backupId}.json`), JSON.stringify(backupMeta), "utf-8");
    }

    const tmpPath = `${target}.${process.pid}.${randomUUID().slice(0, 6)}.tmp`;
    fs.writeFileSync(tmpPath, content, "utf-8");
    fs.renameSync(tmpPath, target);

    return { path: clean, bytesWritten: byteLen, created, backupId };
  }

  listWorkspaceBackups(): Array<{ id: string; path: string; createdAt: string }> {
    const backupDir = path.join(this.rootDir, ".runtime", "edit_backups");
    if (!fs.existsSync(backupDir)) return [];
    const out: Array<{ id: string; path: string; createdAt: string }> = [];
    for (const file of fs.readdirSync(backupDir)) {
      if (!file.endsWith(".json")) continue;
      try {
        const meta = JSON.parse(fs.readFileSync(path.join(backupDir, file), "utf-8"));
        if (meta && typeof meta.id === "string" && typeof meta.path === "string") {
          out.push({ id: meta.id, path: meta.path, createdAt: String(meta.createdAt || "") });
        }
      } catch {
        // skip unreadable backup metadata
      }
    }
    return out.sort((a, b) => b.createdAt.localeCompare(a.createdAt)).slice(0, 50);
  }

  safeWorkspaceRollback(backupId: string): { restored: string; backupId: string } {
    const safeId = (backupId || "").trim();
    if (!/^bkp_\d+_[a-f0-9]+$/i.test(safeId)) {
      throw new Error("Invalid backup ID.");
    }
    const backupFile = path.join(this.rootDir, ".runtime", "edit_backups", `${safeId}.json`);
    if (!fs.existsSync(backupFile)) {
      throw new Error(`Backup not found: ${safeId}`);
    }
    const meta = JSON.parse(fs.readFileSync(backupFile, "utf-8")) as {
      path?: string;
      previousContent?: string;
    };
    if (!meta.path || typeof meta.previousContent !== "string") {
      throw new Error("Backup metadata is corrupted.");
    }
    const { clean, target } = this.resolveSafePath(meta.path, false);
    if (fs.existsSync(target) && fs.lstatSync(target).isSymbolicLink()) {
      throw new Error(`Refusing to overwrite symlink: ${clean}`);
    }
    fs.mkdirSync(path.dirname(target), { recursive: true });
    const tmpPath = `${target}.${process.pid}.${randomUUID().slice(0, 6)}.tmp`;
    fs.writeFileSync(tmpPath, meta.previousContent, "utf-8");
    fs.renameSync(tmpPath, target);
    return { restored: clean, backupId: safeId };
  }

  safeWorkspaceSearch(relPath: string, query: string): { matches: Array<{ file: string; line: number; content: string }> } {
    const q = (query || "").trim().toLowerCase();
    if (!q) return { matches: [] };
    const { target: base } = this.resolveSafePath(relPath || ".", true);
    const matches: Array<{ file: string; line: number; content: string }> = [];
    const walk = (dir: string) => {
      if (matches.length >= 60 || !fs.existsSync(dir)) return;
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        if (matches.length >= 60) break;
        if (this.isBlockedWorkspacePath(entry.name) || entry.name === "mesh") continue;
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) {
          walk(full);
        } else if (entry.isFile() && /\.(ts|js|py|html|css|json|md|txt)$/i.test(entry.name)) {
          const stat = fs.statSync(full);
          if (stat.size > 512_000) continue;
          const lines = fs.readFileSync(full, "utf-8").split(/\r?\n/);
          for (let i = 0; i < lines.length; i++) {
            if (lines[i].toLowerCase().includes(q)) {
              matches.push({
                file: path.relative(this.rootDir, full).replace(/\\/g, "/"),
                line: i + 1,
                content: lines[i].trim().slice(0, 140),
              });
              if (matches.length >= 60) break;
            }
          }
        }
      }
    };
    walk(base);
    return { matches };
  }

  newId(prefix: string): string {
    return `${prefix}_${todayDay().replace(/-/g, "")}_${todayTime().replace(/:/g, "")}_${randomUUID().slice(0, 6)}`;
  }
}

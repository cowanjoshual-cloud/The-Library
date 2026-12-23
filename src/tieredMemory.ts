import fs from "node:fs";
import path from "node:path";
import { randomUUID } from "node:crypto";
import type { FolioRecord, LibraryStore, MemoryNode } from "./libraryStore.ts";
import {
  evaluateMemoryHealth,
  retrieveAndPackMemory,
  type MemoryHealthReport,
  type PackedMemoryResult,
} from "./memoryBrain.ts";

export interface WorkingStep {
  stepIndex: number;
  panel: string;
  action: string;
  inputSnippet: string;
  outputSnippet: string;
  discoveredFacts: string[];
  timestamp: string;
  durationMs: number;
  status: "success" | "error";
  promptInjected?: string;
  tokensIn?: number;
  tokensOut?: number;
  totalTokens?: number;
}

export interface WorkingTrace {
  id: string;
  persona: "concierge" | "librarian" | "council";
  userQuery: string;
  startedAt: string;
  completedAt?: string;
  steps: WorkingStep[];
  distilledFacts: string[];
  status: "in_progress" | "synthesizing" | "completed" | "error";
  finalAnswer?: string;
  modelUsed?: string;
}

export interface SemanticSearchResult {
  node: MemoryNode;
  relevanceScore: number;
}

export interface EpisodicSearchResult {
  folio: FolioRecord;
  relevanceScore: number;
  excerpt: string;
}

export class TieredMemorySystem {
  private readonly store: LibraryStore;
  private readonly workingTraces = new Map<string, WorkingTrace>();
  private activeTraceId: string | null = null;
  private readonly listeners: Array<(event: { type: string; data: unknown }) => void> = [];
  private consolidationTimer: NodeJS.Timeout | null = null;
  private readonly consolidatedFolioIds: Set<string> = new Set();
  private readonly ledgerFile: string;

  constructor(store: LibraryStore, rootDir: string = process.cwd()) {
    this.store = store;
    this.ledgerFile = path.join(rootDir, ".runtime", "memory_ledger.json");
    this.loadFromDisk();
  }

  private loadFromDisk(): void {
    try {
      if (!fs.existsSync(this.ledgerFile)) return;
      const raw = fs.readFileSync(this.ledgerFile, "utf8");
      const parsed = JSON.parse(raw) as {
        workingTraces?: WorkingTrace[];
        folios?: FolioRecord[];
        claims?: MemoryNode[];
        consolidatedFolioIds?: string[];
      };

      if (Array.isArray(parsed.workingTraces)) {
        for (const t of parsed.workingTraces) {
          if (t && typeof t.id === "string") {
            this.workingTraces.set(t.id, t);
          }
        }
      }

      if (Array.isArray(parsed.folios)) {
        for (const f of parsed.folios) {
          if (f && typeof f.id === "string") {
            this.store.folios.set(f.id, f);
          }
        }
      }

      if (Array.isArray(parsed.claims)) {
        // Restore persisted Tier 3 claims exactly so edits, supersedes, and deletes survive restarts
        const restored = parsed.claims.filter(
          (c) => c && typeof c.id === "string" && typeof c.content === "string"
        );
        this.store.memoryNodes.splice(0, this.store.memoryNodes.length, ...restored);
      }

      if (Array.isArray(parsed.consolidatedFolioIds)) {
        for (const id of parsed.consolidatedFolioIds) {
          if (typeof id === "string") this.consolidatedFolioIds.add(id);
        }
      }
    } catch {
      // Corrupt or unreadable ledger should not prevent startup
    }
  }

  saveToDisk(): void {
    try {
      const dir = path.dirname(this.ledgerFile);
      if (!fs.existsSync(dir)) {
        fs.mkdirSync(dir, { recursive: true });
      }
      const traces = Array.from(this.workingTraces.values())
        .sort((a, b) => b.startedAt.localeCompare(a.startedAt))
        .slice(0, 100);
      const folios = Array.from(this.store.folios.values());
      const payload = {
        version: 1,
        savedAt: new Date().toISOString(),
        workingTraces: traces,
        folios,
        claims: this.store.memoryNodes,
        consolidatedFolioIds: Array.from(this.consolidatedFolioIds),
      };
      const tmp = `${this.ledgerFile}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), "utf8");
      fs.renameSync(tmp, this.ledgerFile);
    } catch {
      // Best-effort local persistence
    }
  }

  mergeIncomingClaims(incoming: MemoryNode[], sourceLabel = "peer_sync"): {
    accepted: number;
    skipped: number;
    total: number;
  } {
    let accepted = 0;
    let skipped = 0;

    for (const raw of incoming) {
      if (!raw || typeof raw.content !== "string" || !raw.content.trim()) {
        skipped++;
        continue;
      }
      if (raw.status && raw.status !== "active") {
        skipped++;
        continue;
      }

      const key = String(raw.claim_key || "").trim();
      const content = raw.content.trim();
      const incomingAt = raw.at ? Date.parse(raw.at) : 0;

      const existing = key
        ? this.getClaimByKey(key)
        : this.store.memoryNodes.find((n) => n.status === "active" && n.content === content);

      if (existing) {
        const existingAt = existing.at ? Date.parse(existing.at) : 0;
        if (existing.content === content || (incomingAt && existingAt && incomingAt <= existingAt)) {
          skipped++;
          continue;
        }
        existing.status = "superseded";
      }

      const merged: MemoryNode = {
        id: `claim_${Date.now()}_${randomUUID().slice(0, 4)}`,
        entry_id: String(raw.entry_id || sourceLabel),
        content,
        kind: String(raw.kind || "fact"),
        claim_key: key || `synced.${randomUUID().slice(0, 6)}`,
        status: "active",
        activation: typeof raw.activation === "number" ? raw.activation : 0.9,
        quality_score: typeof raw.quality_score === "number" ? raw.quality_score : 0.92,
        source_ref: `${sourceLabel}:${String(raw.source_ref || raw.id || "remote")}`,
        at: raw.at || new Date().toISOString(),
      };
      this.store.memoryNodes.unshift(merged);
      accepted++;
    }

    if (accepted > 0) {
      this.saveToDisk();
      this.emit("claim_committed", { source: sourceLabel, accepted });
    }

    return { accepted, skipped, total: incoming.length };
  }

  // =========================================================================
  // Live Event Subscriptions (SSE / WebSocket / Polling)
  // =========================================================================
  subscribe(callback: (event: { type: string; data: unknown }) => void): () => void {
    this.listeners.push(callback);
    return () => {
      const idx = this.listeners.indexOf(callback);
      if (idx >= 0) this.listeners.splice(idx, 1);
    };
  }

  private emit(type: string, data: unknown): void {
    for (const cb of this.listeners) {
      try {
        cb({ type, data });
      } catch {
        // ignore subscriber errors
      }
    }
  }

  // =========================================================================
  // Tier 1: Active Working Memory (Scratchpad for Single Stream of Thought)
  // =========================================================================
  startTrace(userQuery: string, persona: "concierge" | "librarian" | "council" = "concierge"): WorkingTrace {
    const id = `trace_${Date.now()}_${randomUUID().slice(0, 6)}`;
    const trace: WorkingTrace = {
      id,
      persona,
      userQuery: userQuery.trim(),
      startedAt: new Date().toISOString(),
      steps: [],
      distilledFacts: [],
      status: "in_progress",
    };
    this.workingTraces.set(id, trace);
    this.activeTraceId = id;
    this.saveToDisk();
    this.emit("trace_started", trace);
    return trace;
  }

  appendStep(traceId: string, step: Omit<WorkingStep, "stepIndex" | "timestamp">): WorkingStep {
    const trace = this.workingTraces.get(traceId);
    if (!trace) throw new Error(`Working trace ${traceId} not found`);

    const fullStep: WorkingStep = {
      ...step,
      stepIndex: trace.steps.length + 1,
      timestamp: new Date().toISOString(),
    };
    trace.steps.push(fullStep);

    for (const fact of fullStep.discoveredFacts) {
      if (fact && !trace.distilledFacts.includes(fact)) {
        trace.distilledFacts.push(fact);
      }
    }

    this.saveToDisk();
    this.emit("trace_step", { traceId, step: fullStep });
    return fullStep;
  }

  setTraceStatus(traceId: string, status: WorkingTrace["status"]): void {
    const trace = this.workingTraces.get(traceId);
    if (trace) {
      trace.status = status;
      this.saveToDisk();
      this.emit("trace_updated", trace);
    }
  }

  finishTrace(traceId: string, finalAnswer: string, modelUsed?: string): WorkingTrace {
    const trace = this.workingTraces.get(traceId);
    if (!trace) throw new Error(`Working trace ${traceId} not found`);

    trace.status = "completed";
    trace.completedAt = new Date().toISOString();
    trace.finalAnswer = finalAnswer;
    trace.modelUsed = modelUsed;

    // Immediately commit to Tier 2 (Episodic Folio) via Write-First Protocol
    this.saveFolioFromTrace(trace);

    if (this.activeTraceId === traceId) {
      this.activeTraceId = null;
    }

    this.saveToDisk();
    this.emit("trace_completed", trace);
    return trace;
  }

  getActiveTrace(): WorkingTrace | null {
    if (!this.activeTraceId) return null;
    return this.workingTraces.get(this.activeTraceId) || null;
  }

  getTrace(id: string): WorkingTrace | null {
    return this.workingTraces.get(id) || null;
  }

  listRecentTraces(limit = 15): WorkingTrace[] {
    return Array.from(this.workingTraces.values())
      .sort((a, b) => b.startedAt.localeCompare(a.startedAt))
      .slice(0, limit);
  }

  // =========================================================================
  // Tier 2: Episodic Folios (Chronological Sessions & Adventure History)
  // =========================================================================
  saveFolioFromTrace(trace: WorkingTrace): FolioRecord {
    const d = new Date(trace.startedAt);
    const day = d.toISOString().split("T")[0];
    const time = d.toTimeString().split(" ")[0];
    const folioId = `entry_${day.replace(/-/g, "")}_${time.replace(/:/g, "")}_${randomUUID().slice(0, 4)}`;

    const title = trace.userQuery.length > 50
      ? `${trace.userQuery.slice(0, 47)}…`
      : trace.userQuery || "Library Consultation";

    const steps = trace.steps.map((st, i) => ({
      index: i + 1,
      panel: st.panel,
      action: st.action,
      functioning: `${st.panel}.${st.action}: ${st.inputSnippet.slice(0, 80)}`,
      input: st.inputSnippet,
      output: st.outputSnippet,
      timestamp: st.timestamp,
    }));

    const markdownContent = [
      `# ${title}`,
      ``,
      `| Field | Value |`,
      `|---|---|`,
      `| **Status** | \`CLOSED\` |`,
      `| **Persona** | \`${trace.persona}\` |`,
      `| **Model** | \`${trace.modelUsed || "smart-router"}\` |`,
      `| **Timestamp** | \`${trace.startedAt}\` |`,
      ``,
      `## User Query`,
      trace.userQuery,
      ``,
      `## Single Stream of Thought Trace (${steps.length} atomic step${steps.length === 1 ? "" : "s"})`,
      ...steps.map(
        (s) => `- **Step ${s.index} [${s.panel}]** \`${s.action}\`: ${s.input} → ${s.output.slice(0, 120)}`
      ),
      ``,
      `## Synthesized Answer`,
      trace.finalAnswer || "(No answer recorded)",
      ``,
      trace.distilledFacts.length ? `## Distilled Key Takeaways\n${trace.distilledFacts.map((f) => `- ${f}`).join("\n")}` : "",
    ]
      .filter(Boolean)
      .join("\n");

    const record: FolioRecord = {
      id: folioId,
      title,
      day,
      time,
      status: "closed",
      content: markdownContent,
      steps,
    };

    this.store.folios.set(folioId, record);
    this.saveToDisk();
    this.emit("folio_created", record);
    return record;
  }

  recallEpisodic(query: string, limit = 4): EpisodicSearchResult[] {
    if (!query.trim()) {
      return Array.from(this.store.folios.values())
        .slice(-limit)
        .reverse()
        .map((f) => ({
          folio: f,
          relevanceScore: 1.0,
          excerpt: (f.content || "").replace(/^[#|].*$/gm, "").replace(/\s+/g, " ").trim().slice(0, 200),
        }));
    }

    const packed = retrieveAndPackMemory({
      query,
      claims: [],
      folios: Array.from(this.store.folios.values()),
      tokenBudget: 800,
      maxItems: limit,
      threshold: 0.14,
      includeFolios: true,
    });

    return packed.selected
      .filter((s) => s.tier === "folio")
      .map((s) => {
        const folio = this.store.folios.get(s.id);
        return folio
          ? { folio, relevanceScore: s.scores.finalScore, excerpt: s.text }
          : null;
      })
      .filter((x): x is EpisodicSearchResult => Boolean(x));
  }

  listFolios(limit = 20): FolioRecord[] {
    return Array.from(this.store.folios.values())
      .sort((a, b) => b.id.localeCompare(a.id))
      .slice(0, limit);
  }

  getFolio(id: string): FolioRecord | null {
    return this.store.folios.get(id) || null;
  }

  // =========================================================================
  // Tier 3: Semantic Claims Ledger (Verified Durable Facts & Knowledge)
  // =========================================================================
  packContext(
    query: string,
    options?: {
      tokenBudget?: number;
      maxItems?: number;
      threshold?: number;
      includeFolios?: boolean;
      reinforce?: boolean;
    }
  ): PackedMemoryResult {
    const result = retrieveAndPackMemory({
      query,
      claims: this.store.memoryNodes,
      folios: Array.from(this.store.folios.values()),
      tokenBudget: options?.tokenBudget ?? 140,
      maxItems: options?.maxItems ?? 5,
      threshold: options?.threshold ?? 0.22,
      includeFolios: options?.includeFolios ?? true,
    });

    if (options?.reinforce && result.selected.length > 0) {
      let reinforcedAny = false;
      const nowIso = new Date().toISOString();
      for (const item of result.selected) {
        if (item.tier !== "claim") continue;
        const node = this.getClaimById(item.id);
        if (node) {
          node.recall_count = (node.recall_count || 0) + 1;
          node.last_recalled_at = nowIso;
          node.activation = Math.min(1.0, (node.activation || 0.6) + 0.05);
          reinforcedAny = true;
        }
      }
      if (reinforcedAny) {
        this.saveToDisk();
      }
    }

    return result;
  }

  recallSemantic(query: string, limit = 5): SemanticSearchResult[] {
    const activeNodes = this.store.memoryNodes.filter((n) => n.status === "active");

    if (!query.trim()) {
      return activeNodes
        .slice(-limit)
        .reverse()
        .map((node) => ({ node, relevanceScore: 1.0 }));
    }

    const packed = retrieveAndPackMemory({
      query,
      claims: activeNodes,
      folios: [],
      tokenBudget: 1200,
      maxItems: limit,
      threshold: 0.16,
      includeFolios: false,
    });

    return packed.selected
      .map((s) => {
        const node = this.getClaimById(s.id);
        return node ? { node, relevanceScore: s.scores.finalScore } : null;
      })
      .filter((x): x is SemanticSearchResult => Boolean(x));
  }

  toggleClaimPin(id: string): MemoryNode | null {
    const node = this.getClaimById(id);
    if (!node) return null;
    node.pinned = !node.pinned;
    node.at = new Date().toISOString();
    this.saveToDisk();
    this.emit("claim_updated", node);
    return node;
  }

  evaluateHealth(): MemoryHealthReport {
    return evaluateMemoryHealth({
      claims: this.store.memoryNodes,
      folios: Array.from(this.store.folios.values()),
    });
  }

  getClaimByKey(claimKey: string): MemoryNode | undefined {
    return this.store.memoryNodes.find(
      (n) => n.claim_key === claimKey && n.status === "active"
    );
  }

  commitClaim(params: {
    claimKey: string;
    content: string;
    kind?: string;
    sourceRef?: string;
    entryId?: string;
  }): MemoryNode {
    const existing = this.getClaimByKey(params.claimKey);
    if (existing) {
      existing.status = "superseded";
    }

    const newNode: MemoryNode = {
      id: `claim_${Date.now()}_${randomUUID().slice(0, 4)}`,
      entry_id: params.entryId || "active_trace",
      content: params.content.trim(),
      kind: params.kind || "fact",
      claim_key: params.claimKey,
      status: "active",
      activation: 1.0,
      quality_score: 0.95,
      source_ref: params.sourceRef || "operator_adventure",
      at: new Date().toISOString(),
    };

    this.store.memoryNodes.unshift(newNode);
    this.saveToDisk();
    this.emit("claim_committed", newNode);
    return newNode;
  }

  getClaimById(id: string): MemoryNode | undefined {
    return this.store.memoryNodes.find((n) => n.id === id);
  }

  updateClaim(
    id: string,
    updates: {
      claimKey?: string;
      content?: string;
      kind?: string;
      status?: MemoryNode["status"];
    }
  ): MemoryNode | null {
    const node = this.getClaimById(id);
    if (!node) return null;

    if (typeof updates.claimKey === "string" && updates.claimKey.trim()) {
      node.claim_key = updates.claimKey.trim();
    }
    if (typeof updates.content === "string" && updates.content.trim()) {
      node.content = updates.content.trim();
    }
    if (typeof updates.kind === "string" && updates.kind.trim()) {
      node.kind = updates.kind.trim();
    }
    if (updates.status) {
      node.status = updates.status;
    }
    node.at = new Date().toISOString();

    this.saveToDisk();
    this.emit("claim_updated", node);
    return node;
  }

  supersedeClaimById(
    id: string,
    newContent: string,
    options?: { kind?: string; claimKey?: string; sourceRef?: string }
  ): { previous: MemoryNode; replacement: MemoryNode } | null {
    const previous = this.getClaimById(id);
    if (!previous) return null;

    previous.status = "superseded";
    const replacement: MemoryNode = {
      id: `claim_${Date.now()}_${randomUUID().slice(0, 4)}`,
      entry_id: previous.entry_id || "active_trace",
      content: newContent.trim(),
      kind: options?.kind?.trim() || previous.kind || "fact",
      claim_key: options?.claimKey?.trim() || previous.claim_key || "claim",
      status: "active",
      activation: 1.0,
      quality_score: 0.98,
      source_ref: options?.sourceRef?.trim() || previous.id,
      at: new Date().toISOString(),
    };

    this.store.memoryNodes.unshift(replacement);
    this.saveToDisk();
    this.emit("claim_superseded", { previous, replacement });
    return { previous, replacement };
  }

  deleteClaim(id: string): boolean {
    const idx = this.store.memoryNodes.findIndex((n) => n.id === id);
    if (idx < 0) return false;
    const [removed] = this.store.memoryNodes.splice(idx, 1);
    this.saveToDisk();
    this.emit("claim_deleted", removed);
    return true;
  }

  supersedeClaim(claimKey: string, newContent: string, sourceRef?: string): MemoryNode {
    return this.commitClaim({
      claimKey,
      content: newContent,
      kind: "fact",
      sourceRef: sourceRef || "superseded_update",
    });
  }

  listSemanticClaims(status?: MemoryNode["status"], limit = 50): MemoryNode[] {
    return this.store.memoryNodes
      .filter((n) => !status || n.status === status)
      .slice(0, limit);
  }

  // =========================================================================
  // Unified Memory Summary (Snapshot for High-Level UI and Tailscale Clients)
  // =========================================================================
  getSnapshot(): {
    tier1WorkingCount: number;
    activeTrace: WorkingTrace | null;
    tier2FoliosCount: number;
    tier3ClaimsCount: number;
    recentClaims: MemoryNode[];
    recentFolios: Array<{ id: string; title: string; day: string }>;
  } {
    return {
      tier1WorkingCount: this.workingTraces.size,
      activeTrace: this.getActiveTrace(),
      tier2FoliosCount: this.store.folios.size,
      tier3ClaimsCount: this.store.memoryNodes.filter((n) => n.status === "active").length,
      recentClaims: this.listSemanticClaims("active", 10),
      recentFolios: this.listFolios(10).map((f) => ({
        id: f.id,
        title: f.title,
        day: f.day,
      })),
    };
  }

  // =========================================================================
  // Background Idle Memory Consolidation (Tier 2 Folios -> Tier 3 Claims)
  // =========================================================================
  consolidateIdleMemories(options?: { force?: boolean }): {
    consolidatedCount: number;
    newClaims: MemoryNode[];
    scannedFolios: number;
    skippedReason?: string;
  } {
    // Only run if system is idle (no active working trace currently executing)
    if (this.activeTraceId && !options?.force) {
      return {
        consolidatedCount: 0,
        newClaims: [],
        scannedFolios: 0,
        skippedReason: "A working trace is currently in flight.",
      };
    }

    if (options?.force) {
      this.consolidatedFolioIds.clear();
    }

    const folios = this.listFolios(25);
    const newClaims: MemoryNode[] = [];
    let scannedFolios = 0;

    for (const folio of folios) {
      if (this.consolidatedFolioIds.has(folio.id)) continue;
      scannedFolios++;

      const content = folio.content || "";
      const lines = content.split("\n");
      const takeaways: string[] = [];

      let inTakeaways = false;
      for (const line of lines) {
        if (/^## Distilled Key Takeaways/i.test(line)) {
          inTakeaways = true;
          continue;
        }
        if (inTakeaways && /^## /i.test(line)) {
          inTakeaways = false;
        }
        if (inTakeaways && line.trim().startsWith("- ")) {
          const item = line.trim().replace(/^-\s+/, "").trim();
          if (item.length > 10 && item.length < 300) {
            takeaways.push(item);
          }
        }
      }

      // If no explicit takeaways block, look for single-stream findings
      if (!takeaways.length) {
        const stepMatch = content.match(/- \*\*Step \d+ \[[^\]]+\]\*\* `[^`]+`: [^→]+→ (.+)/g);
        if (stepMatch) {
          for (const s of stepMatch.slice(0, 2)) {
            const finding = s.split("→")[1]?.trim();
            if (finding && finding.length > 15 && finding.length < 250 && !finding.includes("No prior memory")) {
              takeaways.push(finding);
            }
          }
        }
      }

      for (const item of takeaways) {
        // Generate a stable normalized claim key from the takeaway
        const topicSlug = item
          .toLowerCase()
          .replace(/\[.*?\]/g, "")
          .replace(/[^a-z0-9]+/g, ".")
          .replace(/^\.|\.$/g, "")
          .split(".")
          .filter((w) => w.length > 3)
          .slice(0, 4)
          .join(".");

        const claimKey = topicSlug ? `consolidated.${topicSlug}` : `consolidated.${folio.id.slice(0, 8)}`;

        // Check if a matching or near-duplicate claim already exists
        const existing = this.recallSemantic(item, 1);
        if (existing.length && existing[0].relevanceScore >= 0.85) {
          continue;
        }

        const claim = this.commitClaim({
          claimKey,
          content: item,
          kind: "consolidated",
          sourceRef: folio.id,
          entryId: folio.id,
        });
        newClaims.push(claim);
      }

      this.consolidatedFolioIds.add(folio.id);
    }

    if (newClaims.length) {
      this.saveToDisk();
      this.emit("idle_consolidation", {
        consolidatedCount: newClaims.length,
        claims: newClaims,
        at: new Date().toISOString(),
      });
    } else if (scannedFolios > 0) {
      this.saveToDisk();
    }

    return { consolidatedCount: newClaims.length, newClaims, scannedFolios };
  }

  startBackgroundConsolidation(intervalMs = 35000): void {
    if (this.consolidationTimer) return;
    this.consolidationTimer = setInterval(() => {
      try {
        this.consolidateIdleMemories();
      } catch {
        // silent recovery
      }
    }, intervalMs);
    if (this.consolidationTimer && typeof this.consolidationTimer.unref === "function") {
      this.consolidationTimer.unref();
    }
  }

  stopBackgroundConsolidation(): void {
    if (this.consolidationTimer) {
      clearInterval(this.consolidationTimer);
      this.consolidationTimer = null;
    }
  }
}

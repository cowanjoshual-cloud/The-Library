import { randomUUID } from "node:crypto";
import type { FolioRecord, LibraryStore, MemoryNode } from "./libraryStore.ts";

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
}

export interface WorkingTrace {
  id: string;
  persona: "jarvis" | "librarian";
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

  constructor(store: LibraryStore) {
    this.store = store;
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
  startTrace(userQuery: string, persona: "jarvis" | "librarian" = "jarvis"): WorkingTrace {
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

    this.emit("trace_step", { traceId, step: fullStep });
    return fullStep;
  }

  setTraceStatus(traceId: string, status: WorkingTrace["status"]): void {
    const trace = this.workingTraces.get(traceId);
    if (trace) {
      trace.status = status;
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
    this.emit("folio_created", record);
    return record;
  }

  recallEpisodic(query: string, limit = 4): EpisodicSearchResult[] {
    const qTokens = query.toLowerCase().split(/\s+/).filter((t) => t.length > 2);
    if (!qTokens.length) {
      return Array.from(this.store.folios.values())
        .slice(-limit)
        .reverse()
        .map((f) => ({
          folio: f,
          relevanceScore: 1.0,
          excerpt: f.content.slice(0, 200),
        }));
    }

    const scored: EpisodicSearchResult[] = [];
    for (const folio of this.store.folios.values()) {
      const text = `${folio.title} ${folio.content}`.toLowerCase();
      let matchCount = 0;
      for (const token of qTokens) {
        if (text.includes(token)) matchCount++;
      }
      if (matchCount > 0) {
        scored.push({
          folio,
          relevanceScore: matchCount / qTokens.length,
          excerpt: folio.content.slice(0, 240),
        });
      }
    }

    return scored
      .sort((a, b) => b.relevanceScore - a.relevanceScore)
      .slice(0, limit);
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
  recallSemantic(query: string, limit = 5): SemanticSearchResult[] {
    const qTokens = query.toLowerCase().split(/\s+/).filter((t) => t.length > 2);
    const activeNodes = this.store.memoryNodes.filter((n) => n.status === "active");

    if (!qTokens.length) {
      return activeNodes
        .slice(-limit)
        .reverse()
        .map((node) => ({ node, relevanceScore: 1.0 }));
    }

    const results: SemanticSearchResult[] = [];
    for (const node of activeNodes) {
      const haystack = `${node.claim_key || ""} ${node.content} ${node.kind}`.toLowerCase();
      let matches = 0;
      for (const token of qTokens) {
        if (haystack.includes(token)) matches++;
      }
      if (matches > 0) {
        results.push({
          node,
          relevanceScore: matches / qTokens.length + (node.activation || 0.5) * 0.2,
        });
      }
    }

    return results
      .sort((a, b) => b.relevanceScore - a.relevanceScore)
      .slice(0, limit);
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
    this.emit("claim_committed", newNode);
    return newNode;
  }

  supersedeClaim(claimKey: string, newContent: string, sourceRef?: string): MemoryNode {
    return this.commitClaim({
      claimKey,
      content: newContent,
      kind: "fact",
      sourceRef: sourceRef || "superseded_update",
    });
  }

  listSemanticClaims(status: MemoryNode["status"] = "active", limit = 50): MemoryNode[] {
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
  consolidateIdleMemories(): { consolidatedCount: number; newClaims: MemoryNode[] } {
    // Only run if system is idle (no active working trace currently executing)
    if (this.activeTraceId) {
      return { consolidatedCount: 0, newClaims: [] };
    }

    const folios = this.listFolios(15);
    const newClaims: MemoryNode[] = [];

    for (const folio of folios) {
      if (this.consolidatedFolioIds.has(folio.id)) continue;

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
      this.emit("idle_consolidation", {
        consolidatedCount: newClaims.length,
        claims: newClaims,
        at: new Date().toISOString(),
      });
    }

    return { consolidatedCount: newClaims.length, newClaims };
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

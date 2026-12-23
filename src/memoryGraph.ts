import type { FolioRecord, LibraryStore, LetterRecord, MemoryNode } from "./libraryStore.ts";
import type { TieredMemorySystem, WorkingTrace } from "./tieredMemory.ts";
import type { MultiStreamSession } from "./multiStreamEngine.ts";

export type MemoryGraphGroup =
  | "anchor"
  | "trace"
  | "folio"
  | "claim"
  | "session"
  | "letter";

export type MemoryGraphRelation =
  | "anchored"
  | "produced_folio"
  | "distilled_from"
  | "sourced_from"
  | "supersedes"
  | "streamed_trace"
  | "refined_claim"
  | "replied_to"
  | "related_topic";

export interface MemoryGraphNode {
  id: string;
  rawId: string;
  group: MemoryGraphGroup;
  label: string;
  tierLabel: string;
  meta: string;
  status: string;
  timestamp: string;
  body: string;
  weight: number;
  pinned?: boolean;
  superseded?: boolean;
  duplicateCount?: number;
  duplicateIds?: string[];
  persona?: string;
  model?: string;
  claimKey?: string;
  kind?: string;
  activation?: number;
  qualityScore?: number;
  recallCount?: number;
  steps?: Array<{
    index: number;
    panel: string;
    action: string;
    snippet: string;
    status: string;
  }>;
  distilledFacts?: string[];
  sourceRef?: string;
  entryId?: string;
  sourceTraceId?: string;
  sourceFolioId?: string;
  producedFolioId?: string;
}

export interface MemoryGraphLink {
  source: string;
  target: string;
  relation: MemoryGraphRelation;
  label: string;
  weight: number;
}

export interface MemoryGraphStats {
  totalNodes: number;
  totalLinks: number;
  anchorCount: number;
  traceCount: number;
  folioCount: number;
  claimCount: number;
  activeClaimCount: number;
  supersededClaimCount: number;
  sessionCount: number;
  letterCount: number;
  totalStoredFolios: number;
  totalStoredClaims: number;
  collapsedSeedFolios: number;
}

export interface MemoryGraphPayload {
  nodes: MemoryGraphNode[];
  links: MemoryGraphLink[];
  stats: MemoryGraphStats;
  generatedAt: string;
}

const STOPWORDS = new Set([
  "the", "and", "for", "with", "that", "this", "from", "into", "about",
  "what", "when", "where", "which", "have", "has", "had", "will", "would",
  "could", "should", "your", "their", "there", "they", "them", "then",
  "than", "been", "being", "were", "also", "only", "more", "some", "such",
  "each", "very", "just", "like", "over", "does", "done", "file", "files",
  "library", "entry", "welcome", "completed", "active", "available", "note",
  "using", "used", "step", "steps", "round", "claim", "claims", "folio",
  "folios", "trace", "session", "memory", "model", "models",
]);

function truncate(text: string, max: number): string {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

function tokenize(text: string): Set<string> {
  const tokens = String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .split(/\s+/)
    .filter((w) => w.length >= 4 && !STOPWORDS.has(w));
  return new Set(tokens);
}

function stripMarkdown(md: string): string {
  return String(md || "")
    .replace(/^#+\s*/gm, "")
    .replace(/\|.*\|/g, "")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function folioTimestamp(f: FolioRecord): string {
  const d = (f.day || "").trim();
  const t = (f.time || "").trim();
  if (d && t) return `${d}T${t}Z`;
  return d || t || "";
}

function isSeedWelcomeFolio(f: FolioRecord): boolean {
  return /^welcome to the library$/i.test((f.title || "").trim());
}

export function buildMemoryGraph(params: {
  store: LibraryStore;
  tieredMemory: TieredMemorySystem;
  sessions: MultiStreamSession[];
  soulState: Record<string, unknown> | null;
  maxFolios?: number;
  maxClaims?: number;
  maxTraces?: number;
  maxLetters?: number;
}): MemoryGraphPayload {
  const {
    store,
    tieredMemory,
    sessions,
    soulState,
    maxFolios = 60,
    maxClaims = 180,
    maxTraces = 80,
    maxLetters = 40,
  } = params;

  const nodes: MemoryGraphNode[] = [];
  const nodeIds = new Set<string>();
  const links: MemoryGraphLink[] = [];
  const linkKeys = new Set<string>();

  const addNode = (node: MemoryGraphNode): boolean => {
    if (nodeIds.has(node.id)) return false;
    nodeIds.add(node.id);
    nodes.push(node);
    return true;
  };

  const addLink = (
    source: string,
    target: string,
    relation: MemoryGraphRelation,
    label: string,
    weight = 1
  ): void => {
    if (!source || !target || source === target) return;
    if (!nodeIds.has(source) || !nodeIds.has(target)) return;
    const key =
      relation === "related_topic"
        ? [source, target].sort().join("<->") + `:${relation}`
        : `${source}->${target}:${relation}`;
    if (linkKeys.has(key)) return;
    linkKeys.add(key);
    links.push({ source, target, relation, label, weight });
  };

  // Load persisted data across all tiers (including superseded claims so lineage stays intact)
  const allClaims: MemoryNode[] = tieredMemory.listSemanticClaims(undefined, maxClaims);
  const allTraces: WorkingTrace[] = tieredMemory.listRecentTraces(maxTraces);
  const allStoredFolios: FolioRecord[] = Array.from(store.folios.values());
  const allLetters: LetterRecord[] = Array.from(store.letters.values())
    .sort((a, b) => (b.created_at || "").localeCompare(a.created_at || ""))
    .slice(0, maxLetters);

  // Track which folio / trace IDs are explicitly referenced by claims or sessions
  const referencedFolioIds = new Set<string>();
  for (const c of allClaims) {
    if (c.entry_id) referencedFolioIds.add(c.entry_id);
    if (c.source_ref) referencedFolioIds.add(c.source_ref);
  }
  const traceIdSet = new Set(allTraces.map((t) => t.id));
  const claimIdMap = new Map(allClaims.map((c) => [c.id, c]));
  const folioMap = new Map(allStoredFolios.map((f) => [f.id, f]));

  // 1. Core Library Anchor
  const soulLines = soulState
    ? [
        `Location: ${String(soulState.location || "desk")}`,
        `Last step: ${String(soulState.lastStep || "ready")}`,
        `Next need: ${String(soulState.nextNeed || "awaiting prompt")}`,
      ].join("\n")
    : "Permanent memory root for The Library. Every working trace, episodic folio, semantic claim, multi-stream session, and archived letter remains anchored here.";

  const totalStoredClaims = store.memoryNodes.length;
  addNode({
    id: "anchor:library",
    rawId: "core_soul",
    group: "anchor",
    label: "The Library",
    tierLabel: "Core Anchor",
    meta: `${allTraces.length} traces · ${allStoredFolios.length} folios · ${totalStoredClaims} claims`,
    status: "active",
    timestamp: new Date().toISOString(),
    body: soulLines,
    weight: 4,
  });

  // 2. Working Traces (Tier 1)
  for (const t of allTraces) {
    const steps = Array.isArray(t.steps)
      ? t.steps.map((s) => ({
          index: s.stepIndex,
          panel: s.panel,
          action: s.action,
          snippet: truncate(s.outputSnippet || s.inputSnippet || "", 180),
          status: s.status,
        }))
      : [];
    const personaLabel = t.persona === "council" ? "Council" : t.persona === "librarian" ? "The Librarian" : "Concierge";
    addNode({
      id: `trace:${t.id}`,
      rawId: t.id,
      group: "trace",
      label: truncate(t.userQuery || `${personaLabel} trace`, 26),
      tierLabel: "Working Trace",
      meta: `${personaLabel} · ${steps.length} step${steps.length === 1 ? "" : "s"} · ${t.status}`,
      status: t.status,
      timestamp: t.startedAt || "",
      body: [
        `Query: ${t.userQuery || "(empty)"}`,
        t.modelUsed ? `Model: ${t.modelUsed}` : "",
        t.finalAnswer ? `\nOutcome:\n${t.finalAnswer}` : "",
      ]
        .filter(Boolean)
        .join("\n"),
      weight: Math.min(3, 1.2 + steps.length * 0.2),
      persona: t.persona,
      model: t.modelUsed,
      steps,
      distilledFacts: Array.isArray(t.distilledFacts) ? t.distilledFacts.slice(0, 12) : [],
    });
  }

  // 3. Episodic Folios (Tier 2)
  // Always prioritize referenced folios and non-seed folios; collapse repeated unreferenced
  // startup "Welcome to The Library" folios into one honest grouped node with every ID preserved.
  const referencedFolios: FolioRecord[] = [];
  const uniqueFolios: FolioRecord[] = [];
  const welcomeSeeds: FolioRecord[] = [];

  for (const f of allStoredFolios) {
    if (referencedFolioIds.has(f.id)) {
      referencedFolios.push(f);
    } else if (isSeedWelcomeFolio(f)) {
      welcomeSeeds.push(f);
    } else {
      uniqueFolios.push(f);
    }
  }

  const byNewest = (a: FolioRecord, b: FolioRecord) =>
    folioTimestamp(b).localeCompare(folioTimestamp(a));
  referencedFolios.sort(byNewest);
  uniqueFolios.sort(byNewest);
  welcomeSeeds.sort(byNewest);

  const selectedFolios: FolioRecord[] = [
    ...referencedFolios,
    ...uniqueFolios,
  ].slice(0, maxFolios);

  let collapsedSeedFolios = 0;
  for (const f of selectedFolios) {
    const steps = Array.isArray(f.steps)
      ? f.steps.map((s) => ({
          index: s.index,
          panel: s.panel,
          action: s.action,
          snippet: truncate(s.output || s.functioning || s.input || "", 180),
          status: "success",
        }))
      : [];
    addNode({
      id: `folio:${f.id}`,
      rawId: f.id,
      group: "folio",
      label: truncate(f.title || f.id, 26),
      tierLabel: "Episodic Folio",
      meta: `${f.day || ""} ${f.time || ""} · ${steps.length} step${steps.length === 1 ? "" : "s"}`.trim(),
      status: f.status || "closed",
      timestamp: folioTimestamp(f),
      body: truncate(stripMarkdown(f.content || ""), 1600) || `Recorded folio (${f.id}).`,
      weight: Math.min(3.2, 1.3 + (referencedFolioIds.has(f.id) ? 0.6 : 0) + steps.length * 0.12),
      steps,
    });
  }

  if (welcomeSeeds.length > 0) {
    const latest = welcomeSeeds[0];
    collapsedSeedFolios = Math.max(0, welcomeSeeds.length - 1);
    const seedIds = welcomeSeeds.map((w) => w.id);
    addNode({
      id: `folio:${latest.id}`,
      rawId: latest.id,
      group: "folio",
      label: welcomeSeeds.length > 1 ? `Welcome Seed (×${welcomeSeeds.length})` : truncate(latest.title || latest.id, 26),
      tierLabel: "Episodic Folio",
      meta:
        welcomeSeeds.length > 1
          ? `${welcomeSeeds.length} bootstrap entries preserved · latest ${latest.day || ""}`
          : `${latest.day || ""} ${latest.time || ""}`.trim(),
      status: latest.status || "completed",
      timestamp: folioTimestamp(latest),
      body:
        (truncate(stripMarkdown(latest.content || ""), 900) || "Welcome to The Library.") +
        (welcomeSeeds.length > 1
          ? `\n\nGrouped ${welcomeSeeds.length} identical startup folios to keep the graph readable; all IDs remain stored on disk.`
          : ""),
      weight: 1.25,
      duplicateCount: welcomeSeeds.length,
      duplicateIds: seedIds,
    });
  }

  // 4. Semantic Claims (Tier 3) — active AND superseded/historical lineage
  for (const c of allClaims) {
    const isSuperseded = c.status === "superseded" || c.status === "retracted";
    const labelBase = c.claim_key
      ? c.claim_key.replace(/^(consolidated|council|synced)\./i, "").replace(/[._]+/g, " ")
      : c.content;
    addNode({
      id: `claim:${c.id}`,
      rawId: c.id,
      group: "claim",
      label: truncate(labelBase || c.content, 24),
      tierLabel: isSuperseded ? "Superseded Claim" : "Semantic Claim",
      meta: `${c.kind || "fact"} · ${c.status}${c.recall_count ? ` · ${c.recall_count} recalls` : ""}`,
      status: c.status,
      timestamp: c.at || "",
      body: c.content,
      weight: isSuperseded ? 0.9 : 1.0 + (c.pinned ? 0.6 : 0) + Math.min(0.6, (c.recall_count || 0) * 0.1),
      pinned: Boolean(c.pinned),
      superseded: isSuperseded,
      claimKey: c.claim_key,
      kind: c.kind,
      activation: c.activation,
      qualityScore: c.quality_score,
      recallCount: c.recall_count || 0,
      sourceRef: c.source_ref,
      entryId: c.entry_id,
    });
  }

  // 5. Multi-Stream Sessions
  for (const s of sessions) {
    addNode({
      id: `session:${s.id}`,
      rawId: s.id,
      group: "session",
      label: truncate(s.userQuery || "Multi-stream session", 26),
      tierLabel: "Multi-Stream Run",
      meta: `${s.persona} · ${s.wavesRun || 0}w · ${s.totalHops || 0}h · ${s.totalRefinedClaims || 0} claims`,
      status: s.status,
      timestamp: s.startedAt || "",
      body: [
        `Query: ${s.userQuery}`,
        s.modelUsed ? `Model: ${s.modelUsed}` : "",
        s.finalAnswer ? `\nSynthesis:\n${s.finalAnswer}` : "",
      ]
        .filter(Boolean)
        .join("\n"),
      weight: Math.min(3, 1.3 + (s.wavesRun || 0) * 0.25),
      persona: s.persona,
      model: s.modelUsed,
    });
  }

  // 6. Letters (Inbox + Permanently Archived)
  for (const l of allLetters) {
    addNode({
      id: `letter:${l.id}`,
      rawId: l.id,
      group: "letter",
      label: truncate(l.subject || l.id, 24),
      tierLabel: l.status === "archived" ? "Archived Letter" : "Letter",
      meta: `${l.from} → ${l.to} · ${l.status}`,
      status: l.status,
      timestamp: l.created_at || "",
      body: truncate(l.body || "", 1400),
      weight: 1.15,
    });
  }

  // ------------------------------------------------------------------
  // Build True Relationship Links
  // ------------------------------------------------------------------
  const connected = new Set<string>(["anchor:library"]);

  const nodeById = new Map(nodes.map((n) => [n.id, n]));

  // A. Claim -> Folio / Trace / Superseded Claim lineage
  const claimsByKey = new Map<string, MemoryNode[]>();
  for (const c of allClaims) {
    const cid = `claim:${c.id}`;
    const cNode = nodeById.get(cid);
    if (c.claim_key) {
      const bucket = claimsByKey.get(c.claim_key) || [];
      bucket.push(c);
      claimsByKey.set(c.claim_key, bucket);
    }
    if (c.source_ref && claimIdMap.has(c.source_ref) && c.source_ref !== c.id) {
      addLink(cid, `claim:${c.source_ref}`, "supersedes", "supersedes", 1.8);
      connected.add(cid);
    }
    if (c.entry_id && folioMap.has(c.entry_id) && nodeIds.has(`folio:${c.entry_id}`)) {
      addLink(cid, `folio:${c.entry_id}`, "distilled_from", "distilled from", 1.6);
      if (cNode) cNode.sourceFolioId = `folio:${c.entry_id}`;
      connected.add(cid);
    } else if (c.source_ref && folioMap.has(c.source_ref) && nodeIds.has(`folio:${c.source_ref}`)) {
      addLink(cid, `folio:${c.source_ref}`, "distilled_from", "distilled from", 1.6);
      if (cNode) cNode.sourceFolioId = `folio:${c.source_ref}`;
      connected.add(cid);
    }
    if (c.entry_id && traceIdSet.has(c.entry_id)) {
      addLink(cid, `trace:${c.entry_id}`, "sourced_from", "sourced from", 1.6);
      if (cNode) cNode.sourceTraceId = `trace:${c.entry_id}`;
      connected.add(cid);
    } else if (c.source_ref && traceIdSet.has(c.source_ref)) {
      addLink(cid, `trace:${c.source_ref}`, "sourced_from", "sourced from", 1.6);
      if (cNode) cNode.sourceTraceId = `trace:${c.source_ref}`;
      connected.add(cid);
    }
  }

  // Claim key version chains (active -> superseded)
  for (const bucket of claimsByKey.values()) {
    if (bucket.length < 2) continue;
    const sorted = [...bucket].sort((a, b) => (b.at || "").localeCompare(a.at || ""));
    for (let i = 0; i < sorted.length - 1; i++) {
      addLink(`claim:${sorted[i].id}`, `claim:${sorted[i + 1].id}`, "supersedes", "supersedes", 1.7);
      connected.add(`claim:${sorted[i].id}`);
      connected.add(`claim:${sorted[i + 1].id}`);
    }
  }

  // B. Trace -> Folio matching (same query title prefix or close timestamp within 5 minutes)
  for (const t of allTraces) {
    const tid = `trace:${t.id}`;
    const tNode = nodeById.get(tid);
    const tQueryNorm = (t.userQuery || "").toLowerCase().trim();
    const tMs = Date.parse(t.startedAt || "");
    for (const f of selectedFolios) {
      const fid = `folio:${f.id}`;
      const fNode = nodeById.get(fid);
      const fTitleNorm = (f.title || "").toLowerCase().replace(/…$/, "").trim();
      const fMs = Date.parse(folioTimestamp(f));
      const sameTitle =
        tQueryNorm.length >= 8 &&
        fTitleNorm.length >= 8 &&
        (tQueryNorm.startsWith(fTitleNorm) || fTitleNorm.startsWith(tQueryNorm.slice(0, 24)));
      const closeTime = Number.isFinite(tMs) && Number.isFinite(fMs) && Math.abs(tMs - fMs) <= 5 * 60 * 1000;
      if (sameTitle && closeTime) {
        addLink(tid, fid, "produced_folio", "recorded folio", 1.8);
        if (tNode && !tNode.producedFolioId) tNode.producedFolioId = fid;
        if (fNode && !fNode.sourceTraceId) fNode.sourceTraceId = tid;
        connected.add(fid);
      }
    }
  }

  // Propagate transitive sourceTraceId from linked folio -> claim when claim came from a folio
  for (const n of nodes) {
    if (n.group === "claim" && !n.sourceTraceId && n.sourceFolioId) {
      const fNode = nodeById.get(n.sourceFolioId);
      if (fNode?.sourceTraceId) n.sourceTraceId = fNode.sourceTraceId;
    }
  }

  // C. Multi-Stream Session -> Traces & Refined Claims
  for (const s of sessions) {
    const sid = `session:${s.id}`;
    const sNode = nodeById.get(sid);
    addLink("anchor:library", sid, "anchored", "anchored", 1.2);
    connected.add(sid);
    for (const st of s.streams || []) {
      if (st.traceId && nodeIds.has(`trace:${st.traceId}`)) {
        addLink(sid, `trace:${st.traceId}`, "streamed_trace", "ran stream", 1.7);
        if (sNode && !sNode.sourceTraceId) sNode.sourceTraceId = `trace:${st.traceId}`;
        connected.add(`trace:${st.traceId}`);
      }
    }
    for (const ref of s.refinements || []) {
      for (const cc of ref.committedClaims || []) {
        if (cc.id && nodeIds.has(`claim:${cc.id}`)) {
          addLink(sid, `claim:${cc.id}`, "refined_claim", "refined claim", 1.6);
          const cNode = nodeById.get(`claim:${cc.id}`);
          if (cNode && !cNode.sourceTraceId && sNode?.sourceTraceId) {
            cNode.sourceTraceId = sNode.sourceTraceId;
          }
          connected.add(`claim:${cc.id}`);
        }
      }
    }
  }

  // D. Letter reply chains
  const letterIdSet = new Set(allLetters.map((l) => l.id));
  for (const l of allLetters) {
    const lid = `letter:${l.id}`;
    let linkedParent = false;
    if (Array.isArray(l.reply_to)) {
      for (const parentId of l.reply_to) {
        if (letterIdSet.has(parentId)) {
          addLink(lid, `letter:${parentId}`, "replied_to", "replied to", 1.5);
          connected.add(lid);
          linkedParent = true;
        }
      }
    }
    if (!linkedParent) {
      addLink("anchor:library", lid, "anchored", "correspondence", 0.9);
      connected.add(lid);
    }
  }

  // E. Anchor unlinked traces, folios, and claims so nothing floats orphaned
  for (const n of nodes) {
    if (n.id === "anchor:library") continue;
    if (n.group === "trace" || (!connected.has(n.id) && (n.group === "folio" || n.group === "claim"))) {
      addLink("anchor:library", n.id, "anchored", n.group === "trace" ? "trace" : "memory", 1.0);
      connected.add(n.id);
    }
  }

  // F. Subtle semantic topic affinity links (shared meaningful tokens across non-anchor nodes)
  const tokenTargets = nodes.filter((n) => n.group === "claim" || n.group === "trace" || n.group === "folio");
  const tokenCache = new Map<string, Set<string>>();
  for (const n of tokenTargets) {
    tokenCache.set(n.id, tokenize(`${n.label} ${n.body.slice(0, 260)}`));
  }

  let topicEdgeCount = 0;
  const maxTopicEdges = 36;
  for (let i = 0; i < tokenTargets.length && topicEdgeCount < maxTopicEdges; i++) {
    const a = tokenTargets[i];
    const ta = tokenCache.get(a.id);
    if (!ta || ta.size < 2) continue;
    for (let j = i + 1; j < tokenTargets.length && topicEdgeCount < maxTopicEdges; j++) {
      const b = tokenTargets[j];
      if (a.group === "folio" && b.group === "folio" && (a.duplicateCount || b.duplicateCount)) continue;
      const tb = tokenCache.get(b.id);
      if (!tb || tb.size < 2) continue;
      let shared = 0;
      const hits: string[] = [];
      for (const tok of ta) {
        if (tb.has(tok)) {
          shared++;
          if (hits.length < 2) hits.push(tok);
        }
      }
      if (shared >= 2) {
        const before = links.length;
        addLink(a.id, b.id, "related_topic", hits.join(", "), Math.min(2, 0.6 + shared * 0.25));
        if (links.length > before) topicEdgeCount++;
      }
    }
  }

  const countBy = (g: MemoryGraphGroup) => nodes.filter((n) => n.group === g).length;
  const claimNodes = nodes.filter((n) => n.group === "claim");

  return {
    nodes,
    links,
    stats: {
      totalNodes: nodes.length,
      totalLinks: links.length,
      anchorCount: countBy("anchor"),
      traceCount: countBy("trace"),
      folioCount: countBy("folio"),
      claimCount: claimNodes.length,
      activeClaimCount: claimNodes.filter((n) => !n.superseded).length,
      supersededClaimCount: claimNodes.filter((n) => Boolean(n.superseded)).length,
      sessionCount: countBy("session"),
      letterCount: countBy("letter"),
      totalStoredFolios: allStoredFolios.length,
      totalStoredClaims,
      collapsedSeedFolios,
    },
    generatedAt: new Date().toISOString(),
  };
}

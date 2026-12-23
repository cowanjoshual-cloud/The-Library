import type { FolioRecord, MemoryNode } from "./libraryStore.ts";

export type QueryIntent =
  | "factual_lookup"
  | "procedural_howto"
  | "historical_episodic"
  | "system_state"
  | "comparison_conflict"
  | "open_exploration";

export interface AnalyzedQuery {
  raw: string;
  intent: QueryIntent;
  tokens: string[];
  stems: string[];
  bigrams: string[];
  identifiers: string[];
  expandedTerms: string[];
  phrases: string[];
}

export interface ScoreBreakdown {
  bm25: number;
  phrase: number;
  subwordVec: number;
  keyBoost: number;
  graphActivation: number;
  recency: number;
  quality: number;
  reinforcement: number;
  pinnedBoost: number;
  finalScore: number;
}

export interface MemoryCandidate {
  id: string;
  tier: "claim" | "folio";
  key: string;
  kind: string;
  text: string;
  compressed: string;
  tokens: number;
  timestamp?: string;
  sourceRef?: string;
  entryId?: string;
  pinned?: boolean;
  status?: string;
  scores: ScoreBreakdown;
  matchedTerms: string[];
  graphSeedId?: string;
}

export interface ConflictNotice {
  keyPrefix: string;
  claimAId: string;
  claimAKey: string;
  claimBId: string;
  claimBKey: string;
  reason: string;
}

export interface DroppedCandidate {
  id: string;
  tier: "claim" | "folio";
  key: string;
  score: number;
  tokens: number;
  reason: "below_threshold" | "redundant_mmr" | "over_budget" | "superseded";
  detail: string;
}

export interface PackedMemoryResult {
  query: AnalyzedQuery;
  tokenBudget: number;
  tokensUsed: number;
  threshold: number;
  abstained: boolean;
  packedText: string;
  selected: MemoryCandidate[];
  dropped: DroppedCandidate[];
  conflicts: ConflictNotice[];
  stats: {
    claimsScanned: number;
    foliosScanned: number;
    candidatesAboveThreshold: number;
    redundantPruned: number;
    budgetPruned: number;
    durationMs: number;
  };
}

export interface MemoryHealthReport {
  checkedAt: string;
  activeClaims: number;
  supersededClaims: number;
  folios: number;
  precisionAt1: number;
  mrr: number;
  avgInjectedTokens: number;
  duplicateClusters: Array<{ similarity: number; claimA: string; claimB: string; keyA: string; keyB: string }>;
  conflicts: ConflictNotice[];
  staleClaims: Array<{ id: string; key: string; ageDays: number }>;
  probesRun: number;
}

const STOPWORDS = new Set([
  "a", "an", "and", "are", "as", "at", "be", "been", "being", "but", "by",
  "can", "could", "did", "do", "does", "for", "from", "had", "has", "have",
  "how", "i", "if", "in", "into", "is", "it", "its", "just", "me", "more",
  "my", "no", "not", "of", "on", "or", "our", "out", "over", "please",
  "should", "so", "some", "such", "tell", "than", "that", "the", "their",
  "them", "then", "there", "these", "they", "this", "those", "to", "too",
  "up", "us", "very", "was", "we", "were", "what", "when", "where", "which",
  "who", "why", "will", "with", "would", "you", "your", "about", "check",
  "show", "give", "find", "list", "get", "make", "need", "want", "know",
]);

// Compact domain-neutral technical synonym clusters for zero-network concept recall
const CONCEPT_GROUPS: string[][] = [
  ["network", "mesh", "tailnet", "tailscale", "vpn", "peer", "wireguard", "magicdns"],
  ["memory", "recall", "remember", "ledger", "claim", "folio", "archive", "history", "fact"],
  ["context", "token", "budget", "prompt", "window", "inject", "compact", "concise", "minimal"],
  ["latency", "ping", "speed", "health", "online", "offline", "status", "vitals", "uptime"],
  ["sync", "push", "pull", "mirror", "replicate", "share", "backup", "persist", "disk", "save"],
  ["consolidate", "distill", "summarize", "compress", "extract", "promote", "tier"],
  ["model", "llm", "inference", "router", "endpoint", "weights", "quantized"],
  ["error", "bug", "fail", "crash", "fix", "debug", "broken", "issue", "exception"],
  ["config", "setting", "rule", "policy", "protocol", "standard", "architecture"],
  ["search", "lookup", "browse", "fetch", "url", "web", "query"],
  ["code", "script", "sandbox", "eval", "snippet", "run", "execute", "test"],
  ["graph", "topology", "node", "edge", "link", "map", "route", "chain"],
];

const CONCEPT_MAP = new Map<string, string[]>();
for (const group of CONCEPT_GROUPS) {
  for (const term of group) {
    const others = group.filter((t) => t !== term);
    CONCEPT_MAP.set(term, others);
  }
}

const NEGATION_WORDS = new Set([
  "not", "never", "no", "none", "disabled", "disable", "off", "false", "avoid", "forbidden", "without", "block", "blocked",
]);

export function estimateTokens(text: string): number {
  if (!text) return 0;
  return Math.max(1, Math.ceil(text.length / 4));
}

function stemWord(word: string): string {
  let w = word.toLowerCase();
  if (w.length <= 3) return w;
  if (w.endsWith("ies") && w.length > 4) return w.slice(0, -3) + "y";
  if (w.endsWith("ing") && w.length > 5) return w.slice(0, -3);
  if (w.endsWith("tion") && w.length > 6) return w.slice(0, -4) + "t";
  if (w.endsWith("ment") && w.length > 6) return w.slice(0, -4);
  if (w.endsWith("ness") && w.length > 6) return w.slice(0, -4);
  if (w.endsWith("ed") && w.length > 4) return w.slice(0, -2);
  if (w.endsWith("er") && w.length > 4) return w.slice(0, -2);
  if (w.endsWith("es") && w.length > 4) return w.slice(0, -2);
  if (w.endsWith("s") && !w.endsWith("ss") && w.length > 3) return w.slice(0, -1);
  return w;
}

function tokenize(text: string): string[] {
  return (text || "")
    .toLowerCase()
    .replace(/[^a-z0-9._\-:/]+/g, " ")
    .split(/\s+/)
    .flatMap((part) => part.split(/[._\-/]+/))
    .map((t) => t.replace(/[^a-z0-9]/g, ""))
    .filter((t) => t.length >= 2 && !STOPWORDS.has(t));
}

function buildTrigramVector(text: string): Map<string, number> {
  const clean = ` ${(text || "").toLowerCase().replace(/[^a-z0-9 ]+/g, " ").replace(/\s+/g, " ").trim()} `;
  const vec = new Map<string, number>();
  if (clean.length < 3) return vec;
  for (let i = 0; i <= clean.length - 3; i++) {
    const tri = clean.slice(i, i + 3);
    if (tri.trim().length < 2) continue;
    vec.set(tri, (vec.get(tri) || 0) + 1);
  }
  let norm = 0;
  for (const v of vec.values()) norm += v * v;
  norm = Math.sqrt(norm) || 1;
  for (const [k, v] of vec.entries()) vec.set(k, v / norm);
  return vec;
}

function cosineSim(a: Map<string, number>, b: Map<string, number>): number {
  if (!a.size || !b.size) return 0;
  const [small, large] = a.size <= b.size ? [a, b] : [b, a];
  let dot = 0;
  for (const [k, v] of small.entries()) {
    const lv = large.get(k);
    if (lv !== undefined) dot += v * lv;
  }
  return dot;
}

function jaccardSet(a: Set<string>, b: Set<string>): number {
  if (!a.size || !b.size) return 0;
  let inter = 0;
  for (const v of a) {
    if (b.has(v)) inter++;
  }
  return inter / (a.size + b.size - inter);
}

function detectIntent(raw: string): QueryIntent {
  const q = raw.toLowerCase();
  if (/(compare|difference|conflict|contradict|versus|\bvs\b|changed|update|supersede|outdated)/.test(q)) {
    return "comparison_conflict";
  }
  if (/(how to|how do|steps|workflow|procedure|setup|configure|install|run )/.test(q)) {
    return "procedural_howto";
  }
  if (/(earlier|yesterday|last time|previously|history|past|folio|session|discussed|asked|recall)/.test(q)) {
    return "historical_episodic";
  }
  if (/(status|health|vitals|online|offline|latency|ping|port|model|heartbeat|node)/.test(q)) {
    return "system_state";
  }
  if (/(what is|who is|where is|which |define|exact|value of|key )/.test(q)) {
    return "factual_lookup";
  }
  return "open_exploration";
}

export function analyzeQuery(raw: string): AnalyzedQuery {
  const clean = (raw || "").trim();
  const intent = detectIntent(clean);

  // Extract quoted phrases
  const phrases: string[] = [];
  const quoteRegex = /"([^"]{3,60})"/g;
  let m: RegExpExecArray | null;
  while ((m = quoteRegex.exec(clean)) !== null) {
    phrases.push(m[1].toLowerCase().trim());
  }

  // Extract technical identifiers (dotted keys, file paths, versions, numbers)
  const identifiers = Array.from(
    new Set(
      (clean.match(/\b[a-z][a-z0-9_]*\.[a-z0-9_.-]+\b|\b\d{2,5}\b|\b100\.\d+\.\d+\.\d+\b/gi) || [])
        .map((s) => s.toLowerCase())
    )
  ).slice(0, 8);

  const tokens = Array.from(new Set(tokenize(clean)));
  const stems = Array.from(new Set(tokens.map(stemWord)));

  const bigrams: string[] = [];
  for (let i = 0; i < tokens.length - 1; i++) {
    bigrams.push(`${tokens[i]} ${tokens[i + 1]}`);
  }

  const expanded = new Set<string>();
  for (const t of tokens) {
    const related = CONCEPT_MAP.get(t);
    if (related) {
      for (const r of related.slice(0, 4)) {
        if (!tokens.includes(r)) expanded.add(r);
      }
    }
  }

  return {
    raw: clean,
    intent,
    tokens,
    stems,
    bigrams,
    identifiers,
    expandedTerms: Array.from(expanded).slice(0, 10),
    phrases,
  };
}

// =========================================================================
// Structured Folio Passage Extractor (Skips Markdown Headers & Tables!)
// =========================================================================
function extractBestFolioPassage(folio: FolioRecord, query: AnalyzedQuery): { text: string; keyTerms: string[] } {
  const raw = folio.content || "";
  const lines = raw.split(/\r?\n/);

  const candidateChunks: Array<{ section: string; text: string; weight: number }> = [];
  let section = "body";

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (/^## Distilled Key Takeaways/i.test(trimmed)) { section = "takeaways"; continue; }
    if (/^## Synthesized Answer/i.test(trimmed)) { section = "answer"; continue; }
    if (/^## Single Stream of Thought/i.test(trimmed)) { section = "steps"; continue; }
    if (/^## User Query/i.test(trimmed)) { section = "query"; continue; }
    if (/^#/.test(trimmed) || /^\|/.test(trimmed) || /^-{3,}$/.test(trimmed)) continue;

    const cleaned = trimmed
      .replace(/^[-*]\s+/, "")
      .replace(/\*\*/g, "")
      .replace(/`/g, "")
      .replace(/\s+/g, " ")
      .trim();

    if (cleaned.length < 16) continue;
    const sectionWeight =
      section === "takeaways" ? 1.35 :
      section === "answer" ? 1.25 :
      section === "query" ? 0.95 :
      section === "steps" ? 0.85 : 0.9;

    candidateChunks.push({ section, text: cleaned, weight: sectionWeight });
  }

  if (!candidateChunks.length) {
    const fallback = (folio.title || folio.id).slice(0, 140);
    return { text: fallback, keyTerms: [] };
  }

  const qStemSet = new Set(query.stems);
  const expSet = new Set(query.expandedTerms.map(stemWord));

  let bestChunk = candidateChunks[0];
  let bestScore = -1;
  let bestMatched: string[] = [];

  for (const chunk of candidateChunks) {
    const cStems = tokenize(chunk.text).map(stemWord);
    let score = 0;
    const matched: string[] = [];
    for (const s of cStems) {
      if (qStemSet.has(s)) { score += 1.0; if (!matched.includes(s)) matched.push(s); }
      else if (expSet.has(s)) { score += 0.35; }
    }
    const normScore = (score / Math.sqrt(Math.max(4, cStems.length))) * chunk.weight;
    if (normScore > bestScore) {
      bestScore = normScore;
      bestChunk = chunk;
      bestMatched = matched;
    }
  }

  // Keep concise single-fact window (<190 chars)
  const clipped = bestChunk.text.length > 185 ? `${bestChunk.text.slice(0, 182).trim()}…` : bestChunk.text;
  return { text: clipped, keyTerms: bestMatched };
}

function formatAgeBadge(iso?: string): string {
  if (!iso) return "";
  const ms = Date.now() - Date.parse(iso);
  if (Number.isNaN(ms) || ms < 0) return "";
  const hours = ms / 3600000;
  if (hours < 1) return "now";
  if (hours < 24) return `${Math.round(hours)}h`;
  const days = Math.round(hours / 24);
  if (days < 60) return `${days}d`;
  return `${Math.round(days / 30)}mo`;
}

function recencyScore(iso?: string, pinned?: boolean): number {
  if (pinned) return 1.0;
  if (!iso) return 0.65;
  const ageDays = Math.max(0, (Date.now() - Date.parse(iso)) / 86400000);
  if (Number.isNaN(ageDays)) return 0.65;
  // Smooth Ebbinghaus-inspired half-life of ~45 days
  return Math.max(0.22, Math.exp(-ageDays / 65));
}

function extractNumbersAndFlags(text: string): { nums: Set<string>; negated: boolean } {
  const nums = new Set(text.match(/\b\d+(?:\.\d+)?\b/g) || []);
  const words = (text || "").toLowerCase().split(/[^a-z]+/).filter(Boolean);
  const negated = words.some((w) => NEGATION_WORDS.has(w));
  return { nums, negated };
}

function detectConflicts(selected: MemoryCandidate[]): ConflictNotice[] {
  const claims = selected.filter((c) => c.tier === "claim");
  const notices: ConflictNotice[] = [];

  for (let i = 0; i < claims.length; i++) {
    for (let j = i + 1; j < claims.length; j++) {
      const a = claims[i];
      const b = claims[j];
      const aParts = (a.key || "").split(".");
      const bParts = (b.key || "").split(".");
      const sameKey = a.key && a.key === b.key;
      const sharedPrefix =
        aParts.length >= 2 && bParts.length >= 2 && aParts[0] === bParts[0] && aParts[1] === bParts[1];

      const aStems = new Set(tokenize(a.text).map(stemWord));
      const bStems = new Set(tokenize(b.text).map(stemWord));
      const overlap = jaccardSet(aStems, bStems);

      if (!sameKey && !sharedPrefix && overlap < 0.42) continue;

      const af = extractNumbersAndFlags(a.text);
      const bf = extractNumbersAndFlags(b.text);

      let reason = "";
      if (sameKey && a.text.toLowerCase().trim() !== b.text.toLowerCase().trim()) {
        reason = "Two active claims share the exact same key with different statements.";
      } else if (af.negated !== bf.negated && overlap >= 0.3) {
        reason = "Possible polarity conflict (one statement contains negation/disable wording).";
      } else if (af.nums.size && bf.nums.size && overlap >= 0.32) {
        const diff = [...af.nums].some((n) => !bf.nums.has(n));
        if (diff) {
          reason = `Numeric mismatch (${[...af.nums].slice(0, 2).join(",")} vs ${[...bf.nums].slice(0, 2).join(",")}).`;
        }
      }

      if (reason) {
        notices.push({
          keyPrefix: sameKey ? a.key : aParts.slice(0, 2).join(".") || "topic",
          claimAId: a.id,
          claimAKey: a.key,
          claimBId: b.id,
          claimBKey: b.key,
          reason,
        });
      }
    }
  }
  return notices;
}

// =========================================================================
// Main Cognitive Retrieval, Graph Activation, Contradiction & MMR Packer
// =========================================================================
export function retrieveAndPackMemory(params: {
  query: string;
  claims: MemoryNode[];
  folios: FolioRecord[];
  tokenBudget?: number;
  maxItems?: number;
  threshold?: number;
  includeFolios?: boolean;
}): PackedMemoryResult {
  const started = Date.now();
  const analyzed = analyzeQuery(params.query);
  const tokenBudget = Math.max(40, params.tokenBudget ?? 140);
  const maxItems = Math.max(1, params.maxItems ?? 6);
  const threshold = params.threshold ?? 0.22;
  const includeFolios = params.includeFolios ?? true;

  const activeClaims = params.claims.filter((c) => c.status === "active");
  const folios = includeFolios ? params.folios : [];

  // Build document corpus for IDF / BM25
  interface DocItem {
    id: string;
    tier: "claim" | "folio";
    key: string;
    kind: string;
    text: string;
    fullText: string;
    stems: string[];
    stemSet: Set<string>;
    tf: Map<string, number>;
    vec: Map<string, number>;
    timestamp?: string;
    sourceRef?: string;
    entryId?: string;
    quality: number;
    activation: number;
    recallCount: number;
    pinned: boolean;
    status?: string;
    matchedHint?: string[];
  }

  const docs: DocItem[] = [];

  for (const c of activeClaims) {
    const key = c.claim_key || c.id;
    const fullText = `${key.replace(/[._-]/g, " ")} ${c.kind} ${c.content}`;
    const stems = tokenize(fullText).map(stemWord);
    const tf = new Map<string, number>();
    for (const s of stems) tf.set(s, (tf.get(s) || 0) + 1);
    docs.push({
      id: c.id,
      tier: "claim",
      key,
      kind: c.kind || "fact",
      text: c.content.trim(),
      fullText,
      stems,
      stemSet: new Set(stems),
      tf,
      vec: buildTrigramVector(fullText),
      timestamp: c.at,
      sourceRef: c.source_ref,
      entryId: c.entry_id,
      quality: typeof c.quality_score === "number" ? c.quality_score : 0.9,
      activation: typeof c.activation === "number" ? c.activation : 0.6,
      recallCount: typeof c.recall_count === "number" ? c.recall_count : 0,
      pinned: Boolean(c.pinned),
      status: c.status,
    });
  }

  for (const f of folios) {
    const best = extractBestFolioPassage(f, analyzed);
    const fullText = `${f.title || ""} ${best.text}`;
    const stems = tokenize(fullText).map(stemWord);
    const tf = new Map<string, number>();
    for (const s of stems) tf.set(s, (tf.get(s) || 0) + 1);
    docs.push({
      id: f.id,
      tier: "folio",
      key: f.title || f.id,
      kind: "folio",
      text: best.text,
      fullText,
      stems,
      stemSet: new Set(stems),
      tf,
      vec: buildTrigramVector(fullText),
      timestamp: f.day ? `${f.day}T${f.time || "12:00:00"}Z` : undefined,
      quality: 0.78,
      activation: 0.55,
      recallCount: 0,
      pinned: false,
      status: f.status,
      matchedHint: best.keyTerms,
    });
  }

  const N = Math.max(1, docs.length);
  const avgDl = docs.reduce((acc, d) => acc + Math.max(1, d.stems.length), 0) / N;

  // Compute document frequency
  const df = new Map<string, number>();
  for (const d of docs) {
    for (const s of d.stemSet) {
      df.set(s, (df.get(s) || 0) + 1);
    }
  }

  const queryVec = buildTrigramVector(
    `${analyzed.raw} ${analyzed.expandedTerms.slice(0, 5).join(" ")}`
  );
  const expandedStems = new Set(analyzed.expandedTerms.map(stemWord));

  // First pass: direct hybrid scoring
  const scoredMap = new Map<string, MemoryCandidate>();
  let maxBm25 = 0.0001;
  const rawBm25ByDoc = new Map<string, { score: number; matched: string[] }>();

  for (const d of docs) {
    let bm25 = 0;
    const matched: string[] = [];
    const k1 = 1.4;
    const b = 0.72;
    const dl = Math.max(1, d.stems.length);

    for (const qs of analyzed.stems) {
      const f = d.tf.get(qs) || 0;
      if (!f) continue;
      const docFreq = df.get(qs) || 0;
      const idf = Math.log(1 + (N - docFreq + 0.5) / (docFreq + 0.5));
      const num = f * (k1 + 1);
      const denom = f + k1 * (1 - b + b * (dl / avgDl));
      bm25 += idf * (num / denom);
      if (!matched.includes(qs)) matched.push(qs);
    }

    // Mild expanded concept recall
    for (const es of expandedStems) {
      const f = d.tf.get(es) || 0;
      if (!f) continue;
      const docFreq = df.get(es) || 0;
      const idf = Math.log(1 + (N - docFreq + 0.5) / (docFreq + 0.5));
      bm25 += idf * 0.28 * Math.min(1, f / (f + 1));
    }

    if (bm25 > maxBm25) maxBm25 = bm25;
    rawBm25ByDoc.set(d.id, { score: bm25, matched });
  }

  for (const d of docs) {
    const rawB = rawBm25ByDoc.get(d.id)!;
    const bm25Norm = Math.min(1, rawB.score / Math.max(1.8, maxBm25));
    const lowerFull = d.fullText.toLowerCase();
    const lowerKey = d.key.toLowerCase();

    // Phrase & bigram boost
    let phrase = 0;
    for (const p of analyzed.phrases) {
      if (lowerFull.includes(p)) phrase += 0.75;
    }
    for (const bg of analyzed.bigrams) {
      if (lowerFull.includes(bg)) phrase += 0.35;
    }
    phrase = Math.min(1, phrase);

    // Subword vector cosine similarity
    const subwordVec = cosineSim(queryVec, d.vec);

    // Exact identifier / claim_key boost
    let keyBoost = 0;
    for (const ident of analyzed.identifiers) {
      if (lowerKey.includes(ident)) keyBoost += 0.75;
      else if (lowerFull.includes(ident)) keyBoost += 0.45;
    }
    for (const qt of analyzed.tokens) {
      if (lowerKey.includes(qt)) keyBoost += 0.22;
    }
    keyBoost = Math.min(1, keyBoost);

    const rec = recencyScore(d.timestamp, d.pinned);
    const reinforcement = Math.min(1, Math.log1p(d.recallCount) / 3.2);
    const pinnedBoost = d.pinned ? 0.14 : 0;

    // Intent-aware tier weight
    const tierMult =
      analyzed.intent === "historical_episodic"
        ? d.tier === "folio" ? 1.15 : 0.96
        : d.tier === "claim" ? 1.08 : 0.88;

    const baseRelevance =
      bm25Norm * 0.44 +
      subwordVec * 0.24 +
      phrase * 0.14 +
      keyBoost * 0.18;

    const qualityMultiplier = 0.75 + d.quality * 0.25;
    const finalScore = Math.max(
      0,
      Math.min(
        1.5,
        (baseRelevance * tierMult * qualityMultiplier) +
          rec * 0.08 +
          reinforcement * 0.06 +
          pinnedBoost
      )
    );

    const age = formatAgeBadge(d.timestamp);
    const conf = d.tier === "claim" ? `${Math.round(d.quality * 100)}%` : "folio";
    const metaTag = age ? `${conf}, ${age}` : conf;
    const compressed =
      d.tier === "claim"
        ? `[${d.key}] ${d.text} (${metaTag})`
        : `[folio:${d.key.slice(0, 32)}] ${d.text}`;

    scoredMap.set(d.id, {
      id: d.id,
      tier: d.tier,
      key: d.key,
      kind: d.kind,
      text: d.text,
      compressed,
      tokens: estimateTokens(compressed),
      timestamp: d.timestamp,
      sourceRef: d.sourceRef,
      entryId: d.entryId,
      pinned: d.pinned,
      status: d.status,
      matchedTerms: rawB.matched,
      scores: {
        bm25: round3(bm25Norm),
        phrase: round3(phrase),
        subwordVec: round3(subwordVec),
        keyBoost: round3(keyBoost),
        graphActivation: 0,
        recency: round3(rec),
        quality: round3(d.quality),
        reinforcement: round3(reinforcement),
        pinnedBoost: round3(pinnedBoost),
        finalScore: round3(finalScore),
      },
    });
  }

  // Second pass: 1-hop Graph Spreading Activation from top 3 strong seeds
  const seeds = Array.from(scoredMap.values())
    .sort((a, b) => b.scores.finalScore - a.scores.finalScore)
    .slice(0, 3)
    .filter((s) => s.scores.finalScore >= 0.42);

  for (const seed of seeds) {
    const seedPrefix = seed.key.split(".").slice(0, 2).join(".");
    for (const cand of scoredMap.values()) {
      if (cand.id === seed.id) continue;
      const linked =
        (cand.sourceRef && cand.sourceRef === seed.id) ||
        (seed.sourceRef && seed.sourceRef === cand.id) ||
        (cand.entryId && seed.entryId && cand.entryId === seed.entryId && cand.entryId !== "active_trace") ||
        (seed.tier === "claim" && cand.tier === "claim" && seedPrefix.length >= 4 && cand.key.startsWith(seedPrefix));

      if (linked) {
        const boost = round3(Math.min(0.22, seed.scores.finalScore * 0.24));
        if (boost > cand.scores.graphActivation) {
          cand.scores.finalScore = round3(cand.scores.finalScore - cand.scores.graphActivation + boost);
          cand.scores.graphActivation = boost;
          cand.graphSeedId = seed.id;
        }
      }
    }
  }

  // Sort all candidates and apply Confidence Gate + MMR Redundancy Pruning + Hard Token Budget
  const allSorted = Array.from(scoredMap.values()).sort(
    (a, b) => b.scores.finalScore - a.scores.finalScore
  );

  const aboveThreshold = allSorted.filter((c) => c.scores.finalScore >= threshold);
  const dropped: DroppedCandidate[] = [];

  for (const c of allSorted) {
    if (c.scores.finalScore < threshold) {
      dropped.push({
        id: c.id,
        tier: c.tier,
        key: c.key,
        score: c.scores.finalScore,
        tokens: c.tokens,
        reason: "below_threshold",
        detail: `Score ${c.scores.finalScore} < precision gate ${threshold}`,
      });
    }
  }

  // Greedy MMR packer enforcing hard token budget
  const selected: MemoryCandidate[] = [];
  let tokensUsed = 0;
  let redundantPruned = 0;
  let budgetPruned = 0;

  const selectedStems = new Map<string, Set<string>>();
  for (const c of aboveThreshold) {
    if (selected.length >= maxItems) {
      budgetPruned++;
      dropped.push({
        id: c.id,
        tier: c.tier,
        key: c.key,
        score: c.scores.finalScore,
        tokens: c.tokens,
        reason: "over_budget",
        detail: `Max item cap (${maxItems}) reached`,
      });
      continue;
    }

    const candStems = new Set(tokenize(c.text).map(stemWord));
    let maxSim = 0;
    for (const prevSet of selectedStems.values()) {
      const sim = jaccardSet(candStems, prevSet);
      if (sim > maxSim) maxSim = sim;
    }

    // Penalize near-duplicates aggressively unless it shares exact key (which may signal a conflict we want to catch!)
    const isExactConflictKey = selected.some((s) => s.tier === "claim" && c.tier === "claim" && s.key === c.key);
    if (!isExactConflictKey && maxSim >= 0.72) {
      redundantPruned++;
      dropped.push({
        id: c.id,
        tier: c.tier,
        key: c.key,
        score: c.scores.finalScore,
        tokens: c.tokens,
        reason: "redundant_mmr",
        detail: `MMR similarity ${(maxSim * 100).toFixed(0)}% with already-packed item`,
      });
      continue;
    }

    if (tokensUsed + c.tokens > tokenBudget) {
      budgetPruned++;
      dropped.push({
        id: c.id,
        tier: c.tier,
        key: c.key,
        score: c.scores.finalScore,
        tokens: c.tokens,
        reason: "over_budget",
        detail: `Would use ${tokensUsed + c.tokens}t > budget ${tokenBudget}t`,
      });
      continue;
    }

    selected.push(c);
    selectedStems.set(c.id, candStems);
    tokensUsed += c.tokens;
  }

  const conflicts = detectConflicts(selected);
  const abstained = selected.length === 0;

  const lines: string[] = [];
  if (abstained) {
    lines.push("No verified memory cleared the precision threshold for this query.");
  } else {
    for (const item of selected) {
      lines.push(`- ${item.compressed}`);
    }
    if (conflicts.length) {
      const topC = conflicts[0];
      lines.push(`! Conflict note [${topC.keyPrefix}]: ${topC.reason} Prefer newest verified claim.`);
    }
  }

  const packedText = lines.join("\n");

  return {
    query: analyzed,
    tokenBudget,
    tokensUsed: abstained ? 0 : estimateTokens(packedText),
    threshold,
    abstained,
    packedText,
    selected,
    dropped: dropped.slice(0, 18),
    conflicts,
    stats: {
      claimsScanned: activeClaims.length,
      foliosScanned: folios.length,
      candidatesAboveThreshold: aboveThreshold.length,
      redundantPruned,
      budgetPruned,
      durationMs: Date.now() - started,
    },
  };
}

// =========================================================================
// Automated Self-Evaluation Probe (Measures Precision@1, MRR, Duplicates & Conflicts)
// =========================================================================
export function evaluateMemoryHealth(params: {
  claims: MemoryNode[];
  folios: FolioRecord[];
}): MemoryHealthReport {
  const activeClaims = params.claims.filter((c) => c.status === "active");
  const supersededClaims = params.claims.filter((c) => c.status === "superseded");

  // Self-probes: query each active claim using key + 3 salient content words
  const probeSet = activeClaims.slice(0, 20);
  let hitsAt1 = 0;
  let reciprocalSum = 0;
  let totalTokens = 0;

  for (const target of probeSet) {
    const salient = tokenize(`${target.claim_key || ""} ${target.content}`).slice(0, 5).join(" ");
    const res = retrieveAndPackMemory({
      query: salient || target.claim_key || target.content.slice(0, 40),
      claims: params.claims,
      folios: params.folios,
      tokenBudget: 160,
      threshold: 0.15,
    });
    totalTokens += res.tokensUsed;
    const rankIdx = res.selected.findIndex((s) => s.id === target.id);
    if (rankIdx === 0) hitsAt1++;
    if (rankIdx >= 0) reciprocalSum += 1 / (rankIdx + 1);
  }

  const probesRun = probeSet.length;

  // Duplicate clusters across active claims
  const duplicateClusters: MemoryHealthReport["duplicateClusters"] = [];
  for (let i = 0; i < activeClaims.length; i++) {
    for (let j = i + 1; j < activeClaims.length; j++) {
      const a = activeClaims[i];
      const b = activeClaims[j];
      const aStems = new Set(tokenize(a.content).map(stemWord));
      const bStems = new Set(tokenize(b.content).map(stemWord));
      const sim = jaccardSet(aStems, bStems);
      if (sim >= 0.7) {
        duplicateClusters.push({
          similarity: round3(sim),
          claimA: a.id,
          claimB: b.id,
          keyA: a.claim_key || a.id,
          keyB: b.claim_key || b.id,
        });
      }
    }
  }

  // Conflicts across active claims
  const candidateForms: MemoryCandidate[] = activeClaims.map((c) => ({
    id: c.id,
    tier: "claim",
    key: c.claim_key || c.id,
    kind: c.kind || "fact",
    text: c.content,
    compressed: c.content,
    tokens: estimateTokens(c.content),
    scores: {
      bm25: 0, phrase: 0, subwordVec: 0, keyBoost: 0, graphActivation: 0,
      recency: 1, quality: c.quality_score || 0.9, reinforcement: 0, pinnedBoost: 0, finalScore: 1,
    },
    matchedTerms: [],
  }));
  const conflicts = detectConflicts(candidateForms).slice(0, 12);

  // Stale claims (>30 days without recall and not pinned)
  const staleClaims = activeClaims
    .filter((c) => !c.pinned)
    .map((c) => {
      const ref = c.last_recalled_at || c.at;
      const ageDays = ref ? Math.floor((Date.now() - Date.parse(ref)) / 86400000) : 0;
      return { id: c.id, key: c.claim_key || c.id, ageDays: Number.isNaN(ageDays) ? 0 : ageDays };
    })
    .filter((c) => c.ageDays >= 30)
    .slice(0, 12);

  return {
    checkedAt: new Date().toISOString(),
    activeClaims: activeClaims.length,
    supersededClaims: supersededClaims.length,
    folios: params.folios.length,
    precisionAt1: probesRun ? round3(hitsAt1 / probesRun) : 1,
    mrr: probesRun ? round3(reciprocalSum / probesRun) : 1,
    avgInjectedTokens: probesRun ? Math.round(totalTokens / probesRun) : 0,
    duplicateClusters: duplicateClusters.slice(0, 10),
    conflicts,
    staleClaims,
    probesRun,
  };
}

function round3(n: number): number {
  return Math.round(n * 1000) / 1000;
}

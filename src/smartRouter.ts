export type TaskDifficulty = "light" | "standard" | "complex" | "voice";

export interface FreeModelSlot {
  id: string;
  label: string;
  provider: "google" | "openrouter" | "groq" | "cerebras";
  tier: TaskDifficulty;
  rpmLimit: number;
  rpdLimit: number;
  enabled: boolean;
  recentCalls: number[];
  dailyUsed: number;
  dailyDate: string;
  cooldownUntil: number;
  lastError: string | null;
  lastLatencyMs: number | null;
}

export interface DifficultyConfig {
  complex_length?: number;
  standard_length?: number;
  complex_signals?: string[];
  standard_signals?: string[];
}

export interface RouteDecision {
  model: string;
  provider: FreeModelSlot["provider"];
  difficulty: TaskDifficulty;
  reason: string;
  rpmUsed: number;
  rpmLimit: number;
  rpdUsed: number;
  rpdLimit: number;
  rotated: boolean;
  timestamp: string;
}

function todayStamp(): string {
  return new Date().toISOString().slice(0, 10);
}

export class JarvisSmartRouter {
  readonly slots: FreeModelSlot[] = [
    {
      id: "gemini-3.5-flash-lite",
      label: "Gemini 3.5 Flash-Lite (Free Tier · Highest Quota)",
      provider: "google",
      tier: "light",
      rpmLimit: 30,
      rpdLimit: 1500,
      enabled: true,
      recentCalls: [],
      dailyUsed: 0,
      dailyDate: todayStamp(),
      cooldownUntil: 0,
      lastError: null,
      lastLatencyMs: null,
    },
    {
      id: "gemini-helium",
      label: "Gemini Helium (Free Tier · Balanced)",
      provider: "google",
      tier: "standard",
      rpmLimit: 15,
      rpdLimit: 1000,
      enabled: true,
      recentCalls: [],
      dailyUsed: 0,
      dailyDate: todayStamp(),
      cooldownUntil: 0,
      lastError: null,
      lastLatencyMs: null,
    },
    {
      id: "gemini-4-hydrogen",
      label: "Gemini 4 Hydrogen (Free Tier · Deep Reasoning)",
      provider: "google",
      tier: "complex",
      rpmLimit: 15,
      rpdLimit: 500,
      enabled: true,
      recentCalls: [],
      dailyUsed: 0,
      dailyDate: todayStamp(),
      cooldownUntil: 0,
      lastError: null,
      lastLatencyMs: null,
    },
    {
      id: "gemini-4-live",
      label: "Gemini 4 Live (Voice Free Tier)",
      provider: "google",
      tier: "voice",
      rpmLimit: 15,
      rpdLimit: 250,
      enabled: true,
      recentCalls: [],
      dailyUsed: 0,
      dailyDate: todayStamp(),
      cooldownUntil: 0,
      lastError: null,
      lastLatencyMs: null,
    },
  ];

  readonly history: RouteDecision[] = [];

  // Difficulty signals. Defaults match the historical hardcoded values; the
  // shared config/routing_rules.json "difficulty" section can override them so
  // both stacks read their routing keywords from one config file.
  private complexLength = 180;
  private standardLength = 55;
  private complexSignals: RegExp[] = [
    /\b(code|edit|modify|refactor|patch|create panel|new panel|implement|debug|audit|verify|script|algorithm)\b/,
    /\b(research|search|web|fetch|url|analyze|compare|summarize all|consolidate|multi|every panel|push)\b/,
    /\b(folio|dossier|letter|memory|ledger|schedule|workflow|librarian)\b/,
  ];
  private standardSignal = /\b(how|why|what|list|check|run|find|tell|explain|show)\b/;

  setDifficultyConfig(cfg?: DifficultyConfig | null): void {
    if (!cfg) return;
    if (typeof cfg.complex_length === "number" && cfg.complex_length > 0) this.complexLength = cfg.complex_length;
    if (typeof cfg.standard_length === "number" && cfg.standard_length > 0) this.standardLength = cfg.standard_length;
    const compile = (list?: string[]): RegExp[] | null => {
      if (!Array.isArray(list) || list.length === 0) return null;
      try {
        return list.map((s) => new RegExp(s));
      } catch {
        return null; // invalid regex in config: keep defaults
      }
    };
    const complex = compile(cfg.complex_signals);
    if (complex) this.complexSignals = complex;
    const standard = compile(cfg.standard_signals);
    if (standard) this.standardSignal = standard[0];
  }

  private pruneSlot(slot: FreeModelSlot, now: number): void {
    const day = todayStamp();
    if (slot.dailyDate !== day) {
      slot.dailyDate = day;
      slot.dailyUsed = 0;
    }
    const cutoff = now - 60_000;
    slot.recentCalls = slot.recentCalls.filter((ts) => ts > cutoff);
  }

  classifyDifficulty(prompt: string, voiceMode = false): TaskDifficulty {
    if (voiceMode) return "voice";
    const text = (prompt || "").trim();
    const low = text.toLowerCase();

    if (text.length > this.complexLength || this.complexSignals.some((re) => re.test(low))) {
      return "complex";
    }
    if (text.length > this.standardLength || this.standardSignal.test(low)) {
      return "standard";
    }
    return "light";
  }

  private isEligible(slot: FreeModelSlot, now: number): boolean {
    this.pruneSlot(slot, now);
    if (!slot.enabled) return false;
    if (slot.cooldownUntil > now) return false;
    if (slot.recentCalls.length >= slot.rpmLimit) return false;
    if (slot.dailyUsed >= slot.rpdLimit) return false;
    return true;
  }

  private remainingRatio(slot: FreeModelSlot, now: number): number {
    this.pruneSlot(slot, now);
    const rpmRem = Math.max(0, (slot.rpmLimit - slot.recentCalls.length) / Math.max(1, slot.rpmLimit));
    const rpdRem = Math.max(0, (slot.rpdLimit - slot.dailyUsed) / Math.max(1, slot.rpdLimit));
    return Math.min(rpmRem, rpdRem);
  }

  selectRoute(prompt: string, options?: { voiceMode?: boolean; excludeModels?: string[] }): RouteDecision {
    const now = Date.now();
    const difficulty = this.classifyDifficulty(prompt, Boolean(options?.voiceMode));
    const excluded = new Set(options?.excludeModels || []);

    // Concierge always starts on the highest-quota free-tier model (gemini-3.5-flash-lite),
    // stepping up through gemini-helium and gemini-4-hydrogen only when needed or rotated.
    const orderByDifficulty: Record<TaskDifficulty, string[]> = {
      light: ["gemini-3.5-flash-lite", "gemini-helium", "gemini-4-hydrogen", "gemini-4-live"],
      standard: ["gemini-3.5-flash-lite", "gemini-helium", "gemini-4-hydrogen", "gemini-4-live"],
      complex: ["gemini-3.5-flash-lite", "gemini-helium", "gemini-4-hydrogen", "gemini-4-live"],
      voice: ["gemini-4-live", "gemini-3.5-flash-lite", "gemini-helium", "gemini-4-hydrogen"],
    };

    const preferredIds = orderByDifficulty[difficulty];
    const primaryId = preferredIds[0];

    // Check if primary is eligible and has comfortable allowance (>15% headroom), otherwise rotate
    const candidates = preferredIds
      .map((id) => this.slots.find((s) => s.id === id))
      .filter((s): s is FreeModelSlot => s !== undefined)
      .filter((s) => !excluded.has(s.id));

    let chosen = candidates.find((s) => this.isEligible(s, now) && this.remainingRatio(s, now) > 0.15);
    if (!chosen) {
      chosen = candidates.find((s) => this.isEligible(s, now));
    }
    if (!chosen) {
      // Fallback: pick enabled slot with earliest cooldown or lowest usage even if tight
      chosen =
        candidates.find((s) => s.enabled) ||
        this.slots.find((s) => s.enabled && !excluded.has(s.id)) ||
        this.slots[0];
    }

    this.pruneSlot(chosen, now);
    const rotated = chosen.id !== primaryId;
    const reason = rotated
      ? `Rotated to ${chosen.id} for ${difficulty} task (${primaryId} quota/cooldown protection)`
      : `Selected ${chosen.id} for ${difficulty} task (${chosen.rpdLimit - chosen.dailyUsed}/${chosen.rpdLimit} daily free allowance remaining)`;

    const decision: RouteDecision = {
      model: chosen.id,
      provider: chosen.provider,
      difficulty,
      reason,
      rpmUsed: chosen.recentCalls.length,
      rpmLimit: chosen.rpmLimit,
      rpdUsed: chosen.dailyUsed,
      rpdLimit: chosen.rpdLimit,
      rotated,
      timestamp: new Date().toISOString(),
    };
    this.history.unshift(decision);
    if (this.history.length > 40) this.history.length = 40;
    return decision;
  }

  recordOutcome(modelId: string, ok: boolean, latencyMs: number, errorMessage?: string): void {
    const now = Date.now();
    const slot = this.slots.find((s) => s.id === modelId);
    if (!slot) return;
    this.pruneSlot(slot, now);
    slot.recentCalls.push(now);
    slot.dailyUsed += 1;
    slot.lastLatencyMs = latencyMs;
    if (ok) {
      slot.lastError = null;
      slot.cooldownUntil = 0;
    } else {
      slot.lastError = errorMessage || "Request failed";
      const isQuota = /429|RESOURCE_EXHAUSTED|quota|rate/i.test(slot.lastError);
      if (isQuota) {
        slot.cooldownUntil = now + 60_000;
      }
    }
  }

  setModelEnabled(modelId: string, enabled: boolean): void {
    const slot = this.slots.find((s) => s.id === modelId);
    if (slot) slot.enabled = enabled;
  }

  getSnapshot() {
    const now = Date.now();
    return {
      models: this.slots.map((s) => {
        this.pruneSlot(s, now);
        return {
          id: s.id,
          label: s.label,
          provider: s.provider,
          tier: s.tier,
          enabled: s.enabled,
          rpmUsed: s.recentCalls.length,
          rpmLimit: s.rpmLimit,
          rpdUsed: s.dailyUsed,
          rpdLimit: s.rpdLimit,
          remainingDaily: Math.max(0, s.rpdLimit - s.dailyUsed),
          cooldownSeconds: Math.max(0, Math.ceil((s.cooldownUntil - now) / 1000)),
          lastError: s.lastError,
          lastLatencyMs: s.lastLatencyMs,
        };
      }),
      recentDecisions: this.history.slice(0, 12),
    };
  }
}

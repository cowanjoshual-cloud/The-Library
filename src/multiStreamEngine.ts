import fs from "node:fs";
import path from "node:path";
import { randomUUID } from "node:crypto";
import type { LibraryStore } from "./libraryStore.ts";
import type { TieredMemorySystem, WorkingStep, WorkingTrace } from "./tieredMemory.ts";
import type { AtomicAdventureEngine } from "./atomicAdventureEngine.ts";
import { callLibrarianModel, getGeminiClient } from "./modelBackend.ts";

export interface StreamPlan {
  id: string;
  label: string;
  objective: string;
}

export interface StreamRunRecord {
  streamId: string;
  wave: number;
  label: string;
  objective: string;
  traceId: string;
  stepsCount: number;
  avgTokensPerHop: number;
  maxTokensPerHop: number;
  model: string;
  provider: string;
  status: "completed" | "error";
  summary: string;
  distilledFacts: string[];
  startedAt: string;
  completedAt: string;
}

export interface RefinementRecord {
  wave: number;
  committedClaims: Array<{ id: string; claimKey: string; content: string }>;
  nextStreams: StreamPlan[];
  done: boolean;
  rationale: string;
  model: string;
}

export interface MultiStreamSession {
  id: string;
  persona: "concierge" | "librarian";
  userQuery: string;
  status: "planning" | "running" | "refining" | "paused" | "synthesizing" | "completed" | "stopped" | "error";
  startedAt: string;
  completedAt?: string;
  wavesRun: number;
  totalHops: number;
  totalRefinedClaims: number;
  streams: StreamRunRecord[];
  refinements: RefinementRecord[];
  finalAnswer: string;
  modelUsed: string;
  providerUsed: string;
}

export type MultiStreamEvent =
  | { type: "session_started"; sessionId: string; userQuery: string; persona: string }
  | { type: "wave_planned"; sessionId: string; wave: number; streams: StreamPlan[]; model: string }
  | { type: "stream_started"; sessionId: string; wave: number; streamId: string; label: string; objective: string }
  | { type: "stream_hop"; sessionId: string; wave: number; streamId: string; step: WorkingStep }
  | { type: "stream_completed"; sessionId: string; wave: number; record: StreamRunRecord }
  | { type: "refinement_completed"; sessionId: string; refinement: RefinementRecord }
  | {
      type: "wave_checkpoint";
      sessionId: string;
      wave: number;
      totalHops: number;
      totalStreams: number;
      totalRefinedClaims: number;
      nextStreamsCount: number;
      rationale: string;
    }
  | { type: "session_stopped"; sessionId: string; wavesRun: number; totalHops: number; totalRefinedClaims: number }
  | { type: "session_completed"; sessionId: string; totalStreams: number; totalHops: number; totalRefinedClaims: number };

interface ActiveSessionControl {
  abortController: AbortController;
  stopped: boolean;
  checkpointResolver: ((action: "continue" | "stop") => void) | null;
}

const MAX_SAVED_SESSIONS = 50;

export class MultiStreamAtomicEngine {
  private readonly store: LibraryStore;
  private readonly memory: TieredMemorySystem;
  private readonly atomicEngine: AtomicAdventureEngine;
  private readonly rootDir: string;
  private readonly sessionsFile: string;
  private readonly sessions = new Map<string, MultiStreamSession>();
  private readonly activeControls = new Map<string, ActiveSessionControl>();

  constructor(
    store: LibraryStore,
    memory: TieredMemorySystem,
    atomicEngine: AtomicAdventureEngine,
    rootDir: string = process.cwd()
  ) {
    this.store = store;
    this.memory = memory;
    this.atomicEngine = atomicEngine;
    this.rootDir = rootDir;
    this.sessionsFile = path.join(rootDir, ".runtime", "multi_stream_sessions.json");
    this.loadSessions();
  }

  private loadSoulExcerpt(): string {
    try {
      const p = path.join(this.rootDir, "LIBRARIAN_SOUL.md");
      if (fs.existsSync(p)) {
        return fs.readFileSync(p, "utf-8").slice(0, 480).replace(/\s+/g, " ").trim();
      }
    } catch {
      // ignore missing soul file
    }
    return "You are The Librarian orchestrating parallel stateless atomic reasoning streams.";
  }

  private loadSessions(): void {
    try {
      if (!fs.existsSync(this.sessionsFile)) return;
      const parsed = JSON.parse(fs.readFileSync(this.sessionsFile, "utf-8"));
      if (Array.isArray(parsed)) {
        for (const s of parsed) {
          if (s && typeof s.id === "string") {
            this.sessions.set(s.id, s as MultiStreamSession);
          }
        }
      }
    } catch {
      // start fresh if unreadable
    }
  }

  private saveSessions(): void {
    try {
      const dir = path.dirname(this.sessionsFile);
      fs.mkdirSync(dir, { recursive: true });
      const latest = Array.from(this.sessions.values())
        .sort((a, b) => b.startedAt.localeCompare(a.startedAt))
        .slice(0, MAX_SAVED_SESSIONS);
      const tmp = `${this.sessionsFile}.${process.pid}.${randomUUID().slice(0, 6)}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(latest, null, 2), "utf-8");
      fs.renameSync(tmp, this.sessionsFile);
    } catch {
      // non-fatal persistence failure
    }
  }

  listSessions(limit = 20): MultiStreamSession[] {
    return Array.from(this.sessions.values())
      .sort((a, b) => b.startedAt.localeCompare(a.startedAt))
      .slice(0, Math.max(1, limit));
  }

  getSession(id: string): MultiStreamSession | null {
    return this.sessions.get(id) || null;
  }

  stopSession(id: string): { ok: boolean; status: string } {
    const ctrl = this.activeControls.get(id);
    const session = this.sessions.get(id);
    if (!session) return { ok: false, status: "not_found" };
    if (!ctrl) return { ok: false, status: session.status };
    ctrl.stopped = true;
    ctrl.abortController.abort();
    if (ctrl.checkpointResolver) {
      const resolve = ctrl.checkpointResolver;
      ctrl.checkpointResolver = null;
      resolve("stop");
    }
    return { ok: true, status: "stopping" };
  }

  continueSession(id: string): { ok: boolean; status: string } {
    const ctrl = this.activeControls.get(id);
    const session = this.sessions.get(id);
    if (!session) return { ok: false, status: "not_found" };
    if (!ctrl || !ctrl.checkpointResolver) return { ok: false, status: session.status };
    const resolve = ctrl.checkpointResolver;
    ctrl.checkpointResolver = null;
    session.status = "running";
    resolve("continue");
    return { ok: true, status: "running" };
  }

  private waitForCheckpoint(control: ActiveSessionControl, timeoutMs = 10 * 60 * 1000): Promise<"continue" | "stop"> {
    if (control.stopped) return Promise.resolve("stop");
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        if (control.checkpointResolver) {
          control.checkpointResolver = null;
          resolve("stop");
        }
      }, timeoutMs);
      control.checkpointResolver = (action) => {
        clearTimeout(timer);
        resolve(action);
      };
    });
  }

  /**
   * Fresh, stateless single-turn LLM call. Prefers configured Librarian model
   * for librarian persona, then Gemini API. Never fakes output with keywords.
   */
  private async callStatelessLlm(
    persona: "concierge" | "librarian",
    systemInstruction: string,
    prompt: string,
    preferredModel: "fast" | "primary" = "fast"
  ): Promise<{ text: string; model: string; provider: string } | null> {
    if (persona === "librarian") {
      try {
        const out = await callLibrarianModel(this.store, systemInstruction, prompt);
        if (out.text && out.provider !== "local-fallback") {
          return { text: out.text.trim(), model: out.model, provider: out.provider };
        }
      } catch {
        // fall through to Gemini if configured
      }
    }

    const ai = getGeminiClient();
    if (ai) {
      // Concierge uses highest-quota free tier first (gemini-3.5-flash-lite -> gemini-helium);
      // Librarian uses gemini-4-hydrogen when falling back to Gemini.
      const primaryModel = persona === "librarian" ? "gemini-4-hydrogen" : "gemini-3.5-flash-lite";
      const fallbackModel = persona === "librarian" ? "gemini-helium" : "gemini-helium";
      const candidates = preferredModel === "primary" ? [primaryModel, fallbackModel] : ["gemini-3.5-flash-lite", fallbackModel];
      for (const model of candidates) {
        try {
          const interaction = await ai.interactions.create({
            model,
            input: prompt,
            system_instruction: systemInstruction,
            store: false,
          });
          const text = (interaction.output_text || "").trim();
          if (text) {
            return { text, model, provider: "google" };
          }
        } catch {
          // try next free-tier fallback
        }
      }
    }

    return null;
  }

  private async planInitialStreams(
    userQuery: string,
    persona: "concierge" | "librarian"
  ): Promise<{ streams: StreamPlan[]; model: string; provider: string } | null> {
    const soul = this.loadSoulExcerpt();
    const memoryPack = this.memory.packContext(userQuery, {
      tokenBudget: 160,
      maxItems: 4,
      threshold: 0.25,
      includeFolios: true,
      reinforce: false,
    });
    const memBlock =
      memoryPack && !memoryPack.abstained
        ? `Relevant Existing Memory:\n${memoryPack.packedText}\n`
        : "";

    const prompt =
      `Identity (reloaded): ${soul}\n` +
      `User Request: "${userQuery}"\n` +
      memBlock +
      `Decompose this request into 2 to 4 complementary, independent atomic investigation streams.\n` +
      `Each stream will run its own iterative hop-by-hop room loop to gather evidence and feed memory.\n` +
      `Return ONLY valid JSON: {"streams": [{"label": "short name", "objective": "focused single goal"}]}`;

    const res = await this.callStatelessLlm(
      persona,
      "You are The Library's multi-stream session planner. Output ONLY valid JSON.",
      prompt,
      "fast"
    );
    if (!res) return null;

    const match = res.text.match(/\{[\s\S]*\}/);
    if (!match) {
      return {
        streams: [
          {
            id: `stream_${randomUUID().slice(0, 6)}`,
            label: "primary",
            objective: userQuery,
          },
        ],
        model: res.model,
        provider: res.provider,
      };
    }

    try {
      const parsed = JSON.parse(match[0]) as { streams?: Array<{ label?: string; objective?: string }> };
      const raw = Array.isArray(parsed.streams) ? parsed.streams : [];
      const streams: StreamPlan[] = raw
        .filter((s) => s && typeof s.objective === "string" && s.objective.trim())
        .slice(0, 5)
        .map((s, idx) => ({
          id: `stream_${randomUUID().slice(0, 6)}`,
          label: String(s.label || `stream_${idx + 1}`).trim().slice(0, 40),
          objective: String(s.objective).trim(),
        }));
      if (!streams.length) {
        streams.push({ id: `stream_${randomUUID().slice(0, 6)}`, label: "primary", objective: userQuery });
      }
      return { streams, model: res.model, provider: res.provider };
    } catch {
      return {
        streams: [{ id: `stream_${randomUUID().slice(0, 6)}`, label: "primary", objective: userQuery }],
        model: res.model,
        provider: res.provider,
      };
    }
  }

  private async refineAndPlanNextWave(
    userQuery: string,
    persona: "concierge" | "librarian",
    wave: number,
    allStreams: StreamRunRecord[],
    seenObjectives: Set<string>,
    sessionId: string
  ): Promise<RefinementRecord> {
    const soul = this.loadSoulExcerpt();
    const waveSummary = allStreams
      .slice(-8)
      .map(
        (s) =>
          `[Wave ${s.wave} · ${s.label}] (${s.stepsCount} hops): ${s.summary.slice(0, 220)}` +
          (s.distilledFacts.length ? `\n  Facts: ${s.distilledFacts.slice(0, 4).join(" | ")}` : "")
      )
      .join("\n");

    const prompt =
      `Identity (reloaded): ${soul}\n` +
      `User Request: "${userQuery}"\n` +
      `Completed Wave: ${wave}\n` +
      `Stream Findings So Far:\n${waveSummary}\n\n` +
      `Review all findings critically:\n` +
      `1. Extract durable, verified facts to commit to long-term semantic memory (claim_key + concise content).\n` +
      `2. Identify any remaining gaps, contradictions, or leads that warrant another wave of atomic streams.\n` +
      `3. Set "done": true only when memory is refined and enough verified evidence exists to answer thoroughly.\n` +
      `Return ONLY valid JSON: {"claims": [{"claim_key": "domain.key", "content": "concise verified fact"}], "next_streams": [{"label": "name", "objective": "focused follow-up goal"}], "done": true|false, "rationale": "short reason"}`;

    const res = await this.callStatelessLlm(
      persona,
      "You are The Library's recursive memory refiner. Output ONLY valid JSON.",
      prompt,
      "fast"
    );

    if (!res) {
      return {
        wave,
        committedClaims: [],
        nextStreams: [],
        done: true,
        rationale: "No live refiner model reachable; finalizing with collected evidence.",
        model: "none",
      };
    }

    const committedClaims: RefinementRecord["committedClaims"] = [];
    const nextStreams: StreamPlan[] = [];
    let done = true;
    let rationale = "Memory refined.";

    const match = res.text.match(/\{[\s\S]*\}/);
    if (match) {
      try {
        const parsed = JSON.parse(match[0]) as {
          claims?: Array<{ claim_key?: string; content?: string }>;
          next_streams?: Array<{ label?: string; objective?: string }>;
          done?: boolean;
          rationale?: string;
        };

        if (Array.isArray(parsed.claims)) {
          for (const c of parsed.claims.slice(0, 8)) {
            const key = String(c?.claim_key || "").trim();
            const content = String(c?.content || "").trim();
            if (key && content && content.length >= 6) {
              const node = this.memory.commitClaim({
                claimKey: key,
                content,
                kind: "fact",
                sourceRef: `multistream:${sessionId}:w${wave}`,
                entryId: sessionId,
              });
              committedClaims.push({ id: node.id, claimKey: key, content });
            }
          }
        }

        if (Array.isArray(parsed.next_streams)) {
          for (const ns of parsed.next_streams.slice(0, 3)) {
            const objective = String(ns?.objective || "").trim();
            const normObj = objective.toLowerCase();
            if (objective && !seenObjectives.has(normObj)) {
              seenObjectives.add(normObj);
              nextStreams.push({
                id: `stream_${randomUUID().slice(0, 6)}`,
                label: String(ns?.label || `refine_w${wave + 1}`).trim().slice(0, 40),
                objective,
              });
            }
          }
        }

        done = parsed.done === true || nextStreams.length === 0;
        if (parsed.rationale) rationale = String(parsed.rationale).trim();
      } catch {
        done = true;
        rationale = "Refiner returned unparseable JSON; finalizing with collected evidence.";
      }
    }

    // Consolidate folios produced by this wave into durable memory
    try {
      this.memory.consolidateIdleMemories({ force: true });
    } catch {
      // non-fatal
    }

    return {
      wave,
      committedClaims,
      nextStreams,
      done,
      rationale,
      model: res.model,
    };
  }

  async runSession(params: {
    userQuery: string;
    persona: "concierge" | "librarian";
    maxStepsPerStream?: number;
    maxWaves?: number;
    checkpointEveryWaves?: number;
    googleAccessToken?: string;
    onEvent?: (ev: MultiStreamEvent) => void;
  }): Promise<{
    session: MultiStreamSession;
    final_answer: string;
    trace: { steps: Array<{ stepIndex: number; panel: string; action: string; stream?: string; wave?: number }> };
    avgTokensPerHop: number;
    maxTokensPerHop: number;
    model: string;
    provider: string;
  }> {
    const userQuery = params.userQuery.trim();
    const persona = params.persona;
    const emit = (ev: MultiStreamEvent) => {
      if (typeof params.onEvent === "function") {
        try {
          params.onEvent(ev);
        } catch {
          // ignore listener errors
        }
      }
    };

    const reqWaves = Number(params.maxWaves ?? 0);
    // Uncapped recursive wave loop unless caller explicitly passes a positive maxWaves;
    // terminates cleanly when Refiner signals done, produces no novel follow-up streams, or user stops.
    const maxWaves = Number.isFinite(reqWaves) && reqWaves > 0 ? Math.floor(reqWaves) : Infinity;
    const reqCheckpoint = Number(params.checkpointEveryWaves ?? 0);
    const checkpointEveryWaves = Number.isFinite(reqCheckpoint) && reqCheckpoint > 0 ? Math.floor(reqCheckpoint) : 0;
    const maxStepsPerStream = Number(params.maxStepsPerStream ?? 0);

    const sessionId = `ms_${Date.now()}_${randomUUID().slice(0, 6)}`;
    const session: MultiStreamSession = {
      id: sessionId,
      persona,
      userQuery,
      status: "planning",
      startedAt: new Date().toISOString(),
      wavesRun: 0,
      totalHops: 0,
      totalRefinedClaims: 0,
      streams: [],
      refinements: [],
      finalAnswer: "",
      modelUsed: "none",
      providerUsed: "none",
    };
    const control: ActiveSessionControl = {
      abortController: new AbortController(),
      stopped: false,
      checkpointResolver: null,
    };
    this.sessions.set(sessionId, session);
    this.activeControls.set(sessionId, control);
    this.saveSessions();
    emit({ type: "session_started", sessionId, userQuery, persona });

    try {
    // 1. Decompose the prompt into parallel cognitive streams (zero keyword routing)
    const initialPlan = await this.planInitialStreams(userQuery, persona);
    if (!initialPlan) {
      session.status = "error";
      session.finalAnswer =
        "No live LLM is configured or reachable right now, so I could not decompose this prompt into multi-stream atomic sessions. Connect GEMINI_API_KEY or a local OpenAI-compatible model endpoint.";
      session.completedAt = new Date().toISOString();
      this.saveSessions();
      return {
        session,
        final_answer: session.finalAnswer,
        trace: { steps: [] },
        avgTokensPerHop: 0,
        maxTokensPerHop: 0,
        model: "none",
        provider: "none",
      };
    }

    session.modelUsed = initialPlan.model;
    session.providerUsed = initialPlan.provider;
    let currentStreams: StreamPlan[] = initialPlan.streams;
    const seenObjectives = new Set(currentStreams.map((s) => s.objective.toLowerCase()));
    const combinedSteps: Array<{ stepIndex: number; panel: string; action: string; stream?: string; wave?: number }> = [];
    const allHopTokens: number[] = [];

    // 2. Recursive Multi-Wave Execution & Memory Refinement
    let wave = 1;
    while (currentStreams.length > 0 && wave <= maxWaves && !control.stopped) {
      session.status = "running";
      session.wavesRun = wave;
      emit({ type: "wave_planned", sessionId, wave, streams: currentStreams, model: session.modelUsed });

      const wavePromises = currentStreams.map(async (plan): Promise<StreamRunRecord> => {
        const startedAt = new Date().toISOString();
        emit({
          type: "stream_started",
          sessionId,
          wave,
          streamId: plan.id,
          label: plan.label,
          objective: plan.objective,
        });

        try {
          const out = await this.atomicEngine.runAdventure({
            userQuery: `[Stream: ${plan.label}] ${plan.objective}\n(Overall user goal: ${userQuery})`,
            persona,
            maxSteps: maxStepsPerStream,
            signal: control.abortController.signal,
            googleAccessToken: params.googleAccessToken,
            onStep: (step) => {
              emit({ type: "stream_hop", sessionId, wave, streamId: plan.id, step });
              if (typeof step.totalTokens === "number") {
                allHopTokens.push(step.totalTokens);
              }
            },
          });

          const trace: WorkingTrace = out.trace;
          const record: StreamRunRecord = {
            streamId: plan.id,
            wave,
            label: plan.label,
            objective: plan.objective,
            traceId: trace.id,
            stepsCount: trace.steps.length,
            avgTokensPerHop: out.avgTokensPerHop,
            maxTokensPerHop: out.maxTokensPerHop,
            model: out.model,
            provider: out.provider,
            status: "completed",
            summary: out.final_answer,
            distilledFacts: [...trace.distilledFacts],
            startedAt,
            completedAt: new Date().toISOString(),
          };
          for (const st of trace.steps) {
            combinedSteps.push({
              stepIndex: combinedSteps.length + 1,
              panel: `${plan.label}/${st.panel}`,
              action: st.action,
              stream: plan.label,
              wave,
            });
          }
          emit({ type: "stream_completed", sessionId, wave, record });
          return record;
        } catch (err) {
          const record: StreamRunRecord = {
            streamId: plan.id,
            wave,
            label: plan.label,
            objective: plan.objective,
            traceId: "",
            stepsCount: 0,
            avgTokensPerHop: 0,
            maxTokensPerHop: 0,
            model: "none",
            provider: "none",
            status: "error",
            summary: (err as Error).message || "Stream execution failed",
            distilledFacts: [],
            startedAt,
            completedAt: new Date().toISOString(),
          };
          emit({ type: "stream_completed", sessionId, wave, record });
          return record;
        }
      });

      const settled = await Promise.allSettled(wavePromises);
      for (const r of settled) {
        if (r.status === "fulfilled") {
          session.streams.push(r.value);
          session.totalHops += r.value.stepsCount;
        }
      }
      this.saveSessions();

      if (control.stopped) {
        break;
      }

      // 3. Recursive Memory Refinement between waves
      session.status = "refining";
      const refinement = await this.refineAndPlanNextWave(
        userQuery,
        persona,
        wave,
        session.streams,
        seenObjectives,
        sessionId
      );
      session.refinements.push(refinement);
      session.totalRefinedClaims += refinement.committedClaims.length;
      emit({ type: "refinement_completed", sessionId, refinement });
      this.saveSessions();

      if (control.stopped || refinement.done || refinement.nextStreams.length === 0) {
        break;
      }

      // Soft wave checkpoint prompt (no hard cap: lets user continue indefinitely or stop cleanly)
      if (checkpointEveryWaves > 0 && wave % checkpointEveryWaves === 0 && wave < maxWaves) {
        session.status = "paused";
        this.saveSessions();
        emit({
          type: "wave_checkpoint",
          sessionId,
          wave,
          totalHops: session.totalHops,
          totalStreams: session.streams.length,
          totalRefinedClaims: session.totalRefinedClaims,
          nextStreamsCount: refinement.nextStreams.length,
          rationale: refinement.rationale,
        });
        const action = await this.waitForCheckpoint(control);
        if (action === "stop" || control.stopped) {
          control.stopped = true;
          break;
        }
      }

      currentStreams = refinement.nextStreams;
      wave += 1;
    }

    // 4. Final Cross-Stream Synthesis (Fresh Stateless Single-Turn LLM call)
    session.status = "synthesizing";
    const soulFinal = this.loadSoulExcerpt();
    const synthPack = this.memory.packContext(userQuery, {
      tokenBudget: 260,
      maxItems: 8,
      threshold: 0.25,
      includeFolios: true,
      reinforce: true,
    });
    const streamEvidence = session.streams
      .map(
        (s) =>
          `### Wave ${s.wave} · ${s.label} (${s.stepsCount} hops)\n${s.summary}` +
          (s.distilledFacts.length ? `\nVerified facts: ${s.distilledFacts.join("; ")}` : "")
      )
      .join("\n\n");

    const refinedClaimsText = session.refinements
      .flatMap((r) => r.committedClaims.map((c) => `- [${c.claimKey}] ${c.content}`))
      .join("\n");

    const synthPrompt =
      `Identity (reloaded): ${soulFinal}\n` +
      `User Request: "${userQuery}"\n\n` +
      `Cross-Stream Evidence (${session.wavesRun} wave(s), ${session.streams.length} stream(s), ${session.totalHops} total atomic hops):\n` +
      `${streamEvidence}\n\n` +
      (refinedClaimsText ? `Newly Refined Memory Claims:\n${refinedClaimsText}\n\n` : "") +
      (!synthPack.abstained && synthPack.packedText ? `Long-Term Memory Context:\n${synthPack.packedText}\n\n` : "") +
      `Synthesize one crisp, coherent, authoritative final answer grounded strictly in the collected cross-stream evidence. Preserve uncertainty where evidence is incomplete.`;

    const synthSystem =
      persona === "librarian"
        ? "You are The Librarian of The Library. Deliver a rigorous, clear synthesis of all cross-stream evidence."
        : "You are the Concierge at the front desk of The Library. Deliver a warm, clear, direct synthesis of all cross-stream evidence.";

    const finalRes = await this.callStatelessLlm(persona, synthSystem, synthPrompt, "primary");
    if (finalRes) {
      session.finalAnswer = finalRes.text;
      session.modelUsed = finalRes.model;
      session.providerUsed = finalRes.provider;
    } else {
      session.finalAnswer = session.streams
        .map((s) => `**${s.label}**: ${s.summary}`)
        .join("\n\n");
    }

    session.status = control.stopped ? "stopped" : "completed";
    session.completedAt = new Date().toISOString();
    this.saveSessions();

    const avgTokensPerHop = allHopTokens.length
      ? Math.round(allHopTokens.reduce((a, b) => a + b, 0) / allHopTokens.length)
      : Math.ceil(synthPrompt.length / 4);
    const maxTokensPerHop = allHopTokens.length ? Math.max(...allHopTokens) : avgTokensPerHop;

    this.store.recordActivity(
      persona,
      "multi_stream_session",
      { userQuery, waves: session.wavesRun, streams: session.streams.length, hops: session.totalHops, stopped: control.stopped },
      { refinedClaims: session.totalRefinedClaims, model: session.modelUsed },
      Date.now() - new Date(session.startedAt).getTime(),
      "success"
    );

    if (control.stopped) {
      emit({
        type: "session_stopped",
        sessionId,
        wavesRun: session.wavesRun,
        totalHops: session.totalHops,
        totalRefinedClaims: session.totalRefinedClaims,
      });
    } else {
      emit({
        type: "session_completed",
        sessionId,
        totalStreams: session.streams.length,
        totalHops: session.totalHops,
        totalRefinedClaims: session.totalRefinedClaims,
      });
    }

    return {
      session,
      final_answer: session.finalAnswer,
      trace: { steps: combinedSteps },
      avgTokensPerHop,
      maxTokensPerHop,
      model: session.modelUsed,
      provider: session.providerUsed,
    };
    } finally {
      this.activeControls.delete(sessionId);
    }
  }
}

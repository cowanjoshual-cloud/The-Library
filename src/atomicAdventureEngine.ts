import fs from "node:fs";
import path from "node:path";
import type { LibraryStore } from "./libraryStore.ts";
import type { JarvisSmartRouter } from "./smartRouter.ts";
import type { TieredMemorySystem, WorkingTrace, WorkingStep } from "./tieredMemory.ts";
import { getGeminiClient, callLibrarianModel } from "./modelBackend.ts";

export interface AtomicActionResult {
  outputSnippet: string;
  discoveredFacts: string[];
  status: "success" | "error";
}

export class AtomicAdventureEngine {
  private readonly store: LibraryStore;
  private readonly smartRouter: JarvisSmartRouter;
  private readonly memory: TieredMemorySystem;
  private readonly rootDir: string;

  constructor(store: LibraryStore, smartRouter: JarvisSmartRouter, memory: TieredMemorySystem) {
    this.store = store;
    this.smartRouter = smartRouter;
    this.memory = memory;
    this.rootDir = process.cwd();
  }

  // =========================================================================
  // Atomic Panel Implementations (Isolated, Fast, Minimal Context)
  // =========================================================================
  private async executeAtomicPanel(
    panel: string,
    arg: string,
    trace: WorkingTrace
  ): Promise<AtomicActionResult> {
    const cleanArg = String(arg || "").trim();

    switch (panel) {
      case "memory_recall": {
        const claims = this.memory.recallSemantic(cleanArg, 3);
        const folios = this.memory.recallEpisodic(cleanArg, 2);

        const facts: string[] = [];
        for (const c of claims) {
          facts.push(`Claim [${c.node.claim_key || "fact"}]: ${c.node.content}`);
        }
        for (const f of folios) {
          facts.push(`Prior Folio [${f.folio.title}]: ${f.excerpt.slice(0, 100)}…`);
        }

        const out = facts.length
          ? `Recalled ${facts.length} memory item(s): ${facts.join("; ")}`
          : `No prior memory matching "${cleanArg}" found.`;

        return {
          outputSnippet: out,
          discoveredFacts: facts,
          status: "success",
        };
      }

      case "file_read": {
        if (!cleanArg) {
          return { outputSnippet: "No file path specified", discoveredFacts: [], status: "error" };
        }
        const rel = cleanArg.replace(/^[/~]+/, "");
        const targetPath = path.resolve(this.rootDir, rel);

        // Security check: restrict within applet directory
        if (!targetPath.startsWith(this.rootDir)) {
          return { outputSnippet: `Blocked access outside workspace: ${cleanArg}`, discoveredFacts: [], status: "error" };
        }

        try {
          if (!fs.existsSync(targetPath)) {
            return { outputSnippet: `File not found: ${rel}`, discoveredFacts: [], status: "error" };
          }
          const stat = fs.statSync(targetPath);
          if (stat.isDirectory()) {
            const files = fs.readdirSync(targetPath).slice(0, 20);
            const fact = `Directory ${rel} contains: ${files.join(", ")}`;
            return {
              outputSnippet: fact,
              discoveredFacts: [fact],
              status: "success",
            };
          }

          const raw = fs.readFileSync(targetPath, "utf-8");
          const snippet = raw.slice(0, 800);
          const fact = `Read ${rel} (${raw.length} bytes): ${snippet.slice(0, 160).replace(/\s+/g, " ")}…`;
          return {
            outputSnippet: fact,
            discoveredFacts: [`File ${rel}: ${snippet.slice(0, 140).replace(/\s+/g, " ")}`],
            status: "success",
          };
        } catch (err) {
          return { outputSnippet: `Error reading file: ${(err as Error).message}`, discoveredFacts: [], status: "error" };
        }
      }

      case "system_status": {
        const aspect = cleanArg.toLowerCase();
        if (aspect.includes("model")) {
          const snap = this.smartRouter.getSnapshot();
          const fact = `Router has ${snap.models.length} Google free models. Librarian uses ${this.store.librarianModel}.`;
          return { outputSnippet: fact, discoveredFacts: [fact], status: "success" };
        }
        if (aspect.includes("panel")) {
          const fact = `Library has ${this.store.panels.size} active panels available.`;
          return { outputSnippet: fact, discoveredFacts: [fact], status: "success" };
        }
        const snap = this.memory.getSnapshot();
        const fact = `Memory status: ${snap.tier3ClaimsCount} active claims, ${snap.tier2FoliosCount} folios recorded.`;
        return { outputSnippet: fact, discoveredFacts: [fact], status: "success" };
      }

      case "memory_commit": {
        const parts = cleanArg.split("=");
        const key = (parts[0] || "operator.fact").trim().toLowerCase().replace(/[^a-z0-9_.-]/g, "_");
        const val = (parts.slice(1).join("=") || parts[0]).trim();
        const node = this.memory.commitClaim({
          claimKey: key,
          content: val,
          sourceRef: `adventure_step_${trace.steps.length + 1}`,
        });
        const fact = `Committed claim [${node.claim_key}]: ${node.content}`;
        return {
          outputSnippet: fact,
          discoveredFacts: [fact],
          status: "success",
        };
      }

      default: {
        return {
          outputSnippet: `Executed atomic action on ${panel}`,
          discoveredFacts: [],
          status: "success",
        };
      }
    }
  }

  // =========================================================================
  // Atomic Next-Step Decider (Context < 200 tokens)
  // =========================================================================
  private async decideNextStep(
    userQuery: string,
    trace: WorkingTrace
  ): Promise<{ panel: string; arg: string; reason: string }> {
    const priorStepsText = trace.steps
      .map((s) => `- Step ${s.stepIndex} [${s.panel}]: ${s.outputSnippet.slice(0, 100)}`)
      .join("\n");

    const factsText = trace.distilledFacts.slice(-4).map((f) => `- ${f}`).join("\n");

    const prompt =
      `You are the Library Route Navigator. Select the single next atomic panel for the sequential thought stream.\n` +
      `User Query: "${userQuery}"\n` +
      (priorStepsText ? `Completed Steps:\n${priorStepsText}\n` : "") +
      (factsText ? `Facts Recalled/Found:\n${factsText}\n` : "") +
      `Available Atomic Panels:\n` +
      `- memory_recall (arg: search terms for prior claims or folios)\n` +
      `- file_read (arg: workspace file path or directory)\n` +
      `- system_status (arg: "models" | "panels" | "memory")\n` +
      `- memory_commit (arg: "claim_key=verified fact")\n` +
      `- synthesize_answer (arg: "ready" when sufficient facts exist to answer)\n\n` +
      `Respond with ONLY a single valid JSON object: {"panel": "...", "arg": "...", "reason": "..."}`;

    // Fast call via Free-tier Gemini 3.5 Flash-Lite or fallback
    try {
      const ai = getGeminiClient();
      if (ai) {
        const interaction = await ai.interactions.create({
          model: "gemini-3.5-flash-lite",
          input: prompt,
          system_instruction: "You are an atomic JSON router. Return ONLY valid JSON, no markdown blocks.",
          store: false,
        });
        const text = (interaction.output_text || "").trim();
        const jsonMatch = text.match(/\{[\s\S]*\}/);
        if (jsonMatch) {
          const parsed = JSON.parse(jsonMatch[0]);
          if (parsed && typeof parsed.panel === "string") {
            return {
              panel: parsed.panel,
              arg: String(parsed.arg || ""),
              reason: String(parsed.reason || ""),
            };
          }
        }
      }
    } catch {
      // ignore decider failure and fallback to heuristics
    }

    // Deterministic Heuristics Fallback if no LLM key
    if (trace.steps.length === 0) {
      if (/model|status|gpu|heartbeat|health/i.test(userQuery)) {
        return { panel: "system_status", arg: "models", reason: "Query mentions system status" };
      }
      if (/file|read|code|package|ts|json/i.test(userQuery)) {
        const match = userQuery.match(/([a-zA-Z0-9_\-./]+\.[a-zA-Z0-9]+)/);
        return { panel: "file_read", arg: match ? match[1] : "config/models.json", reason: "Query mentions file" };
      }
      return { panel: "memory_recall", arg: userQuery.slice(0, 60), reason: "Check prior memory first" };
    }

    return { panel: "synthesize_answer", arg: "ready", reason: "Ready to synthesize" };
  }

  // =========================================================================
  // Main Request Pipeline: Single Stream of Thought Run
  // =========================================================================
  async runAdventure(params: {
    userQuery: string;
    persona: "jarvis" | "librarian";
    maxSteps?: number;
    onStep?: (step: WorkingStep) => void;
  }): Promise<{
    final_answer: string;
    trace: WorkingTrace;
    model: string;
    provider: string;
  }> {
    const { userQuery, persona } = params;
    const maxSteps = Math.min(params.maxSteps || 5, 8);

    // 1. Initialize Active Working Memory Trace (Tier 1)
    const trace = this.memory.startTrace(userQuery, persona);

    // 2. Sequential Single Stream of Thought Loop ("Choose Your Own Adventure")
    for (let i = 0; i < maxSteps; i++) {
      const decision = await this.decideNextStep(userQuery, trace);

      if (decision.panel === "synthesize_answer" || decision.panel === "answer") {
        break;
      }

      const t0 = Date.now();
      const actionResult = await this.executeAtomicPanel(decision.panel, decision.arg, trace);
      const durationMs = Date.now() - t0;

      const step = this.memory.appendStep(trace.id, {
        panel: decision.panel,
        action: decision.reason || "atomic_action",
        inputSnippet: decision.arg,
        outputSnippet: actionResult.outputSnippet,
        discoveredFacts: actionResult.discoveredFacts,
        durationMs,
        status: actionResult.status,
      });

      if (typeof params.onStep === "function") {
        try {
          params.onStep(step);
        } catch {}
      }

      // Check if file read or memory recall provided sufficient answer
      if (trace.steps.length >= 2 && actionResult.discoveredFacts.length > 0) {
        // Continue to synthesize
        break;
      }
    }

    this.memory.setTraceStatus(trace.id, "synthesizing");

    // 3. Final Answering Step (Context is Sacred: ~250 tokens total!)
    const verifiedFacts = trace.distilledFacts.length
      ? trace.distilledFacts.map((f) => `- ${f}`).join("\n")
      : trace.steps.map((s) => `- ${s.outputSnippet}`).join("\n") || "No external records needed.";

    const answeringPrompt =
      `User: ${userQuery}\n\n` +
      `Verified Library Findings:\n${verifiedFacts}\n\n` +
      `Give a concise, direct, helpful response based on these verified facts. Do not mention internal tools or JSON.`;

    let finalAnswer = "";
    let modelUsed = "smart-router";
    let providerUsed = "google";

    if (persona === "librarian") {
      const out = await callLibrarianModel(
        this.store,
        "You are The Librarian of The Library. Speak with quiet mastery, intellectual clarity, and deep memory grounding.",
        answeringPrompt
      );
      finalAnswer = out.text || "I have consolidated the relevant findings on the library desk.";
      modelUsed = out.model;
      providerUsed = out.provider;
    } else {
      // Jarvis Concierge
      const ai = getGeminiClient();
      if (ai) {
        try {
          const interaction = await ai.interactions.create({
            model: "gemini-4-hydrogen",
            input: answeringPrompt,
            system_instruction:
              "You are Jarvis, the poised concierge and operational guide of The Library. You answer clearly, warmly, and directly based on verified memory findings.",
            store: false,
          });
          finalAnswer = (interaction.output_text || "").trim();
          modelUsed = "gemini-4-hydrogen";
        } catch {
          // fallback to smart router
        }
      }

      if (!finalAnswer) {
        finalAnswer = `[Jarvis] ${verifiedFacts ? `Based on the library records:\n${verifiedFacts}` : "Acknowledged at the desk."}`;
      }
    }

    // 4. Complete Trace & Write-First Commit to Tier 2 (Episodic Folio)
    const completedTrace = this.memory.finishTrace(trace.id, finalAnswer, modelUsed);

    this.store.recordActivity(
      persona,
      "atomic_adventure",
      { userQuery, steps: completedTrace.steps.length },
      { finalAnswer: finalAnswer.slice(0, 180), model: modelUsed },
      Date.now() - new Date(completedTrace.startedAt).getTime(),
      "success"
    );

    return {
      final_answer: finalAnswer,
      trace: completedTrace,
      model: modelUsed,
      provider: providerUsed,
    };
  }
}

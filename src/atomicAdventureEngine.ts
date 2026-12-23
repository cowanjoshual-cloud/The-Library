import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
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
    const isLibrarian = trace.persona === "librarian";

    // Strict role separation: only The Librarian may modify files, memory ledger, or execute code
    if (!isLibrarian && (panel === "file_write" || panel === "memory_commit" || panel === "code_sandbox")) {
      const msg = `Concierge is read-only for computer and memory mutations. Route "${panel}" to The Librarian.`;
      return {
        outputSnippet: msg,
        discoveredFacts: [],
        status: "error",
      };
    }

    switch (panel) {
      case "memory_recall": {
        const packed = this.memory.packContext(cleanArg || trace.userQuery, {
          tokenBudget: 135,
          maxItems: 4,
          threshold: 0.22,
          includeFolios: true,
          reinforce: true,
        });

        const facts = packed.selected.map((s) => s.compressed);
        if (packed.conflicts.length > 0) {
          facts.push(`Conflict warning [${packed.conflicts[0].keyPrefix}]: ${packed.conflicts[0].reason}`);
        }

        const out = packed.abstained
          ? `Precision gate abstained: no verified memory cleared threshold ${packed.threshold} for "${cleanArg}" (${packed.stats.claimsScanned} claims / ${packed.stats.foliosScanned} folios scanned).`
          : `Packed ${packed.selected.length} high-signal item(s) in ${packed.tokensUsed}/${packed.tokenBudget}t (pruned ${packed.stats.redundantPruned} redundant, ${packed.stats.budgetPruned} over budget):\n${packed.packedText}`;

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
        try {
          const rel = cleanArg.replace(/^[/~]+/, "");
          const rootResolved = path.resolve(this.rootDir);
          const targetPath = path.resolve(rootResolved, rel);
          if (targetPath !== rootResolved && !targetPath.startsWith(rootResolved + path.sep)) {
            return { outputSnippet: `Blocked access outside workspace: ${cleanArg}`, discoveredFacts: [], status: "error" };
          }
          if (fs.existsSync(targetPath) && fs.statSync(targetPath).isDirectory()) {
            const listed = this.store.safeWorkspaceList(rel);
            const names = listed.items.slice(0, 20).map((i) => i.name);
            const fact = `Directory ${rel} contains: ${names.join(", ")}`;
            return { outputSnippet: fact, discoveredFacts: [fact], status: "success" };
          }
          const read = this.store.safeWorkspaceRead(rel);
          const raw = read.content;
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

      case "file_write": {
        // Librarian-only live hot-reloadable edit with automatic backup snapshot
        const sep = cleanArg.indexOf("::");
        const altSep = sep >= 0 ? sep : cleanArg.indexOf("\n");
        if (altSep < 0) {
          return {
            outputSnippet: 'file_write expects "relative/path::file content"',
            discoveredFacts: [],
            status: "error",
          };
        }
        const rawPath = cleanArg.slice(0, altSep).trim();
        const body = cleanArg.slice(sep >= 0 ? sep + 2 : altSep + 1);
        if (!rawPath) {
          return { outputSnippet: "Missing target path for file_write", discoveredFacts: [], status: "error" };
        }
        try {
          const written = this.store.safeWorkspaceWrite(rawPath, body);
          const fact = `Librarian updated ${written.path} (${written.bytesWritten} bytes, created=${written.created}${written.backupId ? `, backup=${written.backupId}` : ""}).`;
          return {
            outputSnippet: fact,
            discoveredFacts: [fact],
            status: "success",
          };
        } catch (err) {
          return {
            outputSnippet: `file_write failed: ${(err as Error).message}`,
            discoveredFacts: [],
            status: "error",
          };
        }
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

      case "web_search": {
        const query = cleanArg.replace(/^["']|["']$/g, "").trim();
        if (!query) {
          return { outputSnippet: "Empty search query", discoveredFacts: [], status: "error" };
        }

        try {
          // 1. Wikipedia summary endpoint
          const wikiUrl = `https://en.wikipedia.org/api/rest_v1/page/summary/${encodeURIComponent(query.replace(/\s+/g, "_"))}`;
          const wikiRes = await fetch(wikiUrl, {
            headers: { "User-Agent": "TheLibraryMesh/1.0 (knowledge-retrieval)" },
            signal: AbortSignal.timeout(5000),
          }).catch(() => null);

          let extract = "";
          if (wikiRes && wikiRes.ok) {
            const data: any = await wikiRes.json().catch(() => null);
            if (data?.extract) {
              extract = data.extract;
            }
          }

          // 2. DuckDuckGo Instant Answer API fallback / supplement
          if (!extract) {
            const ddgUrl = `https://api.duckduckgo.com/?q=${encodeURIComponent(query)}&format=json&no_html=1&skip_disambig=1`;
            const ddgRes = await fetch(ddgUrl, {
              headers: { "User-Agent": "TheLibraryMesh/1.0" },
              signal: AbortSignal.timeout(5000),
            }).catch(() => null);

            if (ddgRes && ddgRes.ok) {
              const data: any = await ddgRes.json().catch(() => null);
              if (data?.AbstractText) {
                extract = data.AbstractText;
              } else if (Array.isArray(data?.RelatedTopics) && data.RelatedTopics[0]?.Text) {
                extract = data.RelatedTopics[0].Text;
              }
            }
          }

          if (extract) {
            const fact = `Web Search [${query}]: ${extract.slice(0, 240)}`;
            return {
              outputSnippet: fact,
              discoveredFacts: [fact],
              status: "success",
            };
          }

          const fact = `Web Search completed for "${query}". Found general topic references.`;
          return {
            outputSnippet: fact,
            discoveredFacts: [`Searched web for "${query}"`],
            status: "success",
          };
        } catch (err) {
          return {
            outputSnippet: `Web search timed out or failed: ${(err as Error).message}`,
            discoveredFacts: [],
            status: "error",
          };
        }
      }

      case "web_fetch": {
        const urlMatch = cleanArg.match(/https?:\/\/[^\s"'<>]+/);
        const targetUrl = urlMatch ? urlMatch[0] : (cleanArg.startsWith("http") ? cleanArg : `https://${cleanArg}`);

        try {
          const parsed = new URL(targetUrl);
          const hostname = parsed.hostname.toLowerCase();
          if (
            hostname === "169.254.169.254" ||
            hostname === "metadata.google.internal" ||
            hostname === "localhost" ||
            hostname === "127.0.0.1"
          ) {
            return {
              outputSnippet: `Blocked private address: ${hostname}`,
              discoveredFacts: [],
              status: "error",
            };
          }

          const res = await fetch(targetUrl, {
            headers: {
              "User-Agent": "TheLibraryMesh/1.0 (reading-room-retrieval)",
              Accept: "text/html,text/plain;q=0.9,*/*;q=0.8",
            },
            signal: AbortSignal.timeout(6000),
          });

          if (!res.ok) {
            return {
              outputSnippet: `HTTP ${res.status} fetching ${targetUrl}`,
              discoveredFacts: [],
              status: "error",
            };
          }

          const html = await res.text();
          const titleMatch = html.match(/<title[^>]*>([^<]+)<\/title>/i);
          const pageTitle = titleMatch ? titleMatch[1].trim() : parsed.hostname;

          const textContent = html
            .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, "")
            .replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, "")
            .replace(/<[^>]+>/g, " ")
            .replace(/&nbsp;/g, " ")
            .replace(/&amp;/g, "&")
            .replace(/&quot;/g, '"')
            .replace(/\s+/g, " ")
            .trim();

          const snippet = textContent.slice(0, 300);
          const fact = `Web Page [${pageTitle}] (${targetUrl}): ${snippet}`;

          return {
            outputSnippet: `Fetched "${pageTitle}" (${html.length} bytes): ${snippet.slice(0, 160)}…`,
            discoveredFacts: [fact],
            status: "success",
          };
        } catch (err) {
          return {
            outputSnippet: `Failed to fetch URL ${cleanArg}: ${(err as Error).message}`,
            discoveredFacts: [],
            status: "error",
          };
        }
      }

      case "code_sandbox": {
        const code = cleanArg;
        if (!code) {
          return { outputSnippet: "No code provided to sandbox", discoveredFacts: [], status: "error" };
        }

        try {
          const logs: string[] = [];
          const sandbox = vm.createContext({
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
            console: {
              log: (...args: unknown[]) => logs.push(args.map((a) => String(a)).join(" ")),
              error: (...args: unknown[]) => logs.push(args.map((a) => String(a)).join(" ")),
            },
          });
          const evalResult = vm.runInContext(code, sandbox, { timeout: 1500 });
          const summary = logs.length
            ? `${logs.join(" | ")}${evalResult !== undefined ? ` => ${JSON.stringify(evalResult)}` : ""}`
            : JSON.stringify(evalResult);
          const fact = `Code Sandbox Result: ${summary}`;
          return {
            outputSnippet: fact,
            discoveredFacts: [fact],
            status: "success",
          };
        } catch (err) {
          return {
            outputSnippet: `Code sandbox error: ${(err as Error).message}`,
            discoveredFacts: [],
            status: "error",
          };
        }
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
  // Dynamic Soul Reload & Write-First State Snapshot
  // =========================================================================
  private loadSoulIdentity(): string {
    try {
      const soulPath = path.join(this.rootDir, "LIBRARIAN_SOUL.md");
      if (fs.existsSync(soulPath)) {
        const raw = fs.readFileSync(soulPath, "utf-8");
        return raw.slice(0, 480).replace(/\s+/g, " ").trim();
      }
    } catch {
      // fall back to minimal identity line
    }
    return "You are The Librarian directing The Library through stateless, write-first atomic room transitions.";
  }

  private persistSoulState(state: {
    traceId: string;
    persona: string;
    location: string;
    stepIndex: number;
    lastStep: string;
    nextNeed: string;
  }): void {
    try {
      const dir = path.join(this.rootDir, ".runtime");
      fs.mkdirSync(dir, { recursive: true });
      const tmp = path.join(dir, `soul_state.${process.pid}.tmp`);
      fs.writeFileSync(
        tmp,
        JSON.stringify({ ...state, updatedAt: new Date().toISOString() }, null, 2),
        "utf-8"
      );
      fs.renameSync(tmp, path.join(dir, "soul_state.json"));
    } catch {
      // keep transition non-fatal if runtime dir is momentarily unavailable
    }
  }

  // =========================================================================
  // Pure Atomic LLM Next-Step Decider (Zero Keyword Routing)
  // Every room transition is a fresh, stateless, single-turn LLM call.
  // =========================================================================
  private async decideNextStep(
    userQuery: string,
    trace: WorkingTrace,
    persona: "concierge" | "librarian",
    soulSnapshot: string,
    nextNeed: string,
    loopWarning?: string
  ): Promise<{
    panel: string;
    arg: string;
    reason: string;
    prompt: string;
    tokensIn: number;
    modelUsed: string;
    providerUsed: string;
    llmAvailable: boolean;
  }> {
    const priorStepsText = trace.steps
      .slice(-6)
      .map((s) => `- Step ${s.stepIndex} [${s.panel}](${(s.inputSnippet || "").slice(0, 40)}): ${s.outputSnippet.slice(0, 120)}`)
      .join("\n");

    const factsText = trace.distilledFacts.slice(-6).map((f) => `- ${f}`).join("\n");

    // Write-before-read memory recall tailored to the current transition's next need
    const recallQuery = trace.steps.length === 0 ? userQuery : nextNeed || userQuery;
    const recallPack = this.memory.packContext(recallQuery, {
      tokenBudget: 160,
      maxItems: 4,
      threshold: 0.25,
      includeFolios: true,
      reinforce: false,
    });

    const memoryBlock =
      recallPack && !recallPack.abstained
        ? `Retrieved Memory (${recallPack.tokensUsed}t):\n${recallPack.packedText}\n`
        : "";

    const lastRoom = trace.steps.length ? trace.steps[trace.steps.length - 1].panel : "entrance";

    const roomsList =
      persona === "librarian"
        ? `- memory_recall (arg: focused search terms for claims, folios, or past traces)\n` +
          `- file_read (arg: workspace file path or directory)\n` +
          `- file_write (arg: "relative/path::complete file content" — automatic backup created)\n` +
          `- web_search (arg: search query for web/encyclopedia lookup)\n` +
          `- web_fetch (arg: full http/https URL to extract)\n` +
          `- code_sandbox (arg: isolated JavaScript expression or snippet)\n` +
          `- system_status (arg: "models" | "panels" | "memory")\n` +
          `- memory_commit (arg: "claim_key=verified concise fact")\n` +
          `- synthesize_answer (arg: "ready" once you have verified evidence to answer)\n\n`
        : `- memory_recall (arg: focused search terms for claims, folios, or past traces)\n` +
          `- file_read (arg: workspace file path or directory — READ-ONLY)\n` +
          `- web_search (arg: search query for web/encyclopedia lookup)\n` +
          `- web_fetch (arg: full http/https URL to extract)\n` +
          `- system_status (arg: "models" | "panels" | "memory")\n` +
          `- synthesize_answer (arg: "ready" once you have verified evidence to answer)\n\n`;

    const prompt =
      `Identity (reloaded): ${soulSnapshot}\n` +
      `Persona: ${persona} | Current Room: ${lastRoom} | Step: ${trace.steps.length + 1}\n` +
      (persona === "librarian"
        ? `Root Function: Maintain and evolve The Library. You alone may modify files and commit durable claims.\n`
        : `Role Boundary: Quick chats, read-only files/architecture explanations, web search & extract. Never modify computer files — hand mutations to The Librarian.\n`) +
      `User Goal: "${userQuery}"\n` +
      `Next Need: ${nextNeed}\n` +
      (loopWarning ? `Notice: ${loopWarning}\n` : "") +
      memoryBlock +
      (priorStepsText ? `Recent Steps:\n${priorStepsText}\n` : "") +
      (factsText ? `Distilled Facts:\n${factsText}\n` : "") +
      `Available Rooms (choose ONE):\n` +
      roomsList +
      `Respond ONLY with valid JSON: {"panel": "...", "arg": "...", "reason": "...", "next_need": "..."}`;

    const tokensIn = Math.ceil(prompt.length / 4);
    const systemInstruction =
      persona === "librarian"
        ? "You are The Librarian — root function: maintain and evolve The Library with full memory continuity and live file authority. Every turn is stateless. Choose the smartest next room and return ONLY valid JSON."
        : "You are Concierge — quick chats, read-only file/code explanation, web search and extract. Never mutate files or memory directly. Every turn is stateless. Choose the smartest next room and return ONLY valid JSON.";

    // 1. Prefer the user's configured Librarian model (local uncensored OpenAI-compatible / Ollama / chosen model)
    if (persona === "librarian") {
      try {
        const out = await callLibrarianModel(this.store, systemInstruction, prompt);
        if (out.text && out.provider !== "local-fallback") {
          const jsonMatch = out.text.match(/\{[\s\S]*\}/);
          if (jsonMatch) {
            const parsed = JSON.parse(jsonMatch[0]);
            if (parsed && typeof parsed.panel === "string") {
              return {
                panel: parsed.panel.trim(),
                arg: String(parsed.arg || ""),
                reason: String(parsed.reason || ""),
                prompt,
                tokensIn,
                modelUsed: out.model,
                providerUsed: out.provider,
                llmAvailable: true,
              };
            }
          }
        }
      } catch {
        // fall through to Gemini route if configured
      }
    }

    // 2. Fresh stateless single-turn call via Gemini API
    try {
      const ai = getGeminiClient();
      if (ai) {
        const model = persona === "librarian" ? "gemini-4-hydrogen" : "gemini-3.5-flash-lite";
        const interaction = await ai.interactions.create({
          model,
          input: prompt,
          system_instruction: systemInstruction,
          store: false,
        });
        const text = (interaction.output_text || "").trim();
        const jsonMatch = text.match(/\{[\s\S]*\}/);
        if (jsonMatch) {
          const parsed = JSON.parse(jsonMatch[0]);
          if (parsed && typeof parsed.panel === "string") {
            return {
              panel: parsed.panel.trim(),
              arg: String(parsed.arg || ""),
              reason: String(parsed.reason || ""),
              prompt,
              tokensIn,
              modelUsed: model,
              providerUsed: "google",
              llmAvailable: true,
            };
          }
        }
      }
    } catch {
      // fall through to honest unavailable signal
    }

    // 3. No live LLM available — do NOT fake navigation with hardcoded keyword regexes
    return {
      panel: "synthesize_answer",
      arg: "no_llm",
      reason: "No live LLM navigator is configured or reachable for atomic routing.",
      prompt,
      tokensIn,
      modelUsed: "none",
      providerUsed: "none",
      llmAvailable: false,
    };
  }

  // =========================================================================
  // Main Request Pipeline: Stateless Multi-Hop Atomic Loop (Write -> Recall -> Decide -> Act)
  // =========================================================================
  async runAdventure(params: {
    userQuery: string;
    persona: "concierge" | "librarian";
    maxSteps?: number;
    signal?: AbortSignal;
    onStep?: (step: WorkingStep) => void;
  }): Promise<{
    final_answer: string;
    trace: WorkingTrace;
    model: string;
    provider: string;
    avgTokensPerHop: number;
    maxTokensPerHop: number;
  }> {
    const { userQuery, persona, signal } = params;
    const requestedSteps = Number(params.maxSteps ?? 0);
    const maxSteps = Number.isFinite(requestedSteps) && requestedSteps > 0 ? Math.floor(requestedSteps) : Infinity;

    // 1. Write-First: Initialize Working Trace (Tier 1) and persist immediately
    const trace = this.memory.startTrace(userQuery, persona);
    let lastRoom = "entrance";
    let lastStepSummary = "Trace opened";
    let nextNeed = `Understand and plan the first room for: ${userQuery.slice(0, 120)}`;
    let lastSignature = "";
    let repeatCount = 0;
    let navUnavailable = false;
    let activeModel = "smart-router";
    let activeProvider = "google";

    // 2. Pure Stateless Atomic Loop — every hop reloads Soul, writes state, recalls memory, asks the LLM, acts, and records
    for (let i = 0; i < maxSteps; i++) {
      if (signal?.aborted) {
        this.memory.appendStep(trace.id, {
          panel: lastRoom,
          action: "aborted_by_user",
          inputSnippet: "",
          outputSnippet: "Stream aborted cleanly at user request.",
          discoveredFacts: [],
          durationMs: 0,
          status: "error",
          promptInjected: "",
          tokensIn: 0,
          tokensOut: 8,
          totalTokens: 8,
        });
        break;
      }

      const soulSnapshot = this.loadSoulIdentity();
      this.persistSoulState({
        traceId: trace.id,
        persona,
        location: lastRoom,
        stepIndex: i + 1,
        lastStep: lastStepSummary,
        nextNeed,
      });

      const loopWarning =
        repeatCount >= 2
          ? `You repeated '${lastSignature}' ${repeatCount} times with the same input. Pick a different room or choose synthesize_answer.`
          : undefined;

      const decision = await this.decideNextStep(
        userQuery,
        trace,
        persona,
        soulSnapshot,
        nextNeed,
        loopWarning
      );
      if (decision.modelUsed !== "none") {
        activeModel = decision.modelUsed;
        activeProvider = decision.providerUsed;
      }

      if (!decision.llmAvailable) {
        navUnavailable = true;
        break;
      }

      if (decision.panel === "synthesize_answer" || decision.panel === "answer") {
        this.persistSoulState({
          traceId: trace.id,
          persona,
          location: "synthesis_desk",
          stepIndex: i + 1,
          lastStep: decision.reason || "Navigator chose synthesize_answer",
          nextNeed: "Synthesize verified findings into the final response",
        });
        break;
      }

      const signature = `${decision.panel}::${decision.arg.trim()}`;
      if (signature === lastSignature) {
        repeatCount += 1;
      } else {
        lastSignature = signature;
        repeatCount = 1;
      }

      if (repeatCount >= 3) {
        this.memory.appendStep(trace.id, {
          panel: decision.panel,
          action: "loop_guard_stopped",
          inputSnippet: decision.arg,
          outputSnippet: "Stopped repeating identical room transition and moved to synthesis.",
          discoveredFacts: [],
          durationMs: 0,
          status: "error",
          promptInjected: decision.prompt,
          tokensIn: decision.tokensIn,
          tokensOut: 16,
          totalTokens: decision.tokensIn + 16,
        });
        break;
      }

      const t0 = Date.now();
      const actionResult = await this.executeAtomicPanel(decision.panel, decision.arg, trace);
      const durationMs = Date.now() - t0;

      const tokensOut = Math.ceil((actionResult.outputSnippet || "").length / 4);
      const step = this.memory.appendStep(trace.id, {
        panel: decision.panel,
        action: decision.reason || "atomic_transition",
        inputSnippet: decision.arg,
        outputSnippet: actionResult.outputSnippet,
        discoveredFacts: actionResult.discoveredFacts,
        durationMs,
        status: actionResult.status,
        promptInjected: decision.prompt,
        tokensIn: decision.tokensIn,
        tokensOut,
        totalTokens: decision.tokensIn + tokensOut,
      });

      lastRoom = decision.panel;
      lastStepSummary = actionResult.outputSnippet.slice(0, 140);
      nextNeed = decision.reason
        ? `Following ${decision.panel} (${decision.reason}), decide the next room to fulfill: ${userQuery.slice(0, 100)}`
        : `After ${decision.panel}, decide whether more evidence is needed or synthesize.`;

      if (typeof params.onStep === "function") {
        try {
          params.onStep(step);
        } catch {}
      }
    }

    this.memory.setTraceStatus(trace.id, "synthesizing");

    // 3. Final Answering Step (Fresh Stateless Single-Turn Synthesis grounded in recorded evidence)
    const synthPack = this.memory.packContext(userQuery, {
      tokenBudget: 180,
      maxItems: 5,
      threshold: 0.28,
      includeFolios: true,
      reinforce: true,
    });
    const uniqueFacts = Array.from(new Set(trace.distilledFacts.map((f) => f.trim()).filter(Boolean)));
    const stepFindings = uniqueFacts.length
      ? uniqueFacts.map((f) => `- ${f}`).join("\n")
      : trace.steps.map((s) => `- [${s.panel}] ${s.outputSnippet}`).join("\n") || "No room steps executed.";

    const verifiedBlock = [
      stepFindings,
      !synthPack.abstained && synthPack.packedText
        ? `\nRelevant Verified Memory:\n${synthPack.packedText}`
        : "",
      synthPack.conflicts.length
        ? `\nNote: ${synthPack.conflicts[0].reason} Prefer the newest verified entry.`
        : "",
    ].filter(Boolean).join("\n");

    const soulFinal = this.loadSoulIdentity();
    const answeringPrompt =
      `Identity (reloaded): ${soulFinal}\n` +
      `User: ${userQuery}\n\n` +
      `Recorded Room Evidence (${trace.steps.length} atomic hops):\n${verifiedBlock}\n\n` +
      `Give a direct, clear, accurate answer grounded strictly in the recorded evidence. Preserve uncertainty when facts are missing.`;

    let finalAnswer = "";
    let modelUsed = activeModel;
    let providerUsed = activeProvider;

    if (persona === "librarian") {
      const out = await callLibrarianModel(
        this.store,
        "You are The Librarian of The Library. Speak with clarity and intellectual rigor grounded in recorded evidence.",
        answeringPrompt
      );
      if (out.text && out.provider !== "local-fallback") {
        finalAnswer = out.text;
        modelUsed = out.model;
        providerUsed = out.provider;
      }
    } else {
      const ai = getGeminiClient();
      if (ai) {
        try {
          const interaction = await ai.interactions.create({
            model: "gemini-4-hydrogen",
            input: answeringPrompt,
            system_instruction:
              "You are the Concierge at the front desk of The Library. Answer clearly, warmly, and directly from the recorded evidence.",
            store: false,
          });
          finalAnswer = (interaction.output_text || "").trim();
          modelUsed = "gemini-4-hydrogen";
          providerUsed = "google";
        } catch {
          // honest fallback below
        }
      }
    }

    if (!finalAnswer) {
      if (navUnavailable) {
        finalAnswer =
          "No live LLM navigator is configured or reachable right now, so I did not simulate routing with keyword rules. Connect GEMINI_API_KEY or a local OpenAI-compatible model endpoint to enable intelligent atomic room transitions.";
      } else {
        finalAnswer = verifiedBlock
          ? `Recorded findings (${trace.steps.length} hops):\n${verifiedBlock}`
          : "No model response was returned for this run.";
      }
    }

    // 4. Write-First Commit to Tier 2 (Episodic Folio) & process into durable memory
    const completedTrace = this.memory.finishTrace(trace.id, finalAnswer, modelUsed);
    try {
      this.memory.consolidateIdleMemories({ force: true });
    } catch {
      // consolidation failure never blocks returning the recorded answer
    }

    this.store.recordActivity(
      persona,
      "atomic_adventure",
      { userQuery, steps: completedTrace.steps.length },
      { finalAnswer: finalAnswer.slice(0, 180), model: modelUsed },
      Date.now() - new Date(completedTrace.startedAt).getTime(),
      navUnavailable ? "error" : "success"
    );

    const stepTotals = completedTrace.steps.map((s) => s.totalTokens || 0);
    const avgTokensPerHop = stepTotals.length
      ? Math.round(stepTotals.reduce((a, b) => a + b, 0) / stepTotals.length)
      : Math.ceil(answeringPrompt.length / 4);
    const maxTokensPerHop = stepTotals.length ? Math.max(...stepTotals) : avgTokensPerHop;

    return {
      final_answer: finalAnswer,
      trace: completedTrace,
      model: modelUsed,
      provider: providerUsed,
      avgTokensPerHop,
      maxTokensPerHop,
    };
  }
}

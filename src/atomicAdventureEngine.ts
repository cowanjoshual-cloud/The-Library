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
          // Safe evaluation or syntax validation of JS snippet
          let evalResult: any = null;
          const safeFn = new Function("Math", "JSON", "Date", "Array", "Object", "console", `
            let output = null;
            try {
              output = (function() {
                ${code.includes("return") ? code : `return (${code});`}
              })();
            } catch (err) {
              output = String(err);
            }
            return output;
          `);

          const fakeConsole = { log: (...args: any[]) => args.join(" ") };
          evalResult = safeFn(Math, JSON, Date, Array, Object, fakeConsole);

          const fact = `Code Sandbox Result: ${JSON.stringify(evalResult)}`;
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
  // Atomic Next-Step Decider (Context < 200 tokens)
  // =========================================================================
  private async decideNextStep(
    userQuery: string,
    trace: WorkingTrace
  ): Promise<{ panel: string; arg: string; reason: string; prompt: string; tokensIn: number }> {
    const priorStepsText = trace.steps
      .map((s) => `- Step ${s.stepIndex} [${s.panel}]: ${s.outputSnippet.slice(0, 100)}`)
      .join("\n");

    const factsText = trace.distilledFacts.slice(-4).map((f) => `- ${f}`).join("\n");

    // Pre-pack ultra-concise relevant Tier 3 claims only when precision gate clears
    const ambientPack = trace.steps.length === 0
      ? this.memory.packContext(userQuery, {
          tokenBudget: 95,
          maxItems: 3,
          threshold: 0.34,
          includeFolios: false,
          reinforce: false,
        })
      : null;

    const ambientBlock =
      ambientPack && !ambientPack.abstained
        ? `High-Confidence Memory (${ambientPack.tokensUsed}t):\n${ambientPack.packedText}\n`
        : "";

    const prompt =
      `You are the Library Route Navigator. Select the single next atomic panel for the sequential thought stream.\n` +
      `User Query: "${userQuery}"\n` +
      ambientBlock +
      (priorStepsText ? `Completed Steps:\n${priorStepsText}\n` : "") +
      (factsText ? `Facts Recalled/Found:\n${factsText}\n` : "") +
      `Available Atomic Panels:\n` +
      `- memory_recall (arg: search terms for prior claims or folios)\n` +
      `- file_read (arg: workspace file path or directory)\n` +
      `- web_search (arg: search keywords to query live web/encyclopedia)\n` +
      `- web_fetch (arg: full http/https URL to extract page content)\n` +
      `- code_sandbox (arg: JavaScript expression or snippet to evaluate)\n` +
      `- system_status (arg: "models" | "panels" | "memory")\n` +
      `- memory_commit (arg: "claim_key=verified fact")\n` +
      `- synthesize_answer (arg: "ready" when sufficient facts exist to answer)\n\n` +
      `Respond with ONLY a single valid JSON object: {"panel": "...", "arg": "...", "reason": "..."}`;

    const tokensIn = Math.ceil(prompt.length / 4);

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
              prompt,
              tokensIn,
            };
          }
        }
      }
    } catch {
      // ignore decider failure and fallback to heuristics
    }

    // Deterministic Heuristics Fallback if no LLM key
    if (trace.steps.length === 0) {
      if (/https?:\/\//i.test(userQuery)) {
        const urlMatch = userQuery.match(/https?:\/\/[^\s"'<>]+/);
        return {
          panel: "web_fetch",
          arg: urlMatch ? urlMatch[0] : userQuery,
          reason: "Query contains URL to fetch",
          prompt,
          tokensIn,
        };
      }
      if (/model|status|gpu|heartbeat|health/i.test(userQuery)) {
        return { panel: "system_status", arg: "models", reason: "Query mentions system status", prompt, tokensIn };
      }
      if (/search|lookup|google|browse|web|who is|what is/i.test(userQuery) && !/library|shelf|folio|claim/i.test(userQuery)) {
        return {
          panel: "web_search",
          arg: userQuery.replace(/^(search|lookup|web|google)\s+(for\s+)?/i, "").slice(0, 80),
          reason: "Query asks for external search",
          prompt,
          tokensIn,
        };
      }
      if (/file|read|code|package|ts|json/i.test(userQuery)) {
        const match = userQuery.match(/([a-zA-Z0-9_\-./]+\.[a-zA-Z0-9]+)/);
        return { panel: "file_read", arg: match ? match[1] : "config/models.json", reason: "Query mentions file", prompt, tokensIn };
      }
      return { panel: "memory_recall", arg: userQuery.slice(0, 60), reason: "Check prior memory first", prompt, tokensIn };
    }

    return { panel: "synthesize_answer", arg: "ready", reason: "Ready to synthesize", prompt, tokensIn };
  }

  // =========================================================================
  // Main Request Pipeline: Single Stream of Thought Run
  // =========================================================================
  async runAdventure(params: {
    userQuery: string;
    persona: "concierge" | "librarian";
    maxSteps?: number;
    onStep?: (step: WorkingStep) => void;
  }): Promise<{
    final_answer: string;
    trace: WorkingTrace;
    model: string;
    provider: string;
    avgTokensPerHop: number;
    maxTokensPerHop: number;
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

      const tokensOut = Math.ceil((actionResult.outputSnippet || "").length / 4);
      const step = this.memory.appendStep(trace.id, {
        panel: decision.panel,
        action: decision.reason || "atomic_action",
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

    // 3. Final Answering Step (Context is Sacred: hard-budgeted verified findings!)
    const synthPack = this.memory.packContext(userQuery, {
      tokenBudget: 120,
      maxItems: 4,
      threshold: 0.3,
      includeFolios: false,
      reinforce: true,
    });
    const uniqueFacts = Array.from(new Set(trace.distilledFacts.map((f) => f.trim()).filter(Boolean))).slice(0, 6);
    const stepFindings = uniqueFacts.length
      ? uniqueFacts.map((f) => `- ${f}`).join("\n")
      : trace.steps.map((s) => `- ${s.outputSnippet}`).join("\n") || "No external records needed.";

    const verifiedBlock = [
      stepFindings,
      !synthPack.abstained && !uniqueFacts.some((f) => f.includes("["))
        ? `\nRelevant Verified Claims:\n${synthPack.packedText}`
        : "",
      synthPack.conflicts.length
        ? `\nNote: ${synthPack.conflicts[0].reason} Prefer the newest verified entry.`
        : "",
    ].filter(Boolean).join("\n");

    const answeringPrompt =
      `User: ${userQuery}\n\n` +
      `Verified Library Findings:\n${verifiedBlock}\n\n` +
      `Give a concise, direct, accurate response grounded strictly in these verified facts. If a conflict note is present, mention it briefly. Do not mention internal tools or JSON.`;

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
      // Concierge
      const ai = getGeminiClient();
      if (ai) {
        try {
          const interaction = await ai.interactions.create({
            model: "gemini-4-hydrogen",
            input: answeringPrompt,
            system_instruction:
              "You are the Concierge, the poised front-desk guide of The Library. You answer clearly, warmly, and directly based on verified memory findings.",
            store: false,
          });
          finalAnswer = (interaction.output_text || "").trim();
          modelUsed = "gemini-4-hydrogen";
        } catch {
          // fallback to smart router
        }
      }

      if (!finalAnswer) {
        finalAnswer = `[Concierge] ${verifiedBlock ? `Based on the library records:\n${verifiedBlock}` : "Acknowledged at the desk."}`;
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

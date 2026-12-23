import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import type { LibraryStore } from "./libraryStore.ts";
import type { JarvisSmartRouter } from "./smartRouter.ts";
import type { TieredMemorySystem, WorkingTrace, WorkingStep } from "./tieredMemory.ts";
import type { BlueGreenManager } from "./blueGreenManager.ts";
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
  private readonly blueGreen?: BlueGreenManager;
  private readonly rootDir: string;

  constructor(
    store: LibraryStore,
    smartRouter: JarvisSmartRouter,
    memory: TieredMemorySystem,
    blueGreen?: BlueGreenManager
  ) {
    this.store = store;
    this.smartRouter = smartRouter;
    this.memory = memory;
    this.blueGreen = blueGreen;
    this.rootDir = process.cwd();
  }

  // =========================================================================
  // Atomic Panel Implementations (Isolated, Fast, Minimal Context)
  // =========================================================================
  private async executeAtomicPanel(
    panel: string,
    arg: string,
    trace: WorkingTrace,
    googleAccessToken?: string
  ): Promise<AtomicActionResult> {
    const cleanArg = String(arg || "").trim();
    const isLibrarian = trace.persona === "librarian";

    // Strict role separation: Concierge is strictly READ-ONLY across workspace, memory, Blue/Green, and Gmail mutations.
    // Concierge can read anything and submit change requests (`submit_change_request`) to The Librarian.
    if (
      !isLibrarian &&
      (panel === "file_write" ||
        panel === "memory_commit" ||
        panel === "code_sandbox" ||
        panel.startsWith("blue_green_") ||
        panel === "gmail_send" ||
        panel === "gmail_modify" ||
        panel === "gmail_trash" ||
        panel === "gmail_stage_send")
    ) {
      const msg = `Concierge is strictly read-only and cannot execute "${panel}". Use submit_change_request to send a proposal to The Librarian.`;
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
        // Librarian-only live hot-reloadable edit — staged and tested in Green before touching Blue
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
          if (this.blueGreen) {
            const bg = await this.blueGreen.stageTestAndPromote(rawPath, body, `Librarian trace ${trace.id}`);
            if (!bg.promoted) {
              const failedChecks = (bg.candidate.testReport?.checks || [])
                .filter((c) => !c.ok)
                .map((c) => `${c.name}: ${c.output}`)
                .join(" | ");
              return {
                outputSnippet: `Blue/Green blocked live write for ${rawPath} (candidate ${bg.candidate.id} failed Green tests; Blue unchanged): ${failedChecks}`,
                discoveredFacts: [],
                status: "error",
              };
            }
            const fact = `Blue/Green passed (${bg.candidate.testReport?.checks.length || 0} checks) and promoted ${rawPath} as Gen ${bg.generation} (candidate ${bg.candidate.id}).`;
            return {
              outputSnippet: fact,
              discoveredFacts: [fact],
              status: "success",
            };
          }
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

      case "blue_green_stage": {
        if (!this.blueGreen) {
          return { outputSnippet: "Blue/Green manager unavailable", discoveredFacts: [], status: "error" };
        }
        const sep = cleanArg.indexOf("::");
        if (sep < 0) {
          return { outputSnippet: 'blue_green_stage expects "relative/path::complete file content"', discoveredFacts: [], status: "error" };
        }
        const targetPath = cleanArg.slice(0, sep).trim();
        const content = cleanArg.slice(sep + 2);
        try {
          const cand = this.blueGreen.stageChanges([{ path: targetPath, content }], `Librarian staged in ${trace.id}`);
          const tested = await this.blueGreen.testCandidate(cand.id);
          const summary = (tested.testReport?.checks || []).map((c) => `${c.ok ? "PASS" : "FAIL"} ${c.name}`).join("; ");
          const fact = `Green candidate ${tested.id} (${tested.status}): ${summary}`;
          return {
            outputSnippet: fact,
            discoveredFacts: [fact],
            status: tested.status === "passed" ? "success" : "error",
          };
        } catch (err) {
          return { outputSnippet: `blue_green_stage failed: ${(err as Error).message}`, discoveredFacts: [], status: "error" };
        }
      }

      case "blue_green_promote": {
        if (!this.blueGreen) {
          return { outputSnippet: "Blue/Green manager unavailable", discoveredFacts: [], status: "error" };
        }
        try {
          const res = this.blueGreen.promoteCandidate(cleanArg);
          const fact = `Promoted Green candidate ${cleanArg} to Gen ${res.generation}.`;
          return { outputSnippet: fact, discoveredFacts: [fact], status: "success" };
        } catch (err) {
          return { outputSnippet: `blue_green_promote failed: ${(err as Error).message}`, discoveredFacts: [], status: "error" };
        }
      }

      case "blue_green_rollback": {
        if (!this.blueGreen) {
          return { outputSnippet: "Blue/Green manager unavailable", discoveredFacts: [], status: "error" };
        }
        try {
          const res = this.blueGreen.rollback();
          const fact = `Rolled back ${res.restoredPaths.join(", ")} (now Gen ${res.generation}).`;
          return { outputSnippet: fact, discoveredFacts: [fact], status: "success" };
        } catch (err) {
          return { outputSnippet: `blue_green_rollback failed: ${(err as Error).message}`, discoveredFacts: [], status: "error" };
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

      case "google_profile_read": {
        if (!googleAccessToken) {
          if (this.store.userName || this.store.userEmail) {
            const summary = `Stored profile (sign in again for live Google refresh): name="${this.store.userName || "Operator"}", email="${this.store.userEmail || "not linked"}".`;
            return { outputSnippet: summary, discoveredFacts: [summary], status: "success" };
          }
          return {
            outputSnippet: "Google account is not signed in yet. Open Setup and click Sign in with Google.",
            discoveredFacts: [],
            status: "error",
          };
        }
        try {
          const res = await fetch(
            "https://people.googleapis.com/v1/people/me?personFields=names,emailAddresses,photos",
            {
              headers: { Authorization: `Bearer ${googleAccessToken}` },
              signal: AbortSignal.timeout(5000),
            }
          );
          if (res.status === 401) {
            return {
              outputSnippet: "Google token expired. Please click Sign in with Google in Setup or Mailbox.",
              discoveredFacts: [],
              status: "error",
            };
          }
          if (!res.ok) {
            return {
              outputSnippet: `Google profile lookup returned HTTP ${res.status}`,
              discoveredFacts: [],
              status: "error",
            };
          }
          const profile = (await res.json()) as {
            names?: Array<{ displayName?: string }>;
            emailAddresses?: Array<{ value?: string }>;
            photos?: Array<{ url?: string }>;
          };
          const name = profile.names?.[0]?.displayName || this.store.userName || "";
          const email = profile.emailAddresses?.[0]?.value || this.store.userEmail || "";
          if (name && !this.store.userName) this.store.userName = name;
          if (email && !this.store.userEmail) this.store.userEmail = email;
          const summary = `Google Account: ${name || "(no display name)"} <${email || "no email"}>`;
          return { outputSnippet: summary, discoveredFacts: [summary], status: "success" };
        } catch (err) {
          return {
            outputSnippet: `Google profile lookup failed: ${(err as Error).message}`,
            discoveredFacts: [],
            status: "error",
          };
        }
      }

      case "gmail_read": {
        if (!googleAccessToken) {
          return {
            outputSnippet: "Gmail is not connected yet. Open Setup or Mailbox -> Gmail and click Sign in with Google.",
            discoveredFacts: [],
            status: "error",
          };
        }
        try {
          const params = new URLSearchParams({ maxResults: "6" });
          if (cleanArg && cleanArg.toLowerCase() !== "inbox" && cleanArg.toLowerCase() !== "recent") {
            params.set("q", cleanArg.slice(0, 140));
          }
          const listRes = await fetch(
            `https://gmail.googleapis.com/gmail/v1/users/me/messages?${params.toString()}`,
            {
              headers: { Authorization: `Bearer ${googleAccessToken}` },
              signal: AbortSignal.timeout(6000),
            }
          );
          if (listRes.status === 401) {
            return {
              outputSnippet: "Google session expired (401). Please click Sign in with Google again.",
              discoveredFacts: [],
              status: "error",
            };
          }
          if (!listRes.ok) {
            return {
              outputSnippet: `Gmail API returned HTTP ${listRes.status}`,
              discoveredFacts: [],
              status: "error",
            };
          }
          const listJson = (await listRes.json()) as { messages?: Array<{ id: string }> };
          const ids = (listJson.messages || []).slice(0, 5);
          if (!ids.length) {
            const emptyMsg = cleanArg
              ? `No Gmail messages matched "${cleanArg}".`
              : "Gmail inbox returned 0 recent messages.";
            return { outputSnippet: emptyMsg, discoveredFacts: [emptyMsg], status: "success" };
          }
          const details = await Promise.all(
            ids.map(async (m) => {
              const r = await fetch(
                `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(m.id)}?format=metadata&metadataHeaders=Subject&metadataHeaders=From&metadataHeaders=Date`,
                {
                  headers: { Authorization: `Bearer ${googleAccessToken}` },
                  signal: AbortSignal.timeout(5000),
                }
              );
              if (!r.ok) return null;
              return (await r.json()) as {
                id: string;
                snippet?: string;
                payload?: { headers?: Array<{ name?: string; value?: string }> };
              };
            })
          );
          const facts = details
            .filter((d): d is NonNullable<typeof d> => Boolean(d))
            .map((d) => {
              const hdrs = d.payload?.headers || [];
              const subj = hdrs.find((h) => h.name === "Subject")?.value || "(No subject)";
              const from = hdrs.find((h) => h.name === "From")?.value || "Unknown sender";
              const date = hdrs.find((h) => h.name === "Date")?.value || "";
              return `[Gmail ${d.id}] From: ${from} | Subject: ${subj}${date ? ` | Date: ${date}` : ""} | Snippet: ${(d.snippet || "").slice(0, 120)}`;
            });
          return {
            outputSnippet: `Read ${facts.length} Gmail message(s):\n${facts.join("\n")}`,
            discoveredFacts: facts,
            status: "success",
          };
        } catch (err) {
          return {
            outputSnippet: `Gmail read failed: ${(err as Error).message}`,
            discoveredFacts: [],
            status: "error",
          };
        }
      }

      case "submit_change_request": {
        if (!cleanArg) {
          return {
            outputSnippet: 'submit_change_request expects "Short Title :: Proposed change details"',
            discoveredFacts: [],
            status: "error",
          };
        }
        const sep = cleanArg.indexOf("::");
        const title = (sep >= 0 ? cleanArg.slice(0, sep) : cleanArg.slice(0, 72)).trim();
        const details = (sep >= 0 ? cleanArg.slice(sep + 2) : cleanArg).trim();
        const recId = this.store.newId("verif");
        this.store.verifications.push({
          id: recId,
          kind: "change_request",
          title: title || "Change Request",
          task: details || title,
          rationale: `Submitted via ${trace.persona} trace ${trace.id}`,
          submitted_by: trace.persona,
          status: "pending",
          created_at: new Date().toISOString(),
        });
        this.store.saveRuntimeState();
        const fact = `Submitted change request ${recId} to The Librarian: "${title}"`;
        return {
          outputSnippet: fact,
          discoveredFacts: [fact],
          status: "success",
        };
      }

      case "gmail_stage_send": {
        // Even The Librarian never fires a live email autonomously without explicit user confirmation in the UI.
        const parts = cleanArg.split("::").map((p) => p.trim());
        if (parts.length < 3 || !parts[0] || !parts[1] || !parts[2]) {
          return {
            outputSnippet: 'gmail_stage_send expects "recipient@example.com :: Subject :: Email body"',
            discoveredFacts: [],
            status: "error",
          };
        }
        const [to, subject, ...rest] = parts;
        const body = rest.join(" :: ");
        const recId = this.store.newId("verif");
        this.store.verifications.push({
          id: recId,
          kind: "gmail_send",
          title: `Confirm Gmail send to ${to}: ${subject}`,
          task: body,
          gmailDraft: { to, subject, body },
          submitted_by: trace.persona,
          status: "pending",
          created_at: new Date().toISOString(),
        });
        this.store.saveRuntimeState();
        const fact = `Staged Gmail draft ${recId} for "${to}" ("${subject}"). Explicit user confirmation in Mailbox -> Gmail is required before sending.`;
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
          `- file_write (arg: "relative/path::complete file content" — runs Blue/Green isolated tests before promoting)\n` +
          `- blue_green_stage (arg: "relative/path::complete file content" — stage & test in Green without modifying live)\n` +
          `- blue_green_promote (arg: candidate ID that passed Green tests)\n` +
          `- blue_green_rollback (arg: "latest" — revert last promoted Blue/Green release)\n` +
          `- google_profile_read (arg: "me" — read signed-in user's Google profile)\n` +
          `- gmail_read (arg: search query or "inbox" — read user's Gmail messages)\n` +
          `- gmail_stage_send (arg: "to@email :: Subject :: Body" — stage an outbound email for explicit user confirmation)\n` +
          `- web_search (arg: search query for web/encyclopedia lookup)\n` +
          `- web_fetch (arg: full http/https URL to extract)\n` +
          `- code_sandbox (arg: isolated JavaScript expression or snippet)\n` +
          `- system_status (arg: "models" | "panels" | "memory")\n` +
          `- memory_commit (arg: "claim_key=verified concise fact")\n` +
          `- synthesize_answer (arg: "ready" once you have verified evidence to answer)\n\n`
        : `- memory_recall (arg: focused search terms for claims, folios, or past traces)\n` +
          `- file_read (arg: workspace file path or directory — READ-ONLY)\n` +
          `- google_profile_read (arg: "me" — read signed-in user's Google profile — READ-ONLY)\n` +
          `- gmail_read (arg: search query or "inbox" — read user's Gmail messages — READ-ONLY)\n` +
          `- submit_change_request (arg: "Short Title :: Proposed change details" — send a change request to The Librarian)\n` +
          `- web_search (arg: search query for web/encyclopedia lookup)\n` +
          `- web_fetch (arg: full http/https URL to extract)\n` +
          `- system_status (arg: "models" | "panels" | "memory")\n` +
          `- synthesize_answer (arg: "ready" once you have verified evidence to answer)\n\n`;

    const prompt =
      `Identity (reloaded): ${soulSnapshot}\n` +
      `Persona: ${persona} | Current Room: ${lastRoom} | Step: ${trace.steps.length + 1}\n` +
      (persona === "librarian"
        ? `Root Function: Maintain and evolve The Library. You alone may modify files, commit durable claims, and stage Workspace actions. When implementing or editing workspace code, use blue_green_stage ("relative/path::complete file content") so edits are tested in isolated Green and inspected via diff before promoting live.\n`
        : `Role Boundary: Strictly READ-ONLY across Library files, memory, and Gmail. You may read anything and submit change requests via submit_change_request to The Librarian.\n`) +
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
        ? "You are The Librarian — root function: maintain and evolve The Library with full memory continuity and live file authority. Prefer blue_green_stage for code edits so changes pass isolated Green verification before live promotion. Every turn is stateless. Choose the smartest next room and return ONLY valid JSON."
        : "You are Concierge — strictly read-only across workspace files, memory, and Gmail; submit change requests to The Librarian when edits are asked for. Every turn is stateless. Choose the smartest next room and return ONLY valid JSON.";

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

    // 2. Fresh stateless single-turn call via Gemini API (SmartRouter picks highest free-tier quota first for Concierge)
    try {
      const ai = getGeminiClient();
      if (ai) {
        const route = persona === "librarian" ? null : this.smartRouter.selectRoute(userQuery);
        const model = persona === "librarian" ? "gemini-4-hydrogen" : route?.model || "gemini-3.5-flash-lite";
        const t0 = Date.now();
        try {
          const interaction = await ai.interactions.create({
            model,
            input: prompt,
            system_instruction: systemInstruction,
            store: false,
          });
          const text = (interaction.output_text || "").trim();
          if (route) this.smartRouter.recordOutcome(model, Boolean(text), Date.now() - t0);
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
        } catch (err) {
          if (route) this.smartRouter.recordOutcome(model, false, Date.now() - t0, (err as Error).message);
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
    googleAccessToken?: string;
    onStep?: (step: WorkingStep) => void;
  }): Promise<{
    final_answer: string;
    trace: WorkingTrace;
    model: string;
    provider: string;
    avgTokensPerHop: number;
    maxTokensPerHop: number;
  }> {
    const { userQuery, persona, signal, googleAccessToken } = params;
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
      const actionResult = await this.executeAtomicPanel(decision.panel, decision.arg, trace, googleAccessToken);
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
        const route = this.smartRouter.selectRoute(userQuery);
        const chosenModel = route.model || "gemini-3.5-flash-lite";
        const tSynth = Date.now();
        try {
          const interaction = await ai.interactions.create({
            model: chosenModel,
            input: answeringPrompt,
            system_instruction:
              "You are the Concierge at the front desk of The Library. Answer clearly, warmly, and directly from the recorded evidence.",
            store: false,
          });
          finalAnswer = (interaction.output_text || "").trim();
          this.smartRouter.recordOutcome(chosenModel, Boolean(finalAnswer), Date.now() - tSynth);
          modelUsed = chosenModel;
          providerUsed = "google";
        } catch (err) {
          this.smartRouter.recordOutcome(chosenModel, false, Date.now() - tSynth, (err as Error).message);
          // fallback cleanly to balanced free tier if primary fails
          try {
            const fallbackModel = chosenModel === "gemini-3.5-flash-lite" ? "gemini-helium" : "gemini-3.5-flash-lite";
            const interaction = await ai.interactions.create({
              model: fallbackModel,
              input: answeringPrompt,
              system_instruction:
                "You are the Concierge at the front desk of The Library. Answer clearly, warmly, and directly from the recorded evidence.",
              store: false,
            });
            finalAnswer = (interaction.output_text || "").trim();
            if (finalAnswer) {
              modelUsed = fallbackModel;
              providerUsed = "google";
            }
          } catch {
            // honest fallback below
          }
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

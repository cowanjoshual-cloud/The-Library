import { GoogleGenAI } from "@google/genai";
import type { DiscoveredLlm, LibraryStore, PanelDef } from "./libraryStore.ts";
import type { JarvisSmartRouter, RouteDecision } from "./smartRouter.ts";

export function validateEndpointUrl(raw: string): URL | null {
  const trimmed = (raw || "").trim();
  if (!trimmed) return null;
  try {
    const u = new URL(trimmed);
    if (u.protocol !== "http:" && u.protocol !== "https:") return null;
    const host = u.hostname.toLowerCase();
    // Block cloud metadata endpoints
    if (
      host === "169.254.169.254" ||
      host === "metadata.google.internal" ||
      host.endsWith(".internal")
    ) {
      return null;
    }
    return u;
  } catch {
    return null;
  }
}

export function getGeminiClient(): GoogleGenAI | null {
  const apiKey = (process.env.GEMINI_API_KEY || "").trim();
  if (!apiKey) return null;
  return new GoogleGenAI({
    apiKey,
    httpOptions: { headers: { "User-Agent": "aistudio-build" } },
  });
}

async function fetchJsonTimeout(url: string, headers: Record<string, string> = {}, timeoutMs = 1800): Promise<unknown | null> {
  try {
    const res = await fetch(url, {
      headers,
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!res.ok) return null;
    return await res.json();
  } catch {
    return null;
  }
}

export async function discoverServedLlms(store: LibraryStore): Promise<{
  models: DiscoveredLlm[];
  endpoints: Array<{ name: string; url: string; reachable: boolean; count: number }>;
}> {
  const models: DiscoveredLlm[] = [];
  const seenIds = new Set<string>();
  const endpoints: Array<{ name: string; url: string; reachable: boolean; count: number }> = [];

  const pushModel = (item: DiscoveredLlm) => {
    const key = `${item.provider}:${item.id}`;
    if (seenIds.has(key)) return;
    seenIds.add(key);
    models.push(item);
  };

  // 1. Probe P920 Unsloth Studio & OpenAI-compatible local ports
  const openAiTargets: Array<{ name: string; rawUrl: string; provider: string }> = [
    { name: "P920 Unsloth Studio", rawUrl: store.p920UnslothUrl, provider: "unsloth-p920" },
  ];
  for (const extra of ["http://127.0.0.1:8888/v1", "http://127.0.0.1:8000/v1", "http://127.0.0.1:1234/v1"]) {
    if (!openAiTargets.some((t) => t.rawUrl.replace(/\/+$/, "") === extra)) {
      openAiTargets.push({ name: `Local OpenAI (${extra})`, rawUrl: extra, provider: "local-openai" });
    }
  }

  let p920FoundUdQ4 = false;
  await Promise.all(
    openAiTargets.map(async (target) => {
      const parsed = validateEndpointUrl(target.rawUrl);
      if (!parsed) {
        endpoints.push({ name: target.name, url: target.rawUrl, reachable: false, count: 0 });
        return;
      }
      const base = parsed.toString().replace(/\/+$/, "");
      const headers: Record<string, string> = {};
      if (store.providerKeys.unsloth_token) {
        headers.Authorization = `Bearer ${store.providerKeys.unsloth_token}`;
      }
      const data = (await fetchJsonTimeout(`${base}/models`, headers, 1400)) as { data?: Array<{ id?: string }> } | null;
      const list = Array.isArray(data?.data) ? data.data : [];
      endpoints.push({ name: target.name, url: base, reachable: Boolean(data), count: list.length });
      for (const m of list) {
        const id = String(m?.id || "").trim();
        if (!id) continue;
        if (/UD-Q4_K_XL/i.test(id)) p920FoundUdQ4 = true;
        pushModel({
          id,
          label: `${id} (${target.name})`,
          provider: target.provider,
          endpoint: base,
          status: "reachable",
          tier: "Local GPU · Served",
          recommendedFor: "librarian",
          details: `Live on ${target.name}`,
        });
      }
    })
  );

  // 2. Always include the canonical P920 Unsloth UD-Q4_K_XL Librarian profile
  if (!p920FoundUdQ4) {
    const p920Reachable = endpoints.find((e) => e.name === "P920 Unsloth Studio")?.reachable ?? false;
    pushModel({
      id: "unsloth/Qwen3.5-35B-A3B-UD-Q4_K_XL",
      label: "Unsloth Qwen 35B UD-Q4_K_XL (P920 Default)",
      provider: "unsloth-p920",
      endpoint: store.p920UnslothUrl,
      status: p920Reachable ? "reachable" : "offline",
      tier: "P920 Unsloth · UD-Q4_K_XL",
      recommendedFor: "librarian",
      details: p920Reachable
        ? `Connected at ${store.p920UnslothUrl}`
        : `Configured for P920 (${store.p920UnslothUrl}) — currently unreachable from this runtime`,
    });
  }

  // 3. Probe Ollama
  const ollamaParsed = validateEndpointUrl(store.ollamaUrl);
  if (ollamaParsed) {
    const obase = ollamaParsed.toString().replace(/\/+$/, "");
    const odata = (await fetchJsonTimeout(`${obase}/api/tags`, {}, 1200)) as { models?: Array<{ name?: string }> } | null;
    const olist = Array.isArray(odata?.models) ? odata.models : [];
    endpoints.push({ name: "Ollama Local", url: obase, reachable: Boolean(odata), count: olist.length });
    for (const m of olist) {
      const id = String(m?.name || "").trim();
      if (!id) continue;
      pushModel({
        id: `ollama:${id}`,
        label: `${id} (Ollama)`,
        provider: "ollama",
        endpoint: `${obase}/v1`,
        status: "reachable",
        tier: "Local Ollama · Served",
        recommendedFor: "librarian",
        details: `Served by Ollama at ${obase}`,
      });
    }
  }

  // 4. Google Gemini Free-Tier Smart Router Pool (Jarvis + optional Librarian fallback)
  const geminiReady = Boolean((process.env.GEMINI_API_KEY || "").trim());
  endpoints.push({
    name: "Google Gemini Free Router",
    url: "https://generativelanguage.googleapis.com",
    reachable: geminiReady,
    count: 3,
  });
  pushModel({
    id: "gemini-3.5-flash-lite",
    label: "Gemini 3.5 Flash-Lite",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Light/Fast (30 RPM / 1500 RPD)",
    recommendedFor: "jarvis",
    details: "Jarvis Smart Router fast tier for lightweight queries & status checks",
  });
  pushModel({
    id: "gemini-4-hydrogen",
    label: "Gemini 4 Hydrogen",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Standard/Tools (15 RPM / 500 RPD)",
    recommendedFor: "both",
    details: "Jarvis Smart Router primary tool-calling & reasoning tier",
  });
  pushModel({
    id: "gemini-4-live",
    label: "Gemini 4 Live",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Voice/Live (15 RPM / 250 RPD)",
    recommendedFor: "jarvis",
    details: "Jarvis Smart Router voice & multimodal concierge tier",
  });

  // 5. Optional Configured Third-Party Providers (OpenRouter, Groq, Cerebras, Mistral, Nous)
  const externalProviders: Array<{
    keyName: string;
    provider: string;
    endpoint: string;
    defaultModel: string;
    label: string;
    tier: string;
  }> = [
    {
      keyName: "openrouter",
      provider: "openrouter",
      endpoint: "https://openrouter.ai/api/v1",
      defaultModel: "openrouter:qwen/qwen3-32b:free",
      label: "OpenRouter :free Pool",
      tier: "Remote :free Tier",
    },
    {
      keyName: "groq",
      provider: "groq",
      endpoint: "https://api.groq.com/openai/v1",
      defaultModel: "groq:llama-3.3-70b-versatile",
      label: "Groq Free Tier",
      tier: "Remote Free Tier",
    },
    {
      keyName: "cerebras",
      provider: "cerebras",
      endpoint: "https://api.cerebras.ai/v1",
      defaultModel: "cerebras:qwen-3-32b",
      label: "Cerebras Free Tier",
      tier: "Remote Free Tier",
    },
    {
      keyName: "mistral",
      provider: "mistral",
      endpoint: "https://api.mistral.ai/v1",
      defaultModel: "mistral:mistral-small-latest",
      label: "Mistral API",
      tier: "Remote Free Tier",
    },
    {
      keyName: "nous",
      provider: "nous",
      endpoint: "https://inference-api.nousresearch.com/v1",
      defaultModel: "nous:Hermes-3-Llama-3.1-70B",
      label: "Nous Portal",
      tier: "Remote API",
    },
  ];

  for (const ext of externalProviders) {
    const hasKey = Boolean(store.providerKeys[ext.keyName]);
    if (hasKey) {
      endpoints.push({ name: ext.label, url: ext.endpoint, reachable: true, count: 1 });
      pushModel({
        id: ext.defaultModel,
        label: ext.label,
        provider: ext.provider,
        endpoint: ext.endpoint,
        status: "configured",
        tier: ext.tier,
        recommendedFor: "librarian",
        details: `API key configured on server`,
      });
    }
  }

  store.discoveredModels = models;
  store.lastChecked = Math.floor(Date.now() / 1000);
  return { models, endpoints };
}

async function callOpenAiCompatible(
  baseUrl: string,
  apiKey: string,
  model: string,
  systemInstruction: string,
  prompt: string,
  timeoutMs = 12_000
): Promise<string> {
  const parsed = validateEndpointUrl(baseUrl);
  if (!parsed) throw new Error(`Invalid endpoint URL: ${baseUrl}`);
  const cleanBase = parsed.toString().replace(/\/+$/, "");
  const endpoint = cleanBase.endsWith("/chat/completions") ? cleanBase : `${cleanBase}/chat/completions`;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (apiKey) headers.Authorization = `Bearer ${apiKey}`;

  const res = await fetch(endpoint, {
    method: "POST",
    headers,
    signal: AbortSignal.timeout(timeoutMs),
    body: JSON.stringify({
      model,
      messages: [
        { role: "system", content: systemInstruction },
        { role: "user", content: prompt },
      ],
      temperature: 0.3,
    }),
  });
  if (!res.ok) {
    const errText = await res.text().catch(() => res.statusText);
    throw new Error(`HTTP ${res.status}: ${errText.slice(0, 180)}`);
  }
  const json = (await res.json()) as {
    choices?: Array<{ message?: { content?: string } }>;
  };
  const content = json.choices?.[0]?.message?.content?.trim();
  if (!content) throw new Error("Empty model response");
  return content;
}

export async function callLibrarianModel(
  store: LibraryStore,
  systemInstruction: string,
  prompt: string
): Promise<{
  text: string;
  model: string;
  provider: string;
  usedFallback: boolean;
  fallbackReason?: string;
}> {
  const selected = (store.librarianModel || "unsloth/Qwen3.5-35B-A3B-UD-Q4_K_XL").trim();

  // Direct Google Gemini choice
  if (selected.startsWith("gemini-")) {
    const ai = getGeminiClient();
    if (ai) {
      const interaction = await ai.interactions.create({
        model: selected,
        input: prompt,
        system_instruction: systemInstruction,
        store: false,
      });
      const out = interaction.output_text?.trim();
      if (out) {
        return { text: out, model: selected, provider: "google", usedFallback: false };
      }
    }
    return {
      text: "",
      model: selected,
      provider: "google",
      usedFallback: true,
      fallbackReason: "Google Gemini API key not available",
    };
  }

  // Provider-prefixed routes
  const providerEndpoints: Record<string, { url: string; key: string }> = {
    "ollama:": { url: `${store.ollamaUrl.replace(/\/+$/, "")}/v1`, key: "ollama" },
    "openrouter:": { url: "https://openrouter.ai/api/v1", key: store.providerKeys.openrouter || "" },
    "groq:": { url: "https://api.groq.com/openai/v1", key: store.providerKeys.groq || "" },
    "cerebras:": { url: "https://api.cerebras.ai/v1", key: store.providerKeys.cerebras || "" },
    "mistral:": { url: "https://api.mistral.ai/v1", key: store.providerKeys.mistral || "" },
    "nous:": { url: "https://inference-api.nousresearch.com/v1", key: store.providerKeys.nous || "" },
  };

  for (const [prefix, cfg] of Object.entries(providerEndpoints)) {
    if (selected.startsWith(prefix)) {
      const rawModel = selected.slice(prefix.length);
      try {
        const text = await callOpenAiCompatible(cfg.url, cfg.key, rawModel, systemInstruction, prompt);
        return { text, model: selected, provider: prefix.slice(0, -1), usedFallback: false };
      } catch (err) {
        const reason = (err as Error).message;
        return await fallbackLibrarianIfAllowed(store, selected, reason, systemInstruction, prompt);
      }
    }
  }

  // Default: P920 Unsloth Studio / OpenAI-compatible (e.g. unsloth/Qwen3.5-35B-A3B-UD-Q4_K_XL)
  if (selected !== "local-librarian") {
    try {
      const text = await callOpenAiCompatible(
        store.p920UnslothUrl,
        store.providerKeys.unsloth_token || "",
        selected,
        systemInstruction,
        prompt,
        3500
      );
      return { text, model: selected, provider: "unsloth-p920", usedFallback: false };
    } catch (err) {
      const reason = `P920 Unsloth (${store.p920UnslothUrl}) unreachable: ${(err as Error).message}`;
      return await fallbackLibrarianIfAllowed(store, selected, reason, systemInstruction, prompt);
    }
  }

  return { text: "", model: "local-librarian", provider: "local", usedFallback: false };
}

async function fallbackLibrarianIfAllowed(
  store: LibraryStore,
  selected: string,
  reason: string,
  systemInstruction: string,
  prompt: string
): Promise<{
  text: string;
  model: string;
  provider: string;
  usedFallback: boolean;
  fallbackReason?: string;
}> {
  if (store.librarianFallbackGemini) {
    const ai = getGeminiClient();
    if (ai) {
      try {
        const interaction = await ai.interactions.create({
          model: "gemini-4-hydrogen",
          input: prompt,
          system_instruction: systemInstruction,
          store: false,
        });
        const out = interaction.output_text?.trim();
        if (out) {
          return {
            text: out,
            model: `${selected} (fallback: gemini-4-hydrogen)`,
            provider: "unsloth-p920->google",
            usedFallback: true,
            fallbackReason: reason,
          };
        }
      } catch {
        // ignore fallback failure
      }
    }
  }
  return {
    text: "",
    model: selected,
    provider: "local",
    usedFallback: true,
    fallbackReason: reason,
  };
}

export interface JarvisToolAction {
  panel: string;
  action: string;
  summary: string;
  pendingVerificationId?: string;
}

export async function runJarvisWithRouter(params: {
  prompt: string;
  voiceMode?: boolean;
  store: LibraryStore;
  router: JarvisSmartRouter;
  systemInstruction: string;
  executeTool: (name: string, args: Record<string, unknown>) => Promise<{ result: unknown; action?: JarvisToolAction }>;
}): Promise<{
  answer: string;
  decision: RouteDecision;
  toolActions: JarvisToolAction[];
  usedFallback: boolean;
}> {
  const { prompt, voiceMode, store, router, systemInstruction, executeTool } = params;
  const ai = getGeminiClient();
  const toolActions: JarvisToolAction[] = [];

  const jarvisTools = [
    {
      type: "function" as const,
      name: "list_panels",
      description: "List all registered Library panels, their IDs, capabilities, and descriptions.",
      parameters: { type: "object", properties: { filter: { type: "string", description: "Optional filter keyword" } } },
    },
    {
      type: "function" as const,
      name: "run_panel",
      description:
        "Push work directly through any Library panel (e.g. search_panel, memory, records, code_runner, file_manager, web_reader, letters, librarian, router, computer_use, gpu, model_selector, voice, terminal, soul, prompt_optimizer).",
      parameters: {
        type: "object",
        properties: {
          panel_id: { type: "string", description: "Target panel ID" },
          payload: { type: "object", description: "Action/payload JSON for the panel" },
        },
        required: ["panel_id"],
      },
    },
    {
      type: "function" as const,
      name: "read_shelf",
      description:
        "Read entries from one of the 9 Library shelves: day-books, dossiers, conversations, mailroom, projects, study, ledger, traces, librarian.",
      parameters: {
        type: "object",
        properties: {
          shelf_id: { type: "string", description: "Shelf ID" },
          query: { type: "string", description: "Optional search query" },
        },
        required: ["shelf_id"],
      },
    },
    {
      type: "function" as const,
      name: "write_memory_claim",
      description: "Save a durable memory note or claim to The Library ledger.",
      parameters: {
        type: "object",
        properties: {
          content: { type: "string", description: "Memory statement to persist" },
          kind: { type: "string", description: "fact, preference, or project_state" },
          claim_key: { type: "string", description: "Short key like user.preference" },
        },
        required: ["content"],
      },
    },
    {
      type: "function" as const,
      name: "send_letter",
      description: "Send a letter into the Magic Mailbox (e.g. to Librarian or user).",
      parameters: {
        type: "object",
        properties: {
          to: { type: "string", description: "Recipient (Librarian or operator name)" },
          subject: { type: "string", description: "Letter subject" },
          body: { type: "string", description: "Letter text" },
        },
        required: ["to", "subject", "body"],
      },
    },
    {
      type: "function" as const,
      name: "propose_library_code_change",
      description:
        "Stage any new panel or Library/panel code modification for mandatory verification by The Librarian. Never skips Librarian review.",
      parameters: {
        type: "object",
        properties: {
          kind: { type: "string", description: "panel_code, new_panel, or library_file" },
          target_id: { type: "string", description: "Panel ID or file path" },
          title: { type: "string", description: "Short change title" },
          rationale: { type: "string", description: "Why this code change helps" },
          code: { type: "string", description: "Full proposed JS/TS code or patch" },
          panel_name: { type: "string", description: "Display name if creating a new panel" },
          panel_description: { type: "string", description: "Description if creating a new panel" },
        },
        required: ["target_id", "rationale", "code"],
      },
    },
    {
      type: "function" as const,
      name: "assign_librarian_task",
      description: "Dispatch a deep research, verification, or folio-authoring job to The Librarian workroom.",
      parameters: {
        type: "object",
        properties: {
          task: { type: "string", description: "Task description for The Librarian" },
        },
        required: ["task"],
      },
    },
    {
      type: "function" as const,
      name: "get_router_status",
      description: "Inspect Jarvis's smart Google free-tier router allowance and model usage.",
      parameters: { type: "object", properties: { detail: { type: "string", description: "Optional level" } } },
    },
  ];

  // Try up to 3 routes from JarvisSmartRouter so quota/429 rotates cleanly across Google free models
  const triedModels: string[] = [];
  let lastDecision = router.selectRoute(prompt, { voiceMode });

  if (ai) {
    for (let attempt = 0; attempt < 3; attempt++) {
      const decision = attempt === 0 ? lastDecision : router.selectRoute(prompt, { voiceMode, excludeModels: triedModels });
      lastDecision = decision;
      triedModels.push(decision.model);

      const t0 = Date.now();
      try {
        // Build turn messages with stateless step replay so all tool steps work cleanly with store: false
        const historyTurns: unknown[] = [];
        for (const msg of store.jarvisConversation.slice(-6)) {
          if (msg.role === "user") {
            historyTurns.push({ type: "user_input", content: [{ type: "text", text: msg.text }] });
          } else if (msg.role === "assistant") {
            historyTurns.push({ type: "model_output", content: [{ type: "text", text: msg.text }] });
          }
        }
        let runningInput: unknown = [
          ...historyTurns,
          { type: "user_input", content: [{ type: "text", text: prompt }] },
        ];

        let interaction = await ai.interactions.create({
          model: decision.model,
          input: runningInput as never,
          system_instruction: systemInstruction,
          tools: jarvisTools,
          store: false,
        });

        for (let stepRound = 0; stepRound < 5; stepRound++) {
          const steps = (interaction.steps ?? []) as Array<{
            type: string;
            id?: string;
            name?: string;
            arguments?: Record<string, unknown>;
          }>;
          const calls = steps.filter((s) => s.type === "function_call");
          if (!calls.length) break;

          const resultSteps = await Promise.all(
            calls.map(async (c) => {
              const out = await executeTool(c.name || "", c.arguments || {});
              if (out.action) toolActions.push(out.action);
              return {
                type: "function_result" as const,
                call_id: c.id || "",
                name: c.name || "",
                result: JSON.stringify(out.result),
              };
            })
          );

          const prevInputArr = Array.isArray(runningInput) ? runningInput : [];
          runningInput = [...prevInputArr, ...steps, ...resultSteps];
          interaction = await ai.interactions.create({
            model: decision.model,
            input: runningInput as never,
            system_instruction: systemInstruction,
            tools: jarvisTools,
            store: false,
          });
        }

        const outText = interaction.output_text?.trim();
        if (outText) {
          router.recordOutcome(decision.model, true, Date.now() - t0);
          return { answer: outText, decision, toolActions, usedFallback: false };
        }
        router.recordOutcome(decision.model, false, Date.now() - t0, "Empty response");
      } catch (err) {
        const msg = (err as Error).message || "Gemini error";
        router.recordOutcome(decision.model, false, Date.now() - t0, msg);
        // Rotate automatically on next loop iteration!
      }
    }
  }

  // Graceful deterministic tool execution when Gemini API key is absent or all Google routes failed
  const low = prompt.toLowerCase();
  let deterministicReply = "";
  if (/\b(code|edit|modify|refactor|patch|create panel|new panel)\b/.test(low)) {
    const out = await executeTool("propose_library_code_change", {
      kind: "panel_code",
      target_id: "router",
      title: `Code request: ${prompt.slice(0, 48)}`,
      rationale: prompt,
      code: `// Staged by Jarvis from request: ${prompt}\nexport function execute(input) {\n  return { origin: "router", status: "success", data: { input } };\n}\n`,
    });
    if (out.action) toolActions.push(out.action);
    deterministicReply =
      "I staged that Library code change for The Librarian's mandatory verification queue before it can go live.";
  } else if (/\b(system|cpu|memory|ram|process|vitals|diagnostics)\b/.test(low)) {
    const out = await executeTool("run_panel", { panel_id: "computer_use", payload: { action: "system_info" } });
    if (out.action) toolActions.push(out.action);
    deterministicReply = `I pushed diagnostics through the System Diagnostics panel: ${out.action?.summary || "completed"}.`;
  } else if (/\b(memory|recall|claims|ledger)\b/.test(low)) {
    const out = await executeTool("run_panel", { panel_id: "memory", payload: { action: "recall", query: prompt } });
    if (out.action) toolActions.push(out.action);
    deterministicReply = `I checked the Memory & Document Library panel: ${out.action?.summary || "memory queried"}.`;
  } else if (/\b(panel|panels|capabilities)\b/.test(low)) {
    const out = await executeTool("list_panels", {});
    if (out.action) toolActions.push(out.action);
    deterministicReply = `The Library currently has ${store.panels.size} panels registered, and I can push work through any of them.`;
  } else if (/\b(router|model|quota|allowance)\b/.test(low)) {
    const out = await executeTool("get_router_status", {});
    if (out.action) toolActions.push(out.action);
    deterministicReply = `Jarvis's smart router selected ${lastDecision.model} (${lastDecision.reason}).`;
  } else {
    const name = store.userName || "friend";
    deterministicReply = `Hello ${name} — Jarvis here (routed to ${lastDecision.model}). I can push tasks through all ${store.panels.size} Library panels, search shelves, or stage code proposals for The Librarian's verification.`;
  }

  return {
    answer: deterministicReply,
    decision: lastDecision,
    toolActions,
    usedFallback: true,
  };
}

export function buildPanelToolsCatalog(panels: Map<string, PanelDef>): string {
  return Array.from(panels.values())
    .map((p) => `- ${p.id} (${p.name}): ${p.description} [caps: ${p.capabilities.join(", ")}]`)
    .join("\n");
}

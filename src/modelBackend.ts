import { GoogleGenAI } from "@google/genai";
import type { DiscoveredLlm, LibraryStore } from "./libraryStore.ts";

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

let cachedAudioAi: GoogleGenAI | null = null;
let cachedAudioKey = "";

export function getGeminiAudioClient(): GoogleGenAI | null {
  const apiKey = (process.env.GEMINI_API_KEY || "").trim();
  if (!apiKey) return null;
  if (!cachedAudioAi || cachedAudioKey !== apiKey) {
    cachedAudioKey = apiKey;
    cachedAudioAi = new GoogleGenAI({
      apiKey,
      apiVersion: "v1beta",
      httpOptions: { headers: { "User-Agent": "aistudio-build" } },
    });
  }
  return cachedAudioAi;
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

  // 1. Actively probe Ollama Local (default port 11434 or configured store.ollamaUrl)
  const ollamaBaseUrl = (store.ollamaUrl && store.ollamaUrl.trim()) ? store.ollamaUrl.trim() : "http://127.0.0.1:11434";
  const ollamaParsed = validateEndpointUrl(ollamaBaseUrl);
  if (ollamaParsed) {
    const obase = ollamaParsed.toString().replace(/\/+$/, "");
    try {
      const res = await fetch(`${obase}/api/tags`, { signal: AbortSignal.timeout(1200) });
      if (res.ok) {
        const data = (await res.json()) as { models?: Array<{ name: string; details?: { parameter_size?: string; family?: string } }> };
        const rawList = Array.isArray(data?.models) ? data.models : [];
        if (rawList.length > 0) {
          endpoints.push({ name: `Ollama Local (${obase})`, url: obase, reachable: true, count: rawList.length });
          for (const m of rawList) {
            pushModel({
              id: `ollama:${m.name}`,
              label: `${m.name} (Ollama)`,
              provider: "ollama",
              endpoint: `${obase}/v1`,
              status: "reachable",
              tier: `Local Ollama · ${m.details?.parameter_size || "Running"}`,
              recommendedFor: "librarian",
              details: `Detected live model running locally via Ollama at ${obase}`,
            });
          }
        } else {
          endpoints.push({ name: `Ollama Local (${obase})`, url: obase, reachable: true, count: 0 });
        }
      } else {
        endpoints.push({ name: `Ollama Local (${obase})`, url: obase, reachable: false, count: 0 });
      }
    } catch {
      endpoints.push({ name: `Ollama Local (${obase})`, url: obase, reachable: false, count: 0 });
    }
  }

  // 2. Actively probe LM Studio Local (default port 1234)
  try {
    const lmRes = await fetch("http://127.0.0.1:1234/v1/models", { signal: AbortSignal.timeout(1200) });
    if (lmRes.ok) {
      const lmData = (await lmRes.json()) as { data?: Array<{ id: string }> };
      const rawList = Array.isArray(lmData?.data) ? lmData.data : [];
      if (rawList.length > 0) {
        endpoints.push({ name: "LM Studio Local (1234)", url: "http://127.0.0.1:1234", reachable: true, count: rawList.length });
        for (const m of rawList) {
          pushModel({
            id: `lmstudio:${m.id}`,
            label: `${m.id} (LM Studio)`,
            provider: "lmstudio",
            endpoint: "http://127.0.0.1:1234/v1",
            status: "reachable",
            tier: "Local LM Studio",
            recommendedFor: "librarian",
            details: "Detected live model running locally via LM Studio",
          });
        }
      }
    }
  } catch {
    // LM Studio not running on port 1234
  }

  // 3. Register custom OpenAI-compatible endpoint profile if configured
  if (store.customModelUrl) {
    const customParsed = validateEndpointUrl(store.customModelUrl);
    if (customParsed) {
      const cbase = customParsed.toString().replace(/\/+$/, "");
      try {
        const cRes = await fetch(`${cbase}/models`, {
          signal: AbortSignal.timeout(1200),
          headers: store.providerKeys.custom_token ? { Authorization: `Bearer ${store.providerKeys.custom_token}` } : {},
        });
        if (cRes.ok) {
          const cData = (await cRes.json()) as { data?: Array<{ id: string }> };
          const rawList = Array.isArray(cData?.data) ? cData.data : [];
          endpoints.push({ name: "Custom API Endpoint", url: cbase, reachable: true, count: rawList.length });
          for (const m of rawList) {
            pushModel({
              id: m.id,
              label: `${m.id} (Custom)`,
              provider: "custom",
              endpoint: cbase,
              status: "reachable",
              tier: "Custom Endpoint",
              recommendedFor: "librarian",
              details: `Discovered model from ${cbase}`,
            });
          }
        } else {
          endpoints.push({ name: "Custom API Endpoint", url: cbase, reachable: false, count: 0 });
        }
      } catch {
        endpoints.push({ name: "Custom API Endpoint", url: cbase, reachable: false, count: 0 });
      }
    }
  }

  // 4. Google Gemini Free-Tier Smart Router Pool (Concierge + optional Librarian fallback)
  const geminiReady = Boolean((process.env.GEMINI_API_KEY || "").trim());
  endpoints.push({
    name: "Google Gemini Free Router",
    url: "https://generativelanguage.googleapis.com",
    reachable: geminiReady,
    count: 4,
  });
  pushModel({
    id: "gemini-3.5-flash-lite",
    label: "Gemini 3.5 Flash-Lite",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Highest Quota (30 RPM / 1500 RPD)",
    recommendedFor: "concierge",
    details: "Concierge default high-quota free-tier model for desk routing & conversation",
  });
  pushModel({
    id: "gemini-helium",
    label: "Gemini Helium",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Balanced Step-Up (15 RPM / 1000 RPD)",
    recommendedFor: "concierge",
    details: "Concierge Smart Router balanced step-up tier",
  });
  pushModel({
    id: "gemini-4-hydrogen",
    label: "Gemini 4 Hydrogen",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Deep Reasoning (15 RPM / 500 RPD)",
    recommendedFor: "librarian",
    details: "Librarian heavy reasoning & tool-calling tier",
  });
  pushModel({
    id: "gemini-4-live",
    label: "Gemini 4 Live",
    provider: "google",
    endpoint: "google-ai-studio",
    status: geminiReady ? "reachable" : "configured",
    tier: "Free Tier · Voice/Live (15 RPM / 250 RPD)",
    recommendedFor: "concierge",
    details: "Concierge Smart Router voice & multimodal front-desk tier",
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
      keyName: "nvidia",
      provider: "nvidia",
      endpoint: "https://integrate.api.nvidia.com/v1",
      defaultModel: "nvidia:meta/llama-3.3-70b-instruct",
      label: "NVIDIA NIM",
      tier: "Free Developer Credits",
    },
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
      keyName: "deepseek",
      provider: "deepseek",
      endpoint: "https://api.deepseek.com/v1",
      defaultModel: "deepseek:deepseek-chat",
      label: "DeepSeek API",
      tier: "Remote API",
    },
    {
      keyName: "huggingface",
      provider: "huggingface",
      endpoint: "https://router.huggingface.co/v1",
      defaultModel: "huggingface:meta-llama/Llama-3.3-70B-Instruct",
      label: "Hugging Face Router",
      tier: "Free Tier Quota",
    },
    {
      keyName: "together",
      provider: "together",
      endpoint: "https://api.together.xyz/v1",
      defaultModel: "together:meta-llama/Llama-3.3-70B-Instruct-Turbo-Free",
      label: "Together AI",
      tier: "Free / Starter Tier",
    },
    {
      keyName: "sambanova",
      provider: "sambanova",
      endpoint: "https://api.sambanova.ai/v1",
      defaultModel: "sambanova:Meta-Llama-3.3-70B-Instruct",
      label: "SambaNova Cloud",
      tier: "Free Developer Tier",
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
  timeoutMs = 5_000 // bounded-wait guard (max 5s per attempt)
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
  const selected = (store.librarianModel || "gemini-4-hydrogen").trim();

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
    "nvidia:": { url: "https://integrate.api.nvidia.com/v1", key: store.providerKeys.nvidia || "" },
    "openrouter:": { url: "https://openrouter.ai/api/v1", key: store.providerKeys.openrouter || "" },
    "groq:": { url: "https://api.groq.com/openai/v1", key: store.providerKeys.groq || "" },
    "cerebras:": { url: "https://api.cerebras.ai/v1", key: store.providerKeys.cerebras || "" },
    "mistral:": { url: "https://api.mistral.ai/v1", key: store.providerKeys.mistral || "" },
    "deepseek:": { url: "https://api.deepseek.com/v1", key: store.providerKeys.deepseek || "" },
    "huggingface:": { url: "https://router.huggingface.co/v1", key: store.providerKeys.huggingface || "" },
    "together:": { url: "https://api.together.xyz/v1", key: store.providerKeys.together || "" },
    "sambanova:": { url: "https://api.sambanova.ai/v1", key: store.providerKeys.sambanova || "" },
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

  // Custom OpenAI-compatible endpoint route if configured
  if (store.customModelUrl && selected !== "local-librarian") {
    try {
      const text = await callOpenAiCompatible(
        store.customModelUrl,
        store.providerKeys.custom_token || "",
        selected,
        systemInstruction,
        prompt,
        3500
      );
      return { text, model: selected, provider: "custom-endpoint", usedFallback: false };
    } catch (err) {
      const reason = `Custom endpoint (${store.customModelUrl}) unreachable: ${(err as Error).message}`;
      return await fallbackLibrarianIfAllowed(store, selected, reason, systemInstruction, prompt);
    }
  }

  return await fallbackLibrarianIfAllowed(
    store,
    selected,
    `No custom endpoint configured for model "${selected}"`,
    systemInstruction,
    prompt
  );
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
            provider: "fallback->google",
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

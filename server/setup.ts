// server/setup.ts — split out of the former monolithic server.ts (2026-12-23).
import http from "node:http";
import { callLibrarianModel, discoverServedLlms, getGeminiAudioClient, getGeminiClient, validateEndpointUrl, type JarvisToolAction } from "../src/modelBackend.ts";
import { DEFAULT_CHAT_MODEL } from "../src/libraryStore.ts";
import { app, smartRouter, store } from "./context.ts";
import { getFirebasePublicConfig } from "./google.ts";
import { redactSecrets } from "../src/redaction.ts";
import { applyProviderKeys, errorMessage, getBodyObject, isPlainObject, safeString, sendJsonError } from "./util.ts";


export function getSetupStatusPayload() {
  const keyStatus: Record<string, boolean> = {};
  for (const [k, v] of Object.entries(store.providerKeys)) {
    keyStatus[k] = Boolean(v && v.trim());
  }
  const geminiConfigured = Boolean((process.env.GEMINI_API_KEY || "").trim());
  const hasExternalOrLocal =
    Boolean(store.customModelUrl) ||
    Boolean(store.ollamaUrl) ||
    Object.values(keyStatus).some(Boolean);
  return {
    setupCompleted: store.setupCompleted,
    userName: store.userName,
    userEmail: store.userEmail,
    googlePhotoUrl: store.googlePhotoUrl,
    customModelUrl: store.customModelUrl,
    ollamaUrl: store.ollamaUrl,
    librarianModel: store.librarianModel,
    conciergeDefaultModel: DEFAULT_CHAT_MODEL,
    librarianFallbackGemini: store.librarianFallbackGemini,
    geminiConfigured,
    conciergeGeminiReady: geminiConfigured,
    librarianGeminiReady: geminiConfigured && (store.librarianModel.startsWith("gemini-") || store.librarianFallbackGemini),
    librarianReady: geminiConfigured || hasExternalOrLocal,
    googleAuthConfigured: Boolean(getFirebasePublicConfig()),
    keyStatus,
    discoveredModels: store.discoveredModels,
    router: smartRouter.getSnapshot(),
  };
}
// Setup & First-Run Onboarding API
app.get("/api/setup/status", (_req, res) => {
  try {
    res.json(getSetupStatusPayload());
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read setup status"));
  }
});

app.post("/api/setup/discover", async (req, res) => {
  try {
    const data = getBodyObject(req);
    if (typeof data.customModelUrl === "string" && data.customModelUrl.trim()) {
      const parsed = validateEndpointUrl(data.customModelUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid custom endpoint URL (must be public/LAN http or https)");
        return;
      }
      store.customModelUrl = parsed.toString().replace(/\/+$/, "");
    }
    if (typeof data.ollamaUrl === "string" && data.ollamaUrl.trim()) {
      const parsed = validateEndpointUrl(data.ollamaUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid Ollama URL");
        return;
      }
      store.ollamaUrl = parsed.toString().replace(/\/+$/, "");
    }
    const rawKeys = getBodyObject(req).keys;
    if (isPlainObject(rawKeys) && ("gemini" in rawKeys || "google" in rawKeys || "GEMINI_API_KEY" in rawKeys)) {
      sendJsonError(res, 400, "Google Gemini API keys must remain in server environment variables, not client requests.");
      return;
    }
    applyProviderKeys(data.keys);
    const scan = await discoverServedLlms(store);
    store.saveRuntimeState();
    res.json({
      ...scan,
      status: getSetupStatusPayload(),
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Model discovery failed"));
  }
});

app.post("/api/setup/verify-gemini", async (_req, res) => {
  const geminiConfigured = Boolean((process.env.GEMINI_API_KEY || "").trim());
  if (!geminiConfigured) {
    res.json({
      configured: false,
      verified: false,
      conciergeReady: false,
      librarianReady: false,
      message: "Server-side GEMINI_API_KEY is not set in the runtime environment.",
    });
    return;
  }
  try {
    const ai = getGeminiClient();
    if (!ai) {
      res.json({
        configured: false,
        verified: false,
        conciergeReady: false,
        librarianReady: false,
        message: "Gemini client unavailable.",
      });
      return;
    }
    const probe = await ai.interactions.create({
      model: DEFAULT_CHAT_MODEL,
      input: "Reply with OK.",
      system_instruction: "Health check. Reply briefly.",
      store: false,
    });
    const verified = Boolean(probe.output_text?.trim());
    res.json({
      configured: true,
      verified,
      conciergeReady: verified,
      librarianReady: verified && (store.librarianModel.startsWith("gemini-") || store.librarianFallbackGemini),
      conciergeModel: DEFAULT_CHAT_MODEL,
      librarianModel: store.librarianModel,
      message: verified
        ? "Server-side Google Gemini API key verified for Concierge and The Librarian."
        : "Gemini key is set, but no text returned from health probe.",
    });
  } catch (err) {
    res.status(502).json({
      configured: true,
      verified: false,
      conciergeReady: false,
      librarianReady: false,
      message: redactSecrets(errorMessage(err, "Gemini API verification failed")),
    });
  }
});

app.post("/api/setup/complete", async (req, res) => {
  try {
    const data = getBodyObject(req);
    const userName = safeString(data.userName).trim();
    if (userName) {
      store.userName = userName;
      // Personalize unread welcome morning letter recipient
      for (const l of store.letters.values()) {
        if (l.from === "Librarian" && (l.to === "Operator" || !l.to)) {
          l.to = userName;
        }
      }
    }
    if (typeof data.userEmail === "string") {
      store.userEmail = data.userEmail.trim().slice(0, 160);
    }
    if (typeof data.googlePhotoUrl === "string") {
      store.googlePhotoUrl = data.googlePhotoUrl.trim().slice(0, 512);
    }
    if (typeof data.customModelUrl === "string" && data.customModelUrl.trim()) {
      const parsed = validateEndpointUrl(data.customModelUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid custom endpoint URL (must be public/LAN http or https)");
        return;
      }
      store.customModelUrl = parsed.toString().replace(/\/+$/, "");
    }
    if (typeof data.ollamaUrl === "string" && data.ollamaUrl.trim()) {
      const parsed = validateEndpointUrl(data.ollamaUrl);
      if (!parsed) {
        sendJsonError(res, 400, "Invalid Ollama URL");
        return;
      }
      store.ollamaUrl = parsed.toString().replace(/\/+$/, "");
    }
    if (typeof data.librarianModel === "string" && data.librarianModel.trim()) {
      store.librarianModel = data.librarianModel.trim();
      store.chatModel = store.librarianModel;
    }
    if (typeof data.librarianFallbackGemini === "boolean") {
      store.librarianFallbackGemini = data.librarianFallbackGemini;
    }
    if (isPlainObject(data.keys) && ("gemini" in data.keys || "google" in data.keys || "GEMINI_API_KEY" in data.keys)) {
      sendJsonError(res, 400, "Google Gemini API keys must remain in server environment variables, not client requests.");
      return;
    }
    applyProviderKeys(data.keys);
    if (Array.isArray(data.enabledRouterModels)) {
      const enabledList = data.enabledRouterModels.filter((x): x is string => typeof x === "string");
      const allow = new Set(enabledList);
      store.enabledRouterModels = enabledList;
      for (const slot of smartRouter.slots) {
        slot.enabled = allow.has(slot.id);
      }
    }

    store.setupCompleted = true;
    if (store.discoveredModels.length === 0) {
      await discoverServedLlms(store);
    }
    store.saveRuntimeState();
    store.recordActivity(
      "soul",
      "setup_completed",
      { user: store.userName || "operator", librarian_model: store.librarianModel },
      { setup_completed: true, concierge_router: "google-free-smart-router" },
      10,
      "success"
    );
    res.json({ ok: true, status: getSetupStatusPayload() });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to complete setup"));
  }
});

// server/chat.ts — split out of the former monolithic server.ts (2026-12-23).
import { callLibrarianModel, discoverServedLlms, getGeminiAudioClient, getGeminiClient, validateEndpointUrl, type JarvisToolAction } from "../src/modelBackend.ts";
import { DEFAULT_CHAT_MODEL } from "../src/libraryStore.ts";
import { handleJarvisRequest, handleLibrarianChat } from "./agent.ts";
import { app, smartRouter, store } from "./context.ts";
import { extractGoogleBearerToken } from "./google.ts";
import { redactSecrets } from "../src/redaction.ts";
import { errorMessage, getBodyObject, safeHttpStatus, safeString, sendJsonError } from "./util.ts";


app.get("/api/models", (_req, res) => {
  try {
    const catalogIds = Object.keys(store.getCatalogSnapshot().models);
    res.json(catalogIds);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load models"));
  }
});

app.get("/api/chat/model", (_req, res) => {
  try {
    const pinned = (process.env.LIBRARY_LIBRARIAN_MODEL || "").trim();
    if (pinned) {
      res.json({ model: pinned, pinned: true });
      return;
    }
    res.json({ model: store.librarianModel });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read active model"));
  }
});

app.post("/api/chat/model", (req, res) => {
  const data = getBodyObject(req);
  if (data.model !== undefined && typeof data.model !== "string") {
    sendJsonError(res, 400, "model must be a string");
    return;
  }
  const model = safeString(data.model, store.librarianModel).trim();
  if (model) {
    store.librarianModel = model;
    store.chatModel = model;
    store.saveRuntimeState();
  }
  res.json({ ok: true, model: store.librarianModel });
});

// Reading Room Chat, Voice & Status endpoints
app.get("/api/concierge/chat", (_req, res) => {
  try {
    res.json({
      history: store.jarvisConversation.slice(-30),
      router: smartRouter.getSnapshot(),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load Concierge history"));
  }
});

app.post("/api/concierge/chat", async (req, res) => {
  try {
    const out = await handleJarvisRequest({ ...getBodyObject(req), who: "concierge" }, extractGoogleBearerToken(req));
    res.json(out);
  } catch (err) {
    const statusCode = safeHttpStatus((err as { statusCode?: unknown }).statusCode, 503);
    sendJsonError(res, statusCode, errorMessage(err, "Concierge request failed"));
  }
});

app.get("/api/librarian/chat", (_req, res) => {
  try {
    res.json({
      model: store.librarianModel,
      customModelUrl: store.customModelUrl,
      history: store.librarianConversation.slice(-30),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load Librarian history"));
  }
});

app.post("/api/librarian/chat", async (req, res) => {
  try {
    const data = getBodyObject(req);
    const out = await handleLibrarianChat(safeString(data.input), extractGoogleBearerToken(req));
    res.json(out);
  } catch (err) {
    const statusCode = safeHttpStatus((err as { statusCode?: unknown }).statusCode, 503);
    sendJsonError(res, statusCode, errorMessage(err, "Librarian request failed"));
  }
});

app.post("/api/chat/clear", (req, res) => {
  try {
    const data = getBodyObject(req);
    const modeParam = safeString(data.mode, "chat").trim().toLowerCase();
    if (modeParam === "chat" || modeParam === "concierge") {
      store.jarvisConversation.length = 0;
    } else if (modeParam === "work" || modeParam === "librarian") {
      store.librarianConversation.length = 0;
    } else if (modeParam === "council") {
      store.councilConversation.length = 0;
    } else if (modeParam === "all") {
      store.jarvisConversation.length = 0;
      store.librarianConversation.length = 0;
      store.councilConversation.length = 0;
    } else {
      sendJsonError(res, 400, "mode must be chat, work, council, or all");
      return;
    }
    store.saveRuntimeState();
    res.json({ ok: true, cleared: modeParam });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to clear chat history"));
  }
});

app.post("/api/concierge/speech", async (req, res) => {
  const data = getBodyObject(req);
  const rawText = safeString(data.text).replace(/```[\s\S]*?```/g, " code block omitted ").trim();
  if (!rawText) {
    sendJsonError(res, 400, "text required");
    return;
  }
  const speechText = rawText.slice(0, 1200);
  const audioAi = getGeminiAudioClient();
  if (!audioAi) {
    res.status(503).json({
      error: "Gemini API key not configured for TTS.",
      fallback: "webspeech",
    });
    return;
  }
  try {
    const interaction = await audioAi.interactions.create({
      model: "gemini-3.8-flash-lite-tts",
      input: speechText,
      response_format: { type: "audio" },
      generation_config: {
        speech_config: [{ language: "en-US", voice: "Kore" }],
      },
    });
    const outObj = interaction as unknown as {
      output_audio?: { data?: string; mime_type?: string };
      outputs?: Array<{ type?: string; data?: string; mime_type?: string }>;
    };
    const audioOutput =
      outObj.output_audio?.data
        ? outObj.output_audio
        : outObj.outputs?.find((o) => o?.type === "audio" && typeof o?.data === "string");
    if (!audioOutput?.data) {
      res.status(503).json({
        error: "Gemini TTS returned no audio stream.",
        fallback: "webspeech",
      });
      return;
    }
    const wavBytes = Buffer.from(audioOutput.data, "base64");
    res.set("Content-Type", audioOutput.mime_type || "audio/wav");
    res.set("Cache-Control", "no-store");
    res.status(200).send(wavBytes);
  } catch (err) {
    res.status(503).json({
      error: redactSecrets(errorMessage(err, "Gemini TTS failed")),
      fallback: "webspeech",
    });
  }
});

app.get("/api/concierge/status", (_req, res) => {
  try {
    const routerSnap = smartRouter.getSnapshot();
    const lastRoute = routerSnap.recentDecisions[0]?.model || DEFAULT_CHAT_MODEL;
    res.json({
      phase: store.phase,
      running: store.running,
      concierge: lastRoute,
      librarian: store.librarianModel,
      setupCompleted: store.setupCompleted,
      userName: store.userName,
      userEmail: store.userEmail,
      queue: store.jobs.filter((j) => j.status === "queued" || j.status === "working").length,
      pendingChangeRequests: store.verifications.filter((v) => v.status === "pending").length,
      jobs: store.jobs.slice(-30),
      letters: store.lettersSummary(),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load room status"));
  }
});


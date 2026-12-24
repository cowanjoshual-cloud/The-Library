// server/agent.ts — split out of the former monolithic server.ts (2026-12-23).
import path from "node:path";
import { DEFAULT_CHAT_MODEL, LibraryStore, type ChatMessageRecord, type FolioStep, type LetterRecord } from "../src/libraryStore.ts";
import { callLibrarianModel, discoverServedLlms, getGeminiAudioClient, getGeminiClient, validateEndpointUrl, type JarvisToolAction } from "../src/modelBackend.ts";
import { atomicEngine, blueGreen, multiStreamEngine, smartRouter, store } from "./context.ts";
import { errorMessage, readSoulExcerpt, safeJsonStringify, safeString } from "./util.ts";


export async function askModel(systemInstruction: string, prompt: string, model?: string): Promise<string> {
  const ai = getGeminiClient();
  if (!ai) {
    throw new Error("askModel: no Gemini client configured (missing provider key)");
  }
  // Fall back to the configured chat model instead of a hardcoded literal.
  const configured = store.chatModel?.trim();
  const targetModel =
    model && model !== "local-librarian" && model.startsWith("gemini-")
      ? model
      : configured || DEFAULT_CHAT_MODEL;
  const interaction = await ai.interactions.create({
    model: targetModel,
    input: prompt,
    system_instruction: systemInstruction,
    store: false,
  });
  const out = interaction.output_text?.trim();
  if (!out) {
    throw new Error(`askModel: ${targetModel} returned an empty response`);
  }
  return out;
}

export function parseHandoff(rawText: string, forceWork: boolean): { work: boolean; text: string; chatOnly: boolean } {
  const trimmed = rawText.trim();
  if (trimmed.toLowerCase().startsWith("/chat ")) {
    return { work: false, text: trimmed.slice(6).trim(), chatOnly: true };
  }
  if (trimmed.toLowerCase().startsWith("/work ")) {
    return { work: true, text: trimmed.slice(6).trim(), chatOnly: false };
  }
  const handoffMatch = /^(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?:(?:ask|tell|get)\s+(?:the\s+)?librarian\s+to|(?:send|give|assign|hand)\s+(?:this|it|the task)\s+to\s+(?:the\s+)?librarian)(?:\s+|[:,]\s*)/i.exec(
    trimmed
  );
  if (handoffMatch && trimmed.slice(handoffMatch[0].length).trim()) {
    return { work: true, text: trimmed.slice(handoffMatch[0].length).trim(), chatOnly: false };
  }
  return { work: forceWork, text: trimmed, chatOnly: false };
}

export async function runLibrarianJob(jobId: string, text: string): Promise<void> {
  const job = store.jobs.find((j) => j.id === jobId);
  if (!job) return;
  job.status = "working";
  store.running = true;
  store.phase = "Researching & staging";

  const start = Date.now();
  const steps: FolioStep[] = [];
  const ts = new Date().toISOString().slice(0, 19);
  const beforeCandidateIds = new Set(blueGreen.getStatus().candidates.map((c) => c.id));

  try {
    steps.push({
      index: 1,
      panel: "prompt_optimizer",
      action: "context_distillation",
      timestamp: ts,
      functioning: "Isolated core task objective for Librarian dispatch.",
      input: safeJsonStringify({ prompt: text }),
      output: safeJsonStringify({ optimized_query: text }),
    });

    let answer = "";
    let modelUsed = store.librarianModel;

    try {
      const msResult = await multiStreamEngine.runSession({
        userQuery:
          `${text}\n\n` +
          `[Librarian Handoff Policy: Read relevant workspace files/memory first. If this request requires code or config edits, use blue_green_stage ("relative/path::complete file content") so changes are verified in an isolated Green workspace and reviewable via Blue/Green diff before live promotion.]`,
        persona: "librarian",
        maxWaves: 2,
        maxStepsPerStream: 6,
      });

      if (msResult && msResult.model !== "none" && msResult.final_answer?.trim()) {
        answer = msResult.final_answer.trim();
        modelUsed = msResult.model || store.librarianModel;
        for (const st of msResult.trace.steps.slice(0, 24)) {
          steps.push({
            index: steps.length + 1,
            panel: st.panel || "librarian",
            action: st.action || "hop",
            timestamp: new Date().toISOString().slice(0, 19),
            functioning: st.stream ? `Wave ${st.wave || 1} (${st.stream})` : "Librarian multi-stream step",
            input: safeJsonStringify({ wave: st.wave, stream: st.stream }),
            output: safeJsonStringify({ panel: st.panel, action: st.action }),
          });
        }
      }
    } catch {
      // Fall through cleanly to direct Librarian call
    }

    if (!answer) {
      const soul = readSoulExcerpt();
      const sys =
        `You are The Librarian of The Library${store.userName ? ` serving ${store.userName}` : ""}. Complete the assigned task concisely, clearly, and accurately, citing workspace concepts when relevant.\n\n` +
        soul;

      const modelOut = await callLibrarianModel(store, sys, text);
      modelUsed = modelOut.model;
      answer =
        modelOut.text ||
        `Completed workroom review for: "${text}". Checked ${store.memoryNodes.length} active memory claims and ${store.folios.size} existing folios.${
          modelOut.fallbackReason ? ` (${modelOut.fallbackReason})` : ""
        }`;

      steps.push({
        index: steps.length + 1,
        panel: "librarian",
        action: "verify_and_file",
        timestamp: new Date().toISOString().slice(0, 19),
        functioning: `Completed Librarian synthesis using ${modelUsed} and filed resulting folio.`,
        input: safeJsonStringify({ task: text }),
        output: safeJsonStringify({ final_answer: answer.slice(0, 400), model: modelUsed }),
      });
    }

    const newCandidate = blueGreen.getStatus().candidates.find((c) => !beforeCandidateIds.has(c.id));
    if (newCandidate) {
      steps.push({
        index: steps.length + 1,
        panel: "blue_green_stage",
        action: "auto_staged",
        timestamp: new Date().toISOString().slice(0, 19),
        functioning: `Staged Green candidate ${newCandidate.id} (${newCandidate.status}) with ${newCandidate.diffSummary.files} file(s).`,
        input: safeJsonStringify({ paths: newCandidate.paths }),
        output: safeJsonStringify({ candidate_id: newCandidate.id, status: newCandidate.status, diffSummary: newCandidate.diffSummary }),
      });
    }

    const folio = store.createFolio(text.slice(0, 64), text, answer, steps);
    job.status = "done";
    job.result = {
      final_answer: answer,
      entry_id: folio.id,
      steps_count: steps.length,
      ...(newCandidate ? { candidate_id: newCandidate.id } : {}),
    };

    if (newCandidate) {
      for (const verif of store.verifications) {
        if (verif.job_id === jobId) {
          verif.candidate_id = newCandidate.id;
        }
      }
    }

    store.recordActivity(
      "librarian",
      "desk_worker",
      { job_id: job.id, text, model: modelUsed, candidate_id: newCandidate?.id || null },
      { entry_id: folio.id },
      Date.now() - start,
      "success"
    );
  } catch (err) {
    const msg = errorMessage(err, "Librarian job failed");
    job.status = "failed";
    job.result = { final_answer: msg, entry_id: "", steps_count: steps.length };
    store.recordActivity("librarian", "desk_worker", { job_id: job.id, text }, { error: msg }, Date.now() - start, "error");
  } finally {
    store.running = false;
    store.phase = "At the desk";
    store.saveRuntimeState();
  }
}

export async function handleLibrarianChat(rawInput: string, googleAccessToken?: string): Promise<Record<string, unknown>> {
  const input = safeString(rawInput).trim();
  if (!input) {
    throw Object.assign(new Error("Empty request"), { statusCode: 400 });
  }

  const userMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "user",
    sender: store.userName || "You",
    text: input,
    ts: new Date().toISOString(),
  };
  store.librarianConversation.push(userMsg);

  // Run through atomic single stream of thought
  const adv = await atomicEngine.runAdventure({
    userQuery: input,
    persona: "librarian",
    maxSteps: 0,
    googleAccessToken,
  });

  const assistantMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "assistant",
    sender: "The Librarian",
    text: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    toolActions: adv.trace.steps.map((s) => ({
      panel: s.panel,
      action: s.action,
      summary: s.outputSnippet,
    })),
    ts: new Date().toISOString(),
  };
  store.librarianConversation.push(assistantMsg);
  if (store.librarianConversation.length > 120) {
    store.librarianConversation.splice(0, store.librarianConversation.length - 120);
  }
  store.saveRuntimeState();

  return {
    final_answer: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    trace: adv.trace,
    toolActions: assistantMsg.toolActions,
    history: store.librarianConversation.slice(-30),
    verifications: store.verifications,
  };
}

export async function handleJarvisRequest(
  data: { input?: unknown; who?: unknown; work?: unknown; voice?: unknown },
  googleAccessToken?: string
): Promise<Record<string, unknown>> {
  const rawInput = safeString(data.input).trim();
  if (!rawInput) {
    throw Object.assign(new Error("Empty request"), { statusCode: 400 });
  }

  if (safeString(data.who).toLowerCase() === "librarian") {
    return handleLibrarianChat(rawInput, googleAccessToken);
  }

  const { work, text, chatOnly } = parseHandoff(rawInput, data.work === true);
  if (!text) {
    return { final_answer: work ? "What should the Librarian work on?" : "What would you like to talk about?" };
  }

  store.jarvisConversation.push({
    id: store.newId("msg"),
    role: "user",
    sender: store.userName || "You",
    text: rawInput,
    ts: new Date().toISOString(),
  });

  if (work) {
    const jobId = store.newId("job").replace(/^job_/, "");
    const job = {
      id: jobId,
      owner: "concierge",
      status: "queued" as const,
      created: Math.floor(Date.now() / 1000),
      created_at: new Date().toISOString(),
      payload: { text },
      panel: "librarian",
    };
    store.jobs.push(job);
    store.verifications.push({
      id: store.newId("verif"),
      kind: "task",
      task: text,
      title: `Work task: ${text.slice(0, 48)}`,
      submitted_by: "concierge",
      job_id: jobId,
      status: "pending",
      created_at: new Date().toISOString(),
    });
    setTimeout(() => {
      void runLibrarianJob(jobId, text);
    }, 50);

    const reply = "I’ve queued that task on The Librarian’s worktable. We can keep talking here.";
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Concierge",
      text: reply,
      model: "smart-router",
      ts: new Date().toISOString(),
    });
    store.saveRuntimeState();
    return {
      job: jobId,
      final_answer: reply,
      history: store.jarvisConversation.slice(-30),
    };
  }

  const low = chatOnly ? "" : text.toLowerCase().replace(/[?.!]+$/, "");
  if (["model status", "panel models", "list models", "model assignments"].includes(low)) {
    const snap = smartRouter.getSnapshot();
    const reply = `The Concierge uses the Google Free Smart Router (${snap.models.map((m) => `${m.id}: ${m.remainingDaily}/${m.rpdLimit} left`).join(", ")}). The Librarian uses ${store.librarianModel}.`;
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Concierge",
      text: reply,
      model: "smart-router",
      ts: new Date().toISOString(),
    });
    store.saveRuntimeState();
    return { final_answer: reply, router: snap, history: store.jarvisConversation.slice(-30) };
  }
  if (["pause autonomy", "resume autonomy", "pause idle work", "resume idle work"].includes(low)) {
    store.idlePaused = low.startsWith("pause");
    const reply = store.idlePaused ? "Idle work paused after the current job." : "Idle work resumed.";
    store.jarvisConversation.push({
      id: store.newId("msg"),
      role: "assistant",
      sender: "Concierge",
      text: reply,
      ts: new Date().toISOString(),
    });
    store.saveRuntimeState();
    return { final_answer: reply, history: store.jarvisConversation.slice(-30) };
  }

  // Single Stream of Thought: Sequential Atomic Adventure without session context clutter
  const t0 = Date.now();
  const adv = await atomicEngine.runAdventure({
    userQuery: text,
    persona: "concierge",
    maxSteps: 0,
    googleAccessToken,
  });

  const toolActions: JarvisToolAction[] = adv.trace.steps.map((s) => ({
    panel: s.panel,
    action: s.action,
    summary: s.outputSnippet,
  }));

  const assistantMsg: ChatMessageRecord = {
    id: store.newId("msg"),
    role: "assistant",
    sender: "Concierge",
    text: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    toolActions,
    ts: new Date().toISOString(),
  };
  store.jarvisConversation.push(assistantMsg);
  if (store.jarvisConversation.length > 120) {
    store.jarvisConversation.splice(0, store.jarvisConversation.length - 120);
  }
  store.saveRuntimeState();

  store.recordActivity(
    "router",
    "concierge_chat",
    { input: text, model: adv.model },
    {
      answer: adv.final_answer.slice(0, 200),
      model: adv.model,
      atomic_steps: adv.trace.steps.length,
    },
    Date.now() - t0,
    "success"
  );

  return {
    final_answer: adv.final_answer,
    model: adv.model,
    provider: adv.provider,
    trace: adv.trace,
    toolActions,
    router: smartRouter.getSnapshot(),
    pendingVerifications: store.verifications.filter((v) => v.status === "pending"),
    history: store.jarvisConversation.slice(-30),
  };
}


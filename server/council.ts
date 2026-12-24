// server/council.ts — split out of the former monolithic server.ts (2026-12-23).
import { callLibrarianModel, discoverServedLlms, getGeminiAudioClient, getGeminiClient, validateEndpointUrl, type JarvisToolAction } from "../src/modelBackend.ts";
import { DEFAULT_CHAT_MODEL } from "../src/libraryStore.ts";
import { askModel } from "./agent.ts";
import { app, smartRouter, store, tieredMemory } from "./context.ts";
import { errorMessage, getBodyObject, safeJsonStringify, safeString, sendJsonError } from "./util.ts";


// Arthurian Round Table Council — sequential clockwise (min 2, max 7 rounds)
// Order starts with The Librarian. Every spoken turn AND every pass + reason is
// permanently recorded in tieredMemory so nothing is ever forgotten.
export const COUNCIL_MIN_ROUNDS = 2;
export const COUNCIL_MAX_ROUNDS = 7;

app.get("/api/council", (_req, res) => {
  try {
    res.json({
      enabled: true,
      members: ["librarian", "archivist", "sentinel", "concierge"],
      seatable: ["librarian", "archivist", "sentinel", "concierge"],
      minRounds: COUNCIL_MIN_ROUNDS,
      maxRounds: COUNCIL_MAX_ROUNDS,
      rounds: `${COUNCIL_MIN_ROUNDS}-${COUNCIL_MAX_ROUNDS}`,
      history: store.councilConversation.slice(-120),
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load Council state"));
  }
});

export function parseCouncilTurn(raw: string, mustSpeak: boolean): { action: "speak" | "pass"; text: string; reason: string } {
  const trimmed = String(raw || "").trim();
  if (!trimmed) return { action: "pass", text: "", reason: "empty response" };

  const jsonMatch = trimmed.match(/\{[\s\S]*\}/);
  if (jsonMatch) {
    try {
      const parsed = JSON.parse(jsonMatch[0]) as { action?: string; text?: string; reason?: string };
      const act = String(parsed.action || "").toLowerCase();
      const body = String(parsed.text || "").trim();
      const reason = String(parsed.reason || "").trim();
      if ((act === "pass" || !body) && !mustSpeak) {
        return { action: "pass", text: "", reason: reason || "nothing critical to add" };
      }
      if (body) {
        return { action: "speak", text: body, reason: reason || "added substantive counsel" };
      }
    } catch {
      // fall through to plain text parsing
    }
  }

  if (/^pass\b/i.test(trimmed) && !mustSpeak) {
    const reason = trimmed.replace(/^pass[:\s—-]*/i, "").trim();
    return { action: "pass", text: "", reason: reason || "nothing critical to add" };
  }

  return { action: "speak", text: trimmed, reason: "direct contribution" };
}

app.post("/api/council/message", async (req, res) => {
  const data = getBodyObject(req);
  const text = (safeString(data.input) || safeString(data.query)).trim();
  if (!text) {
    sendJsonError(res, 400, "Empty request");
    return;
  }
  const t0 = Date.now();
  let aborted = false;
  res.on("close", () => {
    if (!res.writableEnded) {
      aborted = true;
    }
  });

  // Start permanent WorkingTrace in tieredMemory — records EVERY turn, pass, and reason
  const councilTrace = tieredMemory.startTrace(text, "council");
  store.councilConversation.push({
    role: "user",
    sender: "You",
    text,
    traceId: councilTrace.id,
    ts: new Date().toISOString(),
  });
  store.saveRuntimeState();

  res.writeHead(200, {
    "Content-Type": "text/event-stream",
    "Cache-Control": "no-cache",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });

  const send = (ev: string, payload: unknown) => {
    if (aborted || res.writableEnded) return;
    try {
      res.write(`event: ${ev}\ndata: ${safeJsonStringify(payload)}\n\n`);
    } catch {
      aborted = true;
    }
  };

  // Step 0: Ground the Round Table in full Library memory, letters (active + archived), and queue
  const packed = tieredMemory.packContext(text, {
    tokenBudget: 700,
    maxItems: 10,
    threshold: 0.14,
    includeFolios: true,
    reinforce: true,
  });
  const memoryLines = packed.selected.map((m) => `[${m.tier}] ${m.key}: ${m.text.slice(0, 220)}`);
  const qWords = text.toLowerCase().split(/\s+/).filter((w) => w.length > 3);
  const matchingLetters = Array.from(store.letters.values())
    .filter((l) => {
      if (!qWords.length) return true;
      const hay = `${l.subject} ${l.body}`.toLowerCase();
      return qWords.some((w) => hay.includes(w));
    })
    .slice(0, 4);
  const pendingVerifs = store.verifications.filter((v) => v.status === "pending").slice(0, 4);
  const sharedContext = [
    memoryLines.length
      ? `Memory (${memoryLines.length}):\n${memoryLines.join("\n")}`
      : "Memory: no directly matching claims yet.",
    matchingLetters.length
      ? `Letters (${matchingLetters.length}):\n${matchingLetters.map((l) => `[${l.status}] ${l.subject}: ${l.body.slice(0, 140)}`).join("\n")}`
      : "",
    pendingVerifs.length
      ? `Pending queue (${pendingVerifs.length}):\n${pendingVerifs.map((v) => `- ${v.title}`).join("\n")}`
      : "",
  ]
    .filter(Boolean)
    .join("\n\n");

  const sharedActions: JarvisToolAction[] = [
    ...(packed.selected.length
      ? [{ panel: "memory", action: "pack_context", summary: `${packed.selected.length} claims/folios` }]
      : []),
    ...(matchingLetters.length
      ? [{ panel: "mailbox", action: "search", summary: `${matchingLetters.length} letter(s)` }]
      : []),
    ...(pendingVerifs.length
      ? [{ panel: "queue", action: "check", summary: `${pendingVerifs.length} pending` }]
      : []),
  ];

  // Record grounding step permanently in trace
  tieredMemory.appendStep(councilTrace.id, {
    panel: "memory_recall",
    action: "council_grounding",
    inputSnippet: text.slice(0, 120),
    outputSnippet: `${packed.selected.length} memory item(s), ${matchingLetters.length} letter(s), ${pendingVerifs.length} pending`,
    discoveredFacts: memoryLines.slice(0, 6),
    durationMs: Date.now() - t0,
    status: "success",
  });

  // Clockwise seating order — ALWAYS starts with The Librarian
  const seats: Array<{
    key: string;
    sender: string;
    rolePrompt: string;
    useLibrarianRouter?: boolean;
  }> = [
    {
      key: "librarian",
      sender: "The Librarian",
      rolePrompt:
        "Your root function is maintaining and evolving The Library with full memory continuity and live file authority. Focus on evidence, verification, memory integrity, and concrete architecture/code evolution.",
      useLibrarianRouter: true,
    },
    {
      key: "archivist",
      sender: "The Archivist",
      rolePrompt:
        "You guard long-term memory, archived letters, historical traces, and continuity across months. Connect this to what must be remembered, linked, or retrieved from past records.",
    },
    {
      key: "sentinel",
      sender: "The Sentinel",
      rolePrompt:
        "You challenge blind spots, hidden assumptions, edge cases, unintended mutations, and integrity risks—keeping the table brutally honest.",
    },
    {
      key: "concierge",
      sender: "Concierge",
      rolePrompt:
        "You handle quick chats, read-only file/architecture explanation, and web search/extract (never modify computer files—hand mutations to The Librarian). Focus on clarity, routing, and immediate practical next steps.",
    },
  ];

  send("status", {
    stage: "memory_loaded",
    traceId: councilTrace.id,
    members: seats.map((s) => s.sender),
    minRounds: COUNCIL_MIN_ROUNDS,
    maxRounds: COUNCIL_MAX_ROUNDS,
    memoryCount: packed.selected.length,
    letterCount: matchingLetters.length,
    pendingCount: pendingVerifs.length,
  });

  const transcript: Array<{ round: number; sender: string; action: "speak" | "pass"; text: string; reason: string }> = [];
  let spokenTotal = 0;
  let passTotal = 0;
  let roundsRun = 0;
  let unreachableInRound1 = 0;

  try {
    for (let round = 1; round <= COUNCIL_MAX_ROUNDS; round++) {
      if (aborted) break;
      roundsRun = round;
      let spokenThisRound = 0;

      for (let idx = 0; idx < seats.length; idx++) {
        if (aborted) break;
        const seat = seats[idx];
        const mustSpeak = round === 1 && idx === 0;
        const st0 = Date.now();

        send("status", {
          stage: "turn",
          round,
          maxRounds: COUNCIL_MAX_ROUNDS,
          seat: seat.sender,
          traceId: councilTrace.id,
        });

        const runningLog = transcript.length
          ? transcript
              .map((t) =>
                t.action === "speak"
                  ? `R${t.round} ${t.sender}: ${t.text}`
                  : `R${t.round} ${t.sender}: [PASS — ${t.reason}]`
              )
              .join("\n")
          : "(Opening turn — no one has spoken yet.)";

        const systemInstruction =
          `You are ${seat.sender} seated at the Round Table of The Library (Round ${round} of ${COUNCIL_MAX_ROUNDS}).\n` +
          `${seat.rolePrompt}\n` +
          `Ethos: Everything spoken and every pass with its reason is permanently stored in Library memory.\n` +
          (mustSpeak
            ? `You open the table. Speak plainly in 2-4 focused sentences. Respond ONLY with valid JSON: {"action":"speak","text":"...","reason":"why this opens the table"}`
            : `Speak ONLY if you have something genuinely new, important, correcting, or clarifying to add that hasn't already been said. Do not repeat or give filler agreement. If you have nothing critical to add, pass.\nRespond ONLY with valid JSON: {"action":"speak","text":"2-4 plain sentences","reason":"short reason"} OR {"action":"pass","reason":"short reason why you passed"}`);

        const prompt =
          `Question:\n${text}\n\n` +
          `Shared Library context:\n${sharedContext}\n\n` +
          `Table transcript so far:\n${runningLog}`;

        let rawOut = "";
        let usedModel = seat.useLibrarianRouter ? store.librarianModel : store.chatModel || DEFAULT_CHAT_MODEL;
        let failedModel = false;

        try {
          if (seat.useLibrarianRouter) {
            const out = await callLibrarianModel(store, systemInstruction, prompt);
            rawOut = out.text.trim();
            usedModel = out.model;
            if (!rawOut) failedModel = true;
          } else {
            const route = smartRouter.selectRoute(`${seat.sender}: ${text}`);
            usedModel = route.model;
            const rt0 = Date.now();
            try {
              rawOut = (await askModel(systemInstruction, prompt, usedModel)).trim();
              smartRouter.recordOutcome(usedModel, Boolean(rawOut), Date.now() - rt0);
              if (!rawOut) failedModel = true;
            } catch (err) {
              smartRouter.recordOutcome(usedModel, false, Date.now() - rt0, (err as Error).message);
              failedModel = true;
            }
          }
        } catch {
          failedModel = true;
        }

        if (failedModel && !rawOut) {
          if (round === 1) unreachableInRound1++;
          const reason = "no live model reachable";
          passTotal++;
          transcript.push({ round, sender: seat.sender, action: "pass", text: "", reason });
          tieredMemory.appendStep(councilTrace.id, {
            panel: `council_${seat.key}`,
            action: `round_${round}_unreachable`,
            inputSnippet: `R${round} ${seat.sender}`,
            outputSnippet: reason,
            discoveredFacts: [],
            durationMs: Date.now() - st0,
            status: "error",
          });
          const rec = {
            role: "pass" as const,
            sender: seat.sender,
            text: "",
            reason,
            model: usedModel,
            round,
            traceId: councilTrace.id,
            status: "waiting",
            ts: new Date().toISOString(),
          };
          store.councilConversation.push(rec);
          store.saveRuntimeState();
          send("pass", rec);
          continue;
        }

        const decision = parseCouncilTurn(rawOut, mustSpeak);

        if (decision.action === "pass") {
          passTotal++;
          transcript.push({ round, sender: seat.sender, action: "pass", text: "", reason: decision.reason });
          tieredMemory.appendStep(councilTrace.id, {
            panel: `council_${seat.key}`,
            action: `round_${round}_pass`,
            inputSnippet: `R${round} ${seat.sender}`,
            outputSnippet: `PASS — ${decision.reason}`,
            discoveredFacts: [],
            durationMs: Date.now() - st0,
            status: "success",
          });
          const rec = {
            role: "pass" as const,
            sender: seat.sender,
            text: "",
            reason: decision.reason,
            model: usedModel,
            round,
            traceId: councilTrace.id,
            status: "passed",
            ts: new Date().toISOString(),
          };
          store.councilConversation.push(rec);
          store.saveRuntimeState();
          send("pass", rec);
        } else {
          spokenTotal++;
          spokenThisRound++;
          transcript.push({
            round,
            sender: seat.sender,
            action: "speak",
            text: decision.text,
            reason: decision.reason,
          });
          tieredMemory.appendStep(councilTrace.id, {
            panel: `council_${seat.key}`,
            action: `round_${round}_speak`,
            inputSnippet: decision.reason.slice(0, 100),
            outputSnippet: decision.text.slice(0, 320),
            discoveredFacts: [`R${round} ${seat.sender}: ${decision.text.slice(0, 180)}`],
            durationMs: Date.now() - st0,
            status: "success",
          });
          const rec = {
            role: "assistant" as const,
            sender: seat.sender,
            text: decision.text,
            reason: decision.reason,
            model: usedModel,
            round,
            traceId: councilTrace.id,
            toolActions: round === 1 && idx === 0 && sharedActions.length ? sharedActions : undefined,
            status: "aligned",
            ts: new Date().toISOString(),
          };
          store.councilConversation.push(rec);
          store.saveRuntimeState();
          send("reply", rec);
        }
      }

      // Bail early if literally zero models are configured/reachable in Round 1
      if (round === 1 && unreachableInRound1 === seats.length) {
        break;
      }

      // Natural stop: once minimum rounds are satisfied, stop if an entire round added nothing new
      if (round >= COUNCIL_MIN_ROUNDS && spokenThisRound === 0) {
        break;
      }
    }

    // Closing synthesis from The Librarian — always committed to permanent memory
    let finalSummary = "No live Council models were reachable. Check Setup.";
    let synthModel = store.librarianModel;

    if (spokenTotal > 0 && !aborted) {
      send("status", { stage: "synthesizing", round: roundsRun, traceId: councilTrace.id });
      const synthSys =
        "You are The Librarian closing this Council Round Table. In 3-4 plain sentences, synthesize what the table established, any unresolved disagreement or risk, and the concrete next step. State who owns any computer edits (only The Librarian).";
      const fullLog = transcript
        .map((t) =>
          t.action === "speak"
            ? `R${t.round} ${t.sender}: ${t.text}`
            : `R${t.round} ${t.sender}: [PASS — ${t.reason}]`
        )
        .join("\n");
      const synthPrompt = `Question:\n${text}\n\nFull Council transcript (${roundsRun} rounds, ${spokenTotal} spoken, ${passTotal} passed):\n${fullLog}`;
      try {
        const out = await callLibrarianModel(store, synthSys, synthPrompt);
        if (out.text.trim()) {
          finalSummary = out.text.trim();
          synthModel = out.model;
        }
      } catch {
        try {
          const fallback = (await askModel(synthSys, synthPrompt)).trim();
          if (fallback) {
            finalSummary = fallback;
            synthModel = store.chatModel || DEFAULT_CHAT_MODEL;
          }
        } catch {
          // keep default summary when both librarian and fallback synthesis fail
        }
      }

      const synthRec = {
        role: "assistant" as const,
        sender: "The Librarian · Synthesis",
        text: finalSummary,
        model: synthModel,
        round: roundsRun,
        traceId: councilTrace.id,
        toolActions: [
          {
            panel: "memory",
            action: "commit_council_trace",
            summary: `${councilTrace.id} · ${roundsRun}r · ${spokenTotal} spoke · ${passTotal} passed`,
          },
          ...sharedActions,
        ],
        status: "synthesis",
        ts: new Date().toISOString(),
      };
      store.councilConversation.push(synthRec);
      if (store.councilConversation.length > 200) {
        store.councilConversation.splice(0, store.councilConversation.length - 200);
      }
      store.saveRuntimeState();
      send("reply", synthRec);

      try {
        tieredMemory.commitClaim({
          claimKey: `council_${councilTrace.id}`,
          content: `Q: ${text.slice(0, 120)} → ${finalSummary.slice(0, 340)}`,
          kind: "council_decision",
          sourceRef: councilTrace.id,
          entryId: councilTrace.id,
        });
      } catch {
        // ignore persistence error
      }
    } else if (aborted && spokenTotal > 0) {
      finalSummary = `Council stopped after Round ${roundsRun} (${spokenTotal} spoken, ${passTotal} passed). Transcript permanently archived in trace ${councilTrace.id}.`;
    }

    // Always finish the permanent WorkingTrace -> Tier 2 Episodic Folio
    tieredMemory.finishTrace(councilTrace.id, finalSummary, synthModel);

    store.recordActivity(
      "council",
      "round_table",
      {
        input: text,
        trace_id: councilTrace.id,
        memory_hits: packed.selected.length,
        letters: matchingLetters.length,
      },
      {
        rounds: roundsRun,
        spoken: spokenTotal,
        passed: passTotal,
        aborted,
      },
      Date.now() - t0,
      spokenTotal > 0 ? "success" : "error"
    );

    send("done", {
      ok: true,
      traceId: councilTrace.id,
      roundsRun,
      spokenCount: spokenTotal,
      passCount: passTotal,
      aborted,
      memoryCount: packed.selected.length,
    });
  } catch (err) {
    try {
      tieredMemory.setTraceStatus(councilTrace.id, "error");
    } catch {
      // avoid masking original stream error
    }
    send("done", { error: errorMessage(err, "Council session failed"), traceId: councilTrace.id });
  } finally {
    if (!aborted && !res.writableEnded) res.end();
  }
});


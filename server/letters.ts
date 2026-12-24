// server/letters.ts — split out of the former monolithic server.ts (2026-12-23).
import { LibraryStore, type ChatMessageRecord, type FolioStep, type LetterRecord } from "../src/libraryStore.ts";
import { askModel, runLibrarianJob } from "./agent.ts";
import { app, store } from "./context.ts";
import { errorMessage, extractLetterIds, getBodyObject, safeString, sendJsonError } from "./util.ts";

// Concierge -> Librarian Change Requests & Staged Confirmations
app.get("/api/change-requests", (_req, res) => {
  try {
    res.json({ changeRequests: store.verifications.slice().reverse() });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to list change requests"));
  }
});

app.post("/api/change-requests", (req, res) => {
  try {
    const data = getBodyObject(req);
    const title = safeString(data.title).trim();
    const task = safeString(data.task || data.details).trim();
    if (!title && !task) {
      sendJsonError(res, 400, "title or task required");
      return;
    }
    const rec = {
      id: store.newId("verif"),
      kind: "change_request" as const,
      title: title || task.slice(0, 64),
      task: task || title,
      submitted_by: safeString(data.submitted_by, "concierge").trim() || "concierge",
      status: "pending" as const,
      rationale: safeString(data.rationale).trim() || undefined,
      created_at: new Date().toISOString(),
    };
    store.verifications.push(rec);
    store.saveRuntimeState();
    res.status(201).json({ ok: true, changeRequest: rec });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to create change request"));
  }
});

app.post("/api/change-requests/:id/decide", (req, res) => {
  const id = safeString(req.params.id).trim();
  const data = getBodyObject(req);
  const action = safeString(data.action).trim().toLowerCase();
  const rec = store.verifications.find((v) => v.id === id);
  if (!rec) {
    sendJsonError(res, 404, `Change request not found: ${id}`);
    return;
  }
  if (action !== "approve" && action !== "reject") {
    sendJsonError(res, 400, "action must be approve or reject");
    return;
  }
  rec.status = action === "approve" ? "accepted" : "rejected";
  rec.decided_at = new Date().toISOString();
  rec.decided_by = "librarian";
  if (typeof data.reason === "string" && data.reason.trim()) {
    rec.rationale = data.reason.trim();
  }

  let dispatchedJobId: string | undefined;
  if (action === "approve" && (rec.kind === "change_request" || rec.kind === "task")) {
    const jobId = store.newId("job").replace(/^job_/, "");
    store.jobs.push({
      id: jobId,
      owner: "librarian",
      status: "queued",
      created: Math.floor(Date.now() / 1000),
      created_at: new Date().toISOString(),
      payload: { text: rec.task || rec.title || "Approved change request" },
      panel: "librarian",
    });
    rec.job_id = jobId;
    dispatchedJobId = jobId;
    setTimeout(() => {
      void runLibrarianJob(jobId, rec.task || rec.title || "Approved change request");
    }, 40);
  }
  store.saveRuntimeState();
  res.json({ ok: true, changeRequest: rec, jobId: dispatchedJobId });
});

// Mailbox (Letters API)
app.get("/api/letters", (req, res) => {
  try {
    const includeFlag = safeString(req.query.include_archived).toLowerCase();
    const includeArchived = includeFlag === "1" || includeFlag === "true";
    const all = Array.from(store.letters.values()).sort((a, b) =>
      b.created_at.localeCompare(a.created_at)
    );
    const filtered = includeArchived ? all : all.filter((l) => l.status !== "archived");
    res.json({
      letters: filtered,
      count: filtered.length,
      unread: filtered.filter((l) => l.status === "unread").length,
      archive_depth: all.filter((l) => l.status === "archived").length,
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to load letters"));
  }
});

app.post("/api/letters/read", (req, res) => {
  const data = getBodyObject(req);
  const id = (safeString(data.letter_id) || safeString(data.id)).trim();
  if (!id) {
    sendJsonError(res, 400, "letter_id required");
    return;
  }
  const letter = store.letters.get(id);
  if (!letter) {
    sendJsonError(res, 404, `No letter ${id}`);
    return;
  }
  if (letter.status === "unread") letter.status = "read";
  letter.read_at = new Date().toISOString();
  store.saveRuntimeState();
  res.json(letter);
});

app.post("/api/letters/send", async (req, res) => {
  try {
    const data = getBodyObject(req);
    const body = safeString(data.body).trim();
    if (!body) {
      sendJsonError(res, 400, "A letter needs a body.");
      return;
    }
    const sender = (safeString(data.sender) || safeString(data.from)).trim() || "Operator";
    const to = safeString(data.to).trim() || "Librarian";
    const subject = safeString(data.subject).trim() || "Note to the Librarian";
    const threadId = safeString(data.thread_id).trim() || store.newId("thread");
    const replyTo = Array.isArray(data.reply_to)
      ? data.reply_to.filter((x): x is string => typeof x === "string" && x.trim().length > 0)
      : [];

    const letter: LetterRecord = {
      id: store.newId("letter"),
      kind: "letter",
      letter_type: "note",
      thread_id: threadId,
      reply_to: replyTo,
      from: sender,
      to,
      subject,
      body,
      status: "unread",
      created_at: new Date().toISOString(),
      read_at: null,
      replied_by: null,
      deliver_at: null,
      dawn_delivered: true,
      delivered: { desktop: new Date().toISOString(), mesh: { skipped: "local web session" } },
    };
    store.letters.set(letter.id, letter);

    // If addressed to the Librarian, generate an automatic reply in-thread
    if (to === "Librarian") {
      let replyBody = "";
      try {
        replyBody = await askModel(
          "You are the Librarian of The Library. Write a warm, concise reply letter signed as The Librarian.",
          `From: ${sender}\nSubject: ${subject}\n\n${body}`,
          store.chatModel
        );
      } catch {
        replyBody = "";
      }
      if (!replyBody) {
        replyBody = `Thank you for your note ("${subject}").\n\nI have logged it in the mailbox thread and will keep it on the worktable.\n\n— The Librarian`;
      }
      const replyLetter: LetterRecord = {
        id: store.newId("letter"),
        kind: "letter",
        letter_type: "reply",
        thread_id: threadId,
        reply_to: [letter.id],
        from: "Librarian",
        to: sender,
        subject: `Re: ${subject}`,
        body: replyBody,
        status: "unread",
        created_at: new Date(Date.now() + 50).toISOString(),
        read_at: null,
        replied_by: null,
        deliver_at: null,
        dawn_delivered: true,
        delivered: { desktop: new Date().toISOString(), mesh: { skipped: "local web session" } },
      };
      letter.status = "replied";
      letter.replied_by = replyLetter.id;
      store.letters.set(replyLetter.id, replyLetter);
    }

    store.saveRuntimeState();
    res.json(letter);
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to send letter"));
  }
});

// Archive letter(s) and their whole thread permanently (never deletes)
app.post("/api/letters/archive", (req, res) => {
  const ids = extractLetterIds(getBodyObject(req));
  if (!ids.length) {
    sendJsonError(res, 400, "letter_id or letter_ids required");
    return;
  }
  const threads = new Set<string>();
  for (const id of ids) {
    const l = store.letters.get(id);
    if (l?.thread_id) threads.add(l.thread_id);
  }
  const archived: string[] = [];
  for (const l of store.letters.values()) {
    if (ids.includes(l.id) || (l.thread_id && threads.has(l.thread_id))) {
      l.status = "archived";
      archived.push(l.id);
    }
  }
  store.saveRuntimeState();
  store.recordActivity("mailbox", "letters_archived", { ids, archived_count: archived.length }, { never_deleted: true }, 2, "success");
  res.json({ archived, count: archived.length });
});

app.post("/api/letters/restore", (req, res) => {
  const ids = extractLetterIds(getBodyObject(req));
  if (!ids.length) {
    sendJsonError(res, 400, "letter_id or letter_ids required");
    return;
  }
  const threads = new Set<string>();
  for (const id of ids) {
    const l = store.letters.get(id);
    if (l?.thread_id) threads.add(l.thread_id);
  }
  const restored: string[] = [];
  for (const l of store.letters.values()) {
    if ((ids.includes(l.id) || (l.thread_id && threads.has(l.thread_id))) && l.status === "archived") {
      l.status = "read";
      restored.push(l.id);
    }
  }
  store.saveRuntimeState();
  res.json({ restored, count: restored.length });
});

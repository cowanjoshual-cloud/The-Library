// server/google.ts — split out of the former monolithic server.ts (2026-12-23).
import fs from "node:fs";
import path from "node:path";
import express, { type Request, type Response, type NextFunction } from "express";
import { DEFAULT_CHAT_MODEL } from "../src/libraryStore.ts";
import { app, store } from "./context.ts";
import { ROOT } from "./paths.ts";
import { getSetupStatusPayload } from "./setup.ts";
import { errorMessage, getBodyObject, isPlainObject, safeNonNegInt, safeString, sendJsonError } from "./util.ts";


export const GOOGLE_OAUTH_SCOPES = [
  "https://www.googleapis.com/auth/userinfo.profile",
  "https://www.googleapis.com/auth/userinfo.email",
  "https://www.googleapis.com/auth/gmail.modify",
] as const;

export function extractGoogleBearerToken(req: Request): string | undefined {
  const authHeader = safeString(req.header("authorization")).trim();
  const match = /^Bearer\s+(.+)$/i.exec(authHeader);
  const token = match?.[1]?.trim();
  return token && token.length > 0 ? token : undefined;
}

export function getFirebasePublicConfig(): Record<string, unknown> | null {
  try {
    const cfgPath = path.join(ROOT, "firebase-applet-config.json");
    if (!fs.existsSync(cfgPath)) return null;
    const raw = JSON.parse(fs.readFileSync(cfgPath, "utf-8"));
    return isPlainObject(raw) ? raw : null;
  } catch {
    return null;
  }
}

export function extractGmailBodyText(payload: unknown): string {
  if (!isPlainObject(payload)) return "";
  const decodeB64Url = (raw: string): string => {
    try {
      const norm = raw.replace(/-/g, "+").replace(/_/g, "/");
      return Buffer.from(norm, "base64").toString("utf-8");
    } catch {
      return "";
    }
  };
  const stripHtml = (html: string): string =>
    html
      .replace(/<style\b[^<]*(?:(?!<\/style>)<[^<]*)*<\/style>/gi, "")
      .replace(/<script\b[^<]*(?:(?!<\/script>)<[^<]*)*<\/script>/gi, "")
      .replace(/<br\s*\/?>/gi, "\n")
      .replace(/<\/p>/gi, "\n\n")
      .replace(/<[^>]+>/g, " ")
      .replace(/&nbsp;/g, " ")
      .replace(/&amp;/g, "&")
      .replace(/&lt;/g, "<")
      .replace(/&gt;/g, ">")
      .replace(/&quot;/g, '"')
      .replace(/\n{3,}/g, "\n\n")
      .trim();

  const walk = (part: Record<string, unknown>, preferHtml: boolean): string => {
    const mime = safeString(part.mimeType).toLowerCase();
    const bodyObj = isPlainObject(part.body) ? part.body : null;
    const dataStr = bodyObj ? safeString(bodyObj.data) : "";
    if (!preferHtml && mime === "text/plain" && dataStr) {
      return decodeB64Url(dataStr).trim();
    }
    if (preferHtml && mime === "text/html" && dataStr) {
      return stripHtml(decodeB64Url(dataStr));
    }
    if (Array.isArray(part.parts)) {
      for (const sub of part.parts) {
        if (isPlainObject(sub)) {
          const hit = walk(sub, preferHtml);
          if (hit) return hit;
        }
      }
    }
    if (!preferHtml && mime.startsWith("text/") && dataStr) {
      return decodeB64Url(dataStr).trim();
    }
    return "";
  };

  const plain = walk(payload, false);
  if (plain) return plain.slice(0, 24000);
  const htmlFallback = walk(payload, true);
  if (htmlFallback) return htmlFallback.slice(0, 24000);
  return "";
}
// Google Sign-In, People Profile, and Guarded Gmail APIs (Bearer token in memory on client only)
app.get("/api/google/config", (_req, res) => {
  try {
    const firebaseConfig = getFirebasePublicConfig();
    res.json({
      configured: Boolean(firebaseConfig),
      firebaseConfig,
      scopes: GOOGLE_OAUTH_SCOPES,
      geminiConfigured: Boolean((process.env.GEMINI_API_KEY || "").trim()),
      conciergeDefaultModel: DEFAULT_CHAT_MODEL,
    });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to read Google config"));
  }
});

app.get("/api/google/profile", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google access token required");
    return;
  }
  try {
    const peopleRes = await fetch(
      "https://people.googleapis.com/v1/people/me?personFields=names,emailAddresses,photos",
      {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(7000),
      }
    );
    if (peopleRes.status === 401) {
      sendJsonError(res, 401, "Google access token expired or invalid");
      return;
    }
    let name = "";
    let email = "";
    let photoUrl = "";
    if (peopleRes.ok) {
      const json = (await peopleRes.json()) as {
        names?: Array<{ displayName?: string }>;
        emailAddresses?: Array<{ value?: string }>;
        photos?: Array<{ url?: string }>;
      };
      name = safeString(json.names?.[0]?.displayName).trim();
      email = safeString(json.emailAddresses?.[0]?.value).trim();
      photoUrl = safeString(json.photos?.[0]?.url).trim();
    } else {
      // Fallback to standard OAuth userinfo endpoint
      const uiRes = await fetch("https://www.googleapis.com/oauth2/v3/userinfo", {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(7000),
      });
      if (uiRes.status === 401) {
        sendJsonError(res, 401, "Google access token expired or invalid");
        return;
      }
      if (!uiRes.ok) {
        sendJsonError(res, uiRes.status, `Google profile lookup failed (${uiRes.status})`);
        return;
      }
      const uiJson = (await uiRes.json()) as { name?: string; email?: string; picture?: string };
      name = safeString(uiJson.name).trim();
      email = safeString(uiJson.email).trim();
      photoUrl = safeString(uiJson.picture).trim();
    }

    if (name) {
      store.userName = name;
      for (const l of store.letters.values()) {
        if (l.from === "Librarian" && (l.to === "Operator" || !l.to)) {
          l.to = name;
        }
      }
    }
    if (email) store.userEmail = email;
    if (photoUrl) store.googlePhotoUrl = photoUrl;
    store.setupCompleted = true;
    store.saveRuntimeState();

    res.json({
      name: store.userName || name,
      email: store.userEmail || email,
      photoUrl: store.googlePhotoUrl || photoUrl,
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to reach Google People API"));
  }
});

app.post("/api/google/signout", (req, res) => {
  try {
    const data = getBodyObject(req);
    store.userEmail = "";
    store.googlePhotoUrl = "";
    if (data.clearUserName === true) {
      store.userName = "";
    }
    store.saveRuntimeState();
    res.json({ ok: true, status: getSetupStatusPayload() });
  } catch (err) {
    sendJsonError(res, 500, errorMessage(err, "Failed to clear Google profile state"));
  }
});

app.get("/api/google/gmail/messages", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required for Gmail access");
    return;
  }
  try {
    const q = safeString(req.query.q).trim().slice(0, 180);
    const maxResults = Math.min(Math.max(1, safeNonNegInt(req.query.maxResults, 12)), 25);
    const params = new URLSearchParams({ maxResults: String(maxResults) });
    if (q) params.set("q", q);

    const listRes = await fetch(
      `https://gmail.googleapis.com/gmail/v1/users/me/messages?${params.toString()}`,
      {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(8000),
      }
    );
    if (listRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!listRes.ok) {
      const errJson = (await listRes.json().catch(() => ({}))) as { error?: { message?: string } };
      sendJsonError(res, listRes.status, errJson.error?.message || `Gmail API error (${listRes.status})`);
      return;
    }

    const listData = (await listRes.json()) as {
      messages?: Array<{ id: string; threadId?: string }>;
      resultSizeEstimate?: number;
    };
    const items = (listData.messages || []).slice(0, maxResults);
    const details = await Promise.all(
      items.map(async (item) => {
        const msgRes = await fetch(
          `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(item.id)}?format=metadata&metadataHeaders=Subject&metadataHeaders=From&metadataHeaders=To&metadataHeaders=Date`,
          {
            headers: { Authorization: `Bearer ${token}` },
            signal: AbortSignal.timeout(7000),
          }
        );
        if (!msgRes.ok) return null;
        const msg = (await msgRes.json()) as {
          id: string;
          threadId?: string;
          snippet?: string;
          labelIds?: string[];
          internalDate?: string;
          payload?: { headers?: Array<{ name?: string; value?: string }> };
        };
        const hdrs = msg.payload?.headers || [];
        const pick = (n: string) => hdrs.find((h) => (h.name || "").toLowerCase() === n)?.value || "";
        return {
          id: msg.id,
          threadId: msg.threadId || item.threadId || "",
          subject: pick("subject") || "(No subject)",
          from: pick("from") || "Unknown sender",
          to: pick("to") || "",
          date: pick("date") || "",
          snippet: safeString(msg.snippet),
          labelIds: Array.isArray(msg.labelIds) ? msg.labelIds : [],
          unread: Array.isArray(msg.labelIds) && msg.labelIds.includes("UNREAD"),
        };
      })
    );

    res.json({
      messages: details.filter((m): m is NonNullable<typeof m> => Boolean(m)),
      resultSizeEstimate: Number(listData.resultSizeEstimate || 0),
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to fetch Gmail messages"));
  }
});

app.get("/api/google/gmail/messages/:id", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required");
    return;
  }
  const id = safeString(req.params.id).trim();
  if (!id || !/^[a-zA-Z0-9_-]+$/.test(id)) {
    sendJsonError(res, 400, "Valid Gmail message id required");
    return;
  }
  try {
    const msgRes = await fetch(
      `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(id)}?format=full`,
      {
        headers: { Authorization: `Bearer ${token}` },
        signal: AbortSignal.timeout(8000),
      }
    );
    if (msgRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!msgRes.ok) {
      sendJsonError(res, msgRes.status, `Gmail lookup failed (${msgRes.status})`);
      return;
    }
    const msg = (await msgRes.json()) as {
      id: string;
      threadId?: string;
      snippet?: string;
      labelIds?: string[];
      payload?: Record<string, unknown>;
    };
    const hdrs = Array.isArray(msg.payload?.headers) ? (msg.payload.headers as Array<{ name?: string; value?: string }>) : [];
    const pick = (n: string) => hdrs.find((h) => (h.name || "").toLowerCase() === n)?.value || "";
    const bodyText = extractGmailBodyText(msg.payload) || safeString(msg.snippet);

    res.json({
      id: msg.id,
      threadId: msg.threadId || "",
      subject: pick("subject") || "(No subject)",
      from: pick("from") || "Unknown sender",
      to: pick("to") || "",
      date: pick("date") || "",
      snippet: safeString(msg.snippet),
      body: bodyText,
      labelIds: Array.isArray(msg.labelIds) ? msg.labelIds : [],
    });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to load Gmail message"));
  }
});

app.post("/api/google/gmail/send", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required");
    return;
  }
  const data = getBodyObject(req);
  if (data.confirmed !== true) {
    sendJsonError(res, 400, "Explicit user confirmation (confirmed: true) is required before sending email.");
    return;
  }
  const to = safeString(data.to).trim();
  const subject = safeString(data.subject).trim();
  const body = safeString(data.body).trim();
  const threadId = safeString(data.threadId).trim();
  const verificationId = safeString(data.verificationId).trim();

  if (!to || !subject || !body) {
    sendJsonError(res, 400, "to, subject, and body are required");
    return;
  }
  if (/[\r\n]/.test(to) || /[\r\n]/.test(subject)) {
    sendJsonError(res, 400, "Invalid newline in email header field");
    return;
  }

  try {
    const rawLines = [
      `To: ${to}`,
      `Subject: ${subject}`,
      `Content-Type: text/plain; charset="UTF-8"`,
      `MIME-Version: 1.0`,
      "",
      body,
    ];
    const encoded = Buffer.from(rawLines.join("\r\n"), "utf-8")
      .toString("base64")
      .replace(/\+/g, "-")
      .replace(/\//g, "_")
      .replace(/=+$/, "");

    const payload: Record<string, unknown> = { raw: encoded };
    if (threadId) payload.threadId = threadId;

    const sendRes = await fetch("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(8000),
    });
    if (sendRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!sendRes.ok) {
      const errJson = (await sendRes.json().catch(() => ({}))) as { error?: { message?: string } };
      sendJsonError(res, sendRes.status, errJson.error?.message || `Gmail send failed (${sendRes.status})`);
      return;
    }

    const sent = await sendRes.json();
    if (verificationId) {
      const verif = store.verifications.find((v) => v.id === verificationId);
      if (verif) {
        verif.status = "accepted";
        verif.decided_at = new Date().toISOString();
        verif.decided_by = "operator+librarian";
        store.saveRuntimeState();
      }
    }
    store.recordActivity("mailbox", "gmail_sent", { to, subject }, { ok: true }, 10, "success");
    res.json({ ok: true, sent });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to send Gmail message"));
  }
});

app.post("/api/google/gmail/modify", async (req, res) => {
  const token = extractGoogleBearerToken(req);
  if (!token) {
    sendJsonError(res, 401, "Google sign-in required");
    return;
  }
  const data = getBodyObject(req);
  if (data.confirmed !== true) {
    sendJsonError(res, 400, "Explicit confirmation (confirmed: true) is required before modifying Gmail.");
    return;
  }
  const messageId = safeString(data.messageId).trim();
  const action = safeString(data.action).trim();
  if (!messageId || !/^[a-zA-Z0-9_-]+$/.test(messageId)) {
    sendJsonError(res, 400, "Valid messageId required");
    return;
  }
  try {
    let url = `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}/modify`;
    let bodyObj: Record<string, unknown> | undefined;
    if (action === "archive") {
      bodyObj = { removeLabelIds: ["INBOX"] };
    } else if (action === "markRead") {
      bodyObj = { removeLabelIds: ["UNREAD"] };
    } else if (action === "markUnread") {
      bodyObj = { addLabelIds: ["UNREAD"] };
    } else if (action === "trash") {
      url = `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}/trash`;
    } else if (action === "untrash") {
      url = `https://gmail.googleapis.com/gmail/v1/users/me/messages/${encodeURIComponent(messageId)}/untrash`;
    } else {
      sendJsonError(res, 400, "Unsupported Gmail action");
      return;
    }

    const gmRes = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        "Content-Type": "application/json",
      },
      ...(bodyObj ? { body: JSON.stringify(bodyObj) } : {}),
      signal: AbortSignal.timeout(7000),
    });
    if (gmRes.status === 401) {
      sendJsonError(res, 401, "Google session expired — sign in again");
      return;
    }
    if (!gmRes.ok) {
      sendJsonError(res, gmRes.status, `Gmail modify failed (${gmRes.status})`);
      return;
    }
    res.json({ ok: true, result: await gmRes.json() });
  } catch (err) {
    sendJsonError(res, 502, errorMessage(err, "Failed to update Gmail message"));
  }
});


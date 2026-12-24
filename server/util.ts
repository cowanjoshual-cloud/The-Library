// server/util.ts — split out of the former monolithic server.ts (2026-12-23).
import fs from "node:fs";
import path from "node:path";
import express, { type Request, type Response, type NextFunction } from "express";
import { store } from "./context.ts";
import { ROOT } from "./paths.ts";
import { redactSecrets } from "../src/redaction.ts";

// redactSecrets now lives in src/redaction.ts, mirroring the pattern
// set in library_parts/redaction.py so both stacks redact alike.

export const PROVIDER_KEY_NAMES = [
  "custom_token",
  "nvidia",
  "openrouter",
  "groq",
  "cerebras",
  "mistral",
  "deepseek",
  "huggingface",
  "together",
  "sambanova",
  "nous",
] as const;

export function isPlainObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

export function getBodyObject(req: Request): Record<string, unknown> {
  return isPlainObject(req.body) ? req.body : {};
}

export function safeString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

export function safeNonNegInt(value: unknown, fallback = 0): number {
  const n = typeof value === "number" ? value : typeof value === "string" && value.trim() !== "" ? Number(value) : NaN;
  return Number.isFinite(n) && n >= 0 ? Math.floor(n) : fallback;
}

export function safeHttpStatus(value: unknown, fallback = 500): number {
  const n = typeof value === "number" ? Math.floor(value) : NaN;
  return Number.isFinite(n) && n >= 400 && n <= 599 ? n : fallback;
}

export function errorMessage(err: unknown, fallback = "Internal server error"): string {
  if (err instanceof Error && err.message.trim()) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

export function safeJsonStringify(value: unknown): string {
  const seen = new WeakSet<object>();
  try {
    return JSON.stringify(value, (_key, v) => {
      if (typeof v === "bigint") return v.toString();
      if (typeof v === "number" && !Number.isFinite(v)) return null;
      if (v && typeof v === "object") {
        if (seen.has(v as object)) return "[Circular]";
        seen.add(v as object);
      }
      return v;
    });
  } catch (err) {
    return JSON.stringify({ error: errorMessage(err, "Serialization error") });
  }
}


export function sendJsonError(res: Response, status: number, message: string): void {
  if (res.headersSent || res.writableEnded) return;
  res.status(safeHttpStatus(status, 500)).json({ error: redactSecrets(message || "Internal server error") });
}

export function applyProviderKeys(rawKeys: unknown): void {
  if (!isPlainObject(rawKeys)) return;
  for (const k of PROVIDER_KEY_NAMES) {
    const val = rawKeys[k];
    if (typeof val === "string" && val.trim()) {
      store.providerKeys[k] = val.trim();
    }
  }
}

export function extractLetterIds(body: Record<string, unknown>): string[] {
  const rawIds = body.letter_ids ?? (body.letter_id !== undefined ? [body.letter_id] : body.id !== undefined ? [body.id] : []);
  if (!Array.isArray(rawIds)) {
    return typeof rawIds === "string" && rawIds.trim() ? [rawIds.trim()] : [];
  }
  return rawIds.filter((x): x is string => typeof x === "string" && x.trim().length > 0).map((x) => x.trim());
}

export function readSoulExcerpt(): string {
  try {
    const soulPath = path.join(ROOT, "LIBRARIAN_SOUL.md");
    if (fs.existsSync(soulPath)) {
      return fs.readFileSync(soulPath, "utf-8").slice(0, 2000);
    }
  } catch {
    // ignore
  }
  return "";
}

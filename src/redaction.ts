/**
 * redaction.ts — secret redaction for the Node/web lane.
 *
 * Pattern set mirrors library_parts/redaction.py (the canonical list) so a
 * credential is redacted the same way whether it lands in a Python folio or
 * a TypeScript API response. Keep the two files in sync when adding shapes.
 */

const PATTERNS: Array<[RegExp, string]> = [
  [/sk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}/g, "sk-[REDACTED]"],
  [/(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{16,}/g, "[REDACTED]"],
  [/AKIA[A-Z0-9]{16}/g, "[REDACTED]"],
  [/AIza[A-Za-z0-9_-]{16,}/g, "[REDACTED]"],
  [/eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g, "[REDACTED]"],
  [/\bBearer\s+[A-Za-z0-9._\-+/=]{12,}/gi, "Bearer [REDACTED]"],
  [/\b(api[_-]?key|apikey|secret|access[_-]?token|auth[_-]?token|password|passwd)\b\s*[:=]\s*["']?[^\s"',}]{8,}/gi, "$1=[REDACTED]"],
  [/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----/g, "[REDACTED PRIVATE KEY]"],
];

export function redactSecrets(text: string): string {
  let out = String(text || "");
  const gem = (process.env.GEMINI_API_KEY || "").trim();
  if (gem) {
    out = out.split(gem).join("[REDACTED_GEMINI_KEY]");
  }
  out = out.replace(/\bya29\.[A-Za-z0-9\-_]{12,}/g, "[REDACTED_OAUTH_TOKEN]");
  for (const [pat, repl] of PATTERNS) {
    out = out.replace(pat, repl);
  }
  return out;
}

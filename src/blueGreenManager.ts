import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { randomUUID } from "node:crypto";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import type { LibraryStore } from "./libraryStore.ts";
import type { TieredMemorySystem } from "./tieredMemory.ts";

const execFileAsync = promisify(execFile);

export interface BlueGreenChange {
  path: string;
  content: string;
}

export interface BlueGreenCheckResult {
  name: string;
  ok: boolean;
  durationMs: number;
  output: string;
}

export interface BlueGreenTestReport {
  passed: boolean;
  testedAt: string;
  durationMs: number;
  checks: BlueGreenCheckResult[];
}

export interface BlueGreenDiffLine {
  type: "context" | "add" | "del" | "skip";
  oldLine?: number;
  newLine?: number;
  text: string;
}

export interface BlueGreenFileDiff {
  path: string;
  existedBefore: boolean;
  isNewFile: boolean;
  addedCount: number;
  removedCount: number;
  lines: BlueGreenDiffLine[];
}

export interface BlueGreenCandidate {
  id: string;
  reason: string;
  createdAt: string;
  status: "staged" | "testing" | "passed" | "failed" | "promoted" | "rolled_back";
  changes: Array<{
    path: string;
    content: string;
    previousContent: string | null;
    existedBefore: boolean;
  }>;
  testReport?: BlueGreenTestReport;
  promotedAt?: string;
  rolledBackAt?: string;
}

export interface BlueGreenGeneration {
  generation: number;
  candidateId: string;
  reason: string;
  paths: string[];
  promotedAt: string;
  rolledBack?: boolean;
  snapshots: Array<{
    path: string;
    previousContent: string | null;
    existedBefore: boolean;
  }>;
}

interface BlueGreenLedger {
  version: number;
  generation: number;
  activeCandidateId: string | null;
  previousCandidateId: string | null;
  candidates: BlueGreenCandidate[];
  history: BlueGreenGeneration[];
}

const MAX_CANDIDATES = 25;
const MAX_CHANGES_PER_CANDIDATE = 12;

export class BlueGreenManager {
  private readonly store: LibraryStore;
  private readonly memory: TieredMemorySystem;
  private readonly rootDir: string;
  private readonly ledgerFile: string;
  private ledger: BlueGreenLedger;

  constructor(store: LibraryStore, memory: TieredMemorySystem, rootDir: string = process.cwd()) {
    this.store = store;
    this.memory = memory;
    this.rootDir = path.resolve(rootDir);
    this.ledgerFile = path.join(this.rootDir, ".runtime", "blue_green", "ledger.json");
    this.ledger = this.loadLedger();
  }

  private loadLedger(): BlueGreenLedger {
    try {
      if (fs.existsSync(this.ledgerFile)) {
        const raw = JSON.parse(fs.readFileSync(this.ledgerFile, "utf-8")) as Partial<BlueGreenLedger>;
        if (raw && typeof raw === "object") {
          return {
            version: 1,
            generation: typeof raw.generation === "number" ? raw.generation : 0,
            activeCandidateId: typeof raw.activeCandidateId === "string" ? raw.activeCandidateId : null,
            previousCandidateId: typeof raw.previousCandidateId === "string" ? raw.previousCandidateId : null,
            candidates: Array.isArray(raw.candidates) ? raw.candidates.slice(0, MAX_CANDIDATES) : [],
            history: Array.isArray(raw.history) ? raw.history.slice(0, MAX_CANDIDATES) : [],
          };
        }
      }
    } catch {
      // fall through to clean empty ledger
    }
    return {
      version: 1,
      generation: 0,
      activeCandidateId: null,
      previousCandidateId: null,
      candidates: [],
      history: [],
    };
  }

  private saveLedger(): void {
    try {
      const dir = path.dirname(this.ledgerFile);
      fs.mkdirSync(dir, { recursive: true });
      const tmp = `${this.ledgerFile}.${process.pid}.${randomUUID().slice(0, 6)}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(this.ledger, null, 2), "utf-8");
      fs.renameSync(tmp, this.ledgerFile);
    } catch {
      // ignore persistence failure
    }
  }

  private validateRelativePath(relPath: string): { clean: string; abs: string } {
    const clean = String(relPath || "")
      .trim()
      .replace(/\\/g, "/")
      .replace(/^\/+/, "")
      .replace(/^(?:\.\/)+/, "");
    if (!clean || clean.includes("\x00")) {
      throw new Error("A workspace-relative file path is required.");
    }
    const parts = clean.split("/").filter(Boolean);
    if (
      parts.some(
        (p) =>
          p === "." ||
          p === ".." ||
          p === ".git" ||
          p === "node_modules" ||
          p === ".runtime" ||
          p === ".env" ||
          p.startsWith(".env.") ||
          p === "__pycache__"
      )
    ) {
      throw new Error(`Blocked protected path for Blue/Green staging: ${clean}`);
    }
    const abs = path.resolve(this.rootDir, clean);
    if (abs !== this.rootDir && !abs.startsWith(this.rootDir + path.sep)) {
      throw new Error(`Path escapes workspace root: ${clean}`);
    }
    if (fs.existsSync(abs) && fs.lstatSync(abs).isSymbolicLink()) {
      throw new Error(`Symlink targets cannot be edited: ${clean}`);
    }
    return { clean, abs };
  }

  private computeFileDiff(
    relPath: string,
    previousContent: string | null,
    nextContent: string,
    existedBefore: boolean
  ): BlueGreenFileDiff {
    const oldLines = previousContent !== null ? previousContent.replace(/\r\n/g, "\n").split("\n") : [];
    const newLines = nextContent.replace(/\r\n/g, "\n").split("\n");

    const maxMatrixCells = 180_000;
    const rawOps: BlueGreenDiffLine[] = [];
    let addedCount = 0;
    let removedCount = 0;

    if (!existedBefore) {
      for (let j = 0; j < newLines.length; j++) {
        addedCount += 1;
        rawOps.push({ type: "add", newLine: j + 1, text: newLines[j] });
      }
    } else if (oldLines.length * newLines.length <= maxMatrixCells) {
      const m = oldLines.length;
      const n = newLines.length;
      const dp: Uint32Array[] = Array.from({ length: m + 1 }, () => new Uint32Array(n + 1));
      for (let i = m - 1; i >= 0; i--) {
        for (let j = n - 1; j >= 0; j--) {
          if (oldLines[i] === newLines[j]) {
            dp[i][j] = dp[i + 1][j + 1] + 1;
          } else {
            dp[i][j] = dp[i + 1][j] >= dp[i][j + 1] ? dp[i + 1][j] : dp[i][j + 1];
          }
        }
      }
      let i = 0;
      let j = 0;
      while (i < m && j < n) {
        if (oldLines[i] === newLines[j]) {
          rawOps.push({ type: "context", oldLine: i + 1, newLine: j + 1, text: oldLines[i] });
          i++;
          j++;
        } else if (dp[i + 1][j] >= dp[i][j + 1]) {
          removedCount += 1;
          rawOps.push({ type: "del", oldLine: i + 1, text: oldLines[i] });
          i++;
        } else {
          addedCount += 1;
          rawOps.push({ type: "add", newLine: j + 1, text: newLines[j] });
          j++;
        }
      }
      while (i < m) {
        removedCount += 1;
        rawOps.push({ type: "del", oldLine: i + 1, text: oldLines[i] });
        i++;
      }
      while (j < n) {
        addedCount += 1;
        rawOps.push({ type: "add", newLine: j + 1, text: newLines[j] });
        j++;
      }
    } else {
      // Fallback prefix/suffix match for very large files
      let prefix = 0;
      while (prefix < oldLines.length && prefix < newLines.length && oldLines[prefix] === newLines[prefix]) {
        rawOps.push({ type: "context", oldLine: prefix + 1, newLine: prefix + 1, text: oldLines[prefix] });
        prefix++;
      }
      let oldEnd = oldLines.length - 1;
      let newEnd = newLines.length - 1;
      while (oldEnd >= prefix && newEnd >= prefix && oldLines[oldEnd] === newLines[newEnd]) {
        oldEnd--;
        newEnd--;
      }
      for (let i = prefix; i <= oldEnd; i++) {
        removedCount += 1;
        rawOps.push({ type: "del", oldLine: i + 1, text: oldLines[i] });
      }
      for (let j = prefix; j <= newEnd; j++) {
        addedCount += 1;
        rawOps.push({ type: "add", newLine: j + 1, text: newLines[j] });
      }
      for (let i = oldEnd + 1, j = newEnd + 1; i < oldLines.length; i++, j++) {
        rawOps.push({ type: "context", oldLine: i + 1, newLine: j + 1, text: oldLines[i] });
      }
    }

    // Collapse long unchanged context spans to +/- 3 lines around edits
    const hasEdits = addedCount > 0 || removedCount > 0;
    const compact: BlueGreenDiffLine[] = [];
    if (!hasEdits) {
      return {
        path: relPath,
        existedBefore,
        isNewFile: !existedBefore,
        addedCount: 0,
        removedCount: 0,
        lines: rawOps.slice(0, 80),
      };
    }

    const keep = new Uint8Array(rawOps.length);
    for (let idx = 0; idx < rawOps.length; idx++) {
      if (rawOps[idx].type !== "context") {
        const lo = Math.max(0, idx - 3);
        const hi = Math.min(rawOps.length - 1, idx + 3);
        for (let k = lo; k <= hi; k++) keep[k] = 1;
      }
    }

    let skipping = false;
    let skippedCount = 0;
    for (let idx = 0; idx < rawOps.length; idx++) {
      if (keep[idx]) {
        if (skipping && skippedCount > 0) {
          compact.push({ type: "skip", text: `… ${skippedCount} unchanged line${skippedCount === 1 ? "" : "s"} …` });
          skippedCount = 0;
        }
        skipping = false;
        compact.push(rawOps[idx]);
      } else {
        skipping = true;
        skippedCount += 1;
      }
    }
    if (skipping && skippedCount > 0) {
      compact.push({ type: "skip", text: `… ${skippedCount} unchanged line${skippedCount === 1 ? "" : "s"} …` });
    }

    return {
      path: relPath,
      existedBefore,
      isNewFile: !existedBefore,
      addedCount,
      removedCount,
      lines: compact.slice(0, 600),
    };
  }

  getCandidateDiffs(candidateId: string): {
    candidateId: string;
    reason: string;
    status: BlueGreenCandidate["status"];
    files: BlueGreenFileDiff[];
  } {
    const candidate = this.getCandidate(candidateId);
    if (!candidate) {
      throw new Error(`Green candidate not found: ${candidateId}`);
    }
    return {
      candidateId: candidate.id,
      reason: candidate.reason,
      status: candidate.status,
      files: candidate.changes.map((ch) =>
        this.computeFileDiff(ch.path, ch.previousContent, ch.content, ch.existedBefore)
      ),
    };
  }

  getStatus() {
    return {
      generation: this.ledger.generation,
      activeCandidateId: this.ledger.activeCandidateId,
      previousCandidateId: this.ledger.previousCandidateId,
      canRollback: this.ledger.history.some((h) => !h.rolledBack),
      candidates: this.ledger.candidates.map((c) => {
        let added = 0;
        let removed = 0;
        for (const ch of c.changes) {
          const d = this.computeFileDiff(ch.path, ch.previousContent, ch.content, ch.existedBefore);
          added += d.addedCount;
          removed += d.removedCount;
        }
        return {
          id: c.id,
          reason: c.reason,
          createdAt: c.createdAt,
          status: c.status,
          paths: c.changes.map((ch) => ch.path),
          diffSummary: { files: c.changes.length, added, removed },
          testReport: c.testReport || null,
          promotedAt: c.promotedAt || null,
          rolledBackAt: c.rolledBackAt || null,
        };
      }),
      history: this.ledger.history.map((h) => ({
        generation: h.generation,
        candidateId: h.candidateId,
        reason: h.reason,
        paths: h.paths,
        promotedAt: h.promotedAt,
        rolledBack: Boolean(h.rolledBack),
      })),
    };
  }

  getCandidate(id: string): BlueGreenCandidate | null {
    return this.ledger.candidates.find((c) => c.id === id) || null;
  }

  stageChanges(changes: BlueGreenChange[], reason = "Librarian live edit"): BlueGreenCandidate {
    if (!Array.isArray(changes) || changes.length === 0 || changes.length > MAX_CHANGES_PER_CANDIDATE) {
      throw new Error(`Supply between 1 and ${MAX_CHANGES_PER_CANDIDATE} file changes to stage.`);
    }

    const seen = new Set<string>();
    const prepared: BlueGreenCandidate["changes"] = [];

    for (const ch of changes) {
      if (!ch || typeof ch.path !== "string" || typeof ch.content !== "string") {
        throw new Error("Each change requires string path and content.");
      }
      if (Buffer.byteLength(ch.content, "utf-8") > 512_000) {
        throw new Error(`File ${ch.path} exceeds 512 KB staging limit.`);
      }
      const { clean, abs } = this.validateRelativePath(ch.path);
      if (seen.has(clean)) {
        throw new Error(`Duplicate file in candidate changes: ${clean}`);
      }
      seen.add(clean);

      const existedBefore = fs.existsSync(abs) && fs.statSync(abs).isFile();
      const previousContent = existedBefore ? fs.readFileSync(abs, "utf-8") : null;
      prepared.push({
        path: clean,
        content: ch.content,
        previousContent,
        existedBefore,
      });
    }

    const candidate: BlueGreenCandidate = {
      id: `green_${Date.now()}_${randomUUID().slice(0, 6)}`,
      reason: String(reason || "Librarian live edit").trim().slice(0, 200),
      createdAt: new Date().toISOString(),
      status: "staged",
      changes: prepared,
    };

    this.ledger.candidates.unshift(candidate);
    if (this.ledger.candidates.length > MAX_CANDIDATES) {
      this.ledger.candidates.length = MAX_CANDIDATES;
    }
    this.saveLedger();
    this.store.recordActivity(
      "self_modifier",
      "blue_green_stage",
      { candidate_id: candidate.id, paths: prepared.map((p) => p.path), reason: candidate.reason },
      { status: "staged" },
      4,
      "success"
    );
    return candidate;
  }

  private copyWorkspaceToGreen(greenDir: string): void {
    const skipNames = new Set([".git", ".runtime", "node_modules", "dist", ".history", "__pycache__", ".blue-green"]);
    const walk = (srcDir: string, dstDir: string) => {
      fs.mkdirSync(dstDir, { recursive: true });
      for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
        if (skipNames.has(entry.name)) continue;
        if (entry.name.startsWith(".env")) continue;
        const srcPath = path.join(srcDir, entry.name);
        const dstPath = path.join(dstDir, entry.name);
        if (entry.isSymbolicLink()) continue;
        if (entry.isDirectory()) {
          walk(srcPath, dstPath);
        } else if (entry.isFile()) {
          fs.copyFileSync(srcPath, dstPath);
        }
      }
    };
    walk(this.rootDir, greenDir);

    const srcNodeModules = path.join(this.rootDir, "node_modules");
    const dstNodeModules = path.join(greenDir, "node_modules");
    if (fs.existsSync(srcNodeModules) && !fs.existsSync(dstNodeModules)) {
      fs.symlinkSync(srcNodeModules, dstNodeModules, "dir");
    }
  }

  private async runCmd(cmd: string, args: string[], cwd: string, timeoutMs = 25000): Promise<{ ok: boolean; output: string }> {
    try {
      const { stdout, stderr } = await execFileAsync(cmd, args, {
        cwd,
        timeout: timeoutMs,
        maxBuffer: 1024 * 1024,
      });
      return { ok: true, output: (stdout || stderr || "OK").trim().slice(0, 600) };
    } catch (err) {
      const e = err as { stdout?: string; stderr?: string; message?: string };
      const combined = [e.stdout, e.stderr, e.message].filter(Boolean).join("\n").trim();
      return { ok: false, output: (combined || "Command failed").slice(0, 900) };
    }
  }

  async testCandidate(candidateId: string): Promise<BlueGreenCandidate> {
    const candidate = this.getCandidate(candidateId);
    if (!candidate) {
      throw new Error(`Green candidate not found: ${candidateId}`);
    }

    candidate.status = "testing";
    this.saveLedger();

    const startAll = Date.now();
    const checks: BlueGreenCheckResult[] = [];
    const greenDir = fs.mkdtempSync(path.join(os.tmpdir(), `library-green-${candidate.id}-`));

    try {
      // 1. Clone Blue into isolated Green directory and apply edits ONLY to Green
      const prepStart = Date.now();
      this.copyWorkspaceToGreen(greenDir);
      for (const ch of candidate.changes) {
        const dest = path.join(greenDir, ch.path);
        fs.mkdirSync(path.dirname(dest), { recursive: true });
        fs.writeFileSync(dest, ch.content, "utf-8");
      }
      checks.push({
        name: "Isolated Green Workspace Stage",
        ok: true,
        durationMs: Date.now() - prepStart,
        output: `Applied ${candidate.changes.length} change(s) in isolated Green copy; Blue untouched.`,
      });

      // 2. File-level syntax & structural validation on every changed file
      for (const ch of candidate.changes) {
        const t0 = Date.now();
        const ext = path.extname(ch.path).toLowerCase();
        const targetGreen = path.join(greenDir, ch.path);

        if (ext === ".json") {
          try {
            JSON.parse(ch.content);
            checks.push({ name: `JSON parse (${ch.path})`, ok: true, durationMs: Date.now() - t0, output: "Valid JSON" });
          } catch (err) {
            checks.push({
              name: `JSON parse (${ch.path})`,
              ok: false,
              durationMs: Date.now() - t0,
              output: (err as Error).message,
            });
          }
        } else if (ext === ".js" || ext === ".mjs" || ext === ".cjs") {
          const res = await this.runCmd("node", ["--check", targetGreen], greenDir, 10000);
          checks.push({
            name: `JS syntax (${ch.path})`,
            ok: res.ok,
            durationMs: Date.now() - t0,
            output: res.output || "Syntax valid",
          });
        } else if (ext === ".py") {
          const res = await this.runCmd("python3", ["-m", "py_compile", targetGreen], greenDir, 10000);
          checks.push({
            name: `Python compile (${ch.path})`,
            ok: res.ok,
            durationMs: Date.now() - t0,
            output: res.output || "Compiled cleanly",
          });
        } else if (ext === ".html") {
          const hasText = ch.content.trim().length > 0;
          const opens = (ch.content.match(/<script\b/gi) || []).length;
          const closes = (ch.content.match(/<\/script>/gi) || []).length;
          const ok = hasText && opens === closes;
          checks.push({
            name: `HTML integrity (${ch.path})`,
            ok,
            durationMs: Date.now() - t0,
            output: ok ? "HTML structure valid" : `Malformed HTML/script tags (open=${opens}, close=${closes})`,
          });
        }
      }

      // 3. Full TypeScript typecheck in Green copy whenever tsconfig.json exists and TS/config changed or always on stage
      const hasTsConfig = fs.existsSync(path.join(greenDir, "tsconfig.json"));
      const tscBin = path.join(this.rootDir, "node_modules", ".bin", "tsc");
      if (hasTsConfig && fs.existsSync(tscBin)) {
        const t0 = Date.now();
        const res = await this.runCmd(tscBin, ["--noEmit"], greenDir, 30000);
        checks.push({
          name: "TypeScript typecheck (tsc --noEmit)",
          ok: res.ok,
          durationMs: Date.now() - t0,
          output: res.ok ? "Zero TypeScript errors in Green candidate" : res.output,
        });
      }

      // 4. Core runtime files integrity guard
      const guardStart = Date.now();
      const critical = ["server.ts", "package.json", "desk/reading-room.html"];
      const missing = critical.filter((p) => !fs.existsSync(path.join(greenDir, p)));
      checks.push({
        name: "Core Library Files Present",
        ok: missing.length === 0,
        durationMs: Date.now() - guardStart,
        output: missing.length === 0 ? "All critical entrypoints intact" : `Missing critical files: ${missing.join(", ")}`,
      });

      // 5. Execute Node tests inside Green copy if any *.test.{js,mjs} files exist
      const testsDir = path.join(greenDir, "tests");
      if (fs.existsSync(testsDir)) {
        const testFiles = fs
          .readdirSync(testsDir)
          .filter((f) => /\.test\.(js|mjs)$/i.test(f))
          .map((f) => path.join(testsDir, f));
        if (testFiles.length > 0) {
          const t0 = Date.now();
          const res = await this.runCmd("node", ["--test", ...testFiles], greenDir, 25000);
          checks.push({
            name: `Green Test Suite (${testFiles.length} file(s))`,
            ok: res.ok,
            durationMs: Date.now() - t0,
            output: res.output || "All tests passed",
          });
        }
      }

      const passed = checks.length > 0 && checks.every((c) => c.ok);
      candidate.status = passed ? "passed" : "failed";
      candidate.testReport = {
        passed,
        testedAt: new Date().toISOString(),
        durationMs: Date.now() - startAll,
        checks,
      };
      this.saveLedger();

      this.store.recordActivity(
        "self_modifier",
        "blue_green_test",
        { candidate_id: candidate.id, paths: candidate.changes.map((c) => c.path) },
        { passed, checks_run: checks.length },
        candidate.testReport.durationMs,
        passed ? "success" : "error"
      );

      return candidate;
    } finally {
      try {
        fs.rmSync(greenDir, { recursive: true, force: true });
      } catch {
        // ignore temp cleanup failure
      }
    }
  }

  promoteCandidate(candidateId: string): { candidate: BlueGreenCandidate; generation: number; backups: string[] } {
    const candidate = this.getCandidate(candidateId);
    if (!candidate) {
      throw new Error(`Green candidate not found: ${candidateId}`);
    }
    if (candidate.status !== "passed" || !candidate.testReport?.passed) {
      throw new Error("Refusing to promote: Green candidate has not passed the built-in test suite.");
    }

    const backups: string[] = [];
    const snapshots: BlueGreenGeneration["snapshots"] = [];

    for (const ch of candidate.changes) {
      const { abs } = this.validateRelativePath(ch.path);
      const existedBefore = fs.existsSync(abs) && fs.statSync(abs).isFile();
      const previousContent = existedBefore ? fs.readFileSync(abs, "utf-8") : null;
      snapshots.push({ path: ch.path, previousContent, existedBefore });

      const written = this.store.safeWorkspaceWrite(ch.path, ch.content);
      if (written.backupId) backups.push(written.backupId);
    }

    const nextGen = this.ledger.generation + 1;
    const prevActive = this.ledger.activeCandidateId;
    this.ledger.generation = nextGen;
    this.ledger.previousCandidateId = prevActive;
    this.ledger.activeCandidateId = candidate.id;

    candidate.status = "promoted";
    candidate.promotedAt = new Date().toISOString();

    this.ledger.history.unshift({
      generation: nextGen,
      candidateId: candidate.id,
      reason: candidate.reason,
      paths: candidate.changes.map((c) => c.path),
      promotedAt: candidate.promotedAt,
      snapshots,
    });
    if (this.ledger.history.length > MAX_CANDIDATES) {
      this.ledger.history.length = MAX_CANDIDATES;
    }
    this.saveLedger();

    try {
      this.memory.commitClaim({
        claimKey: `bluegreen.gen.${nextGen}`,
        content: `Promoted Green candidate ${candidate.id} (${candidate.changes.map((c) => c.path).join(", ")}): ${candidate.reason}`,
        kind: "system_evolution",
        sourceRef: candidate.id,
      });
    } catch {
      // ignore memory log failure
    }

    this.store.recordActivity(
      "self_modifier",
      "blue_green_promote",
      { candidate_id: candidate.id, generation: nextGen },
      { promoted: candidate.changes.map((c) => c.path), backups },
      8,
      "success"
    );

    return { candidate, generation: nextGen, backups };
  }

  rollback(targetGeneration?: number): { generation: number; restoredPaths: string[]; candidateId: string } {
    const genEntry =
      typeof targetGeneration === "number"
        ? this.ledger.history.find((h) => h.generation === targetGeneration && !h.rolledBack)
        : this.ledger.history.find((h) => !h.rolledBack);

    if (!genEntry) {
      throw new Error("No active Blue/Green generation available to roll back.");
    }

    const restoredPaths: string[] = [];
    for (const snap of genEntry.snapshots) {
      const { abs } = this.validateRelativePath(snap.path);
      if (!snap.existedBefore || snap.previousContent === null) {
        if (fs.existsSync(abs) && fs.lstatSync(abs).isFile()) {
          fs.unlinkSync(abs);
          restoredPaths.push(snap.path);
        }
      } else {
        this.store.safeWorkspaceWrite(snap.path, snap.previousContent);
        restoredPaths.push(snap.path);
      }
    }

    genEntry.rolledBack = true;
    const cand = this.getCandidate(genEntry.candidateId);
    if (cand) {
      cand.status = "rolled_back";
      cand.rolledBackAt = new Date().toISOString();
    }

    this.ledger.generation += 1;
    this.ledger.activeCandidateId = this.ledger.previousCandidateId;
    this.ledger.previousCandidateId = genEntry.candidateId;
    this.saveLedger();

    this.store.recordActivity(
      "self_modifier",
      "blue_green_rollback",
      { rolled_back_generation: genEntry.generation, candidate_id: genEntry.candidateId },
      { restored: restoredPaths },
      6,
      "success"
    );

    return {
      generation: this.ledger.generation,
      restoredPaths,
      candidateId: genEntry.candidateId,
    };
  }

  async stageTestAndPromote(
    relPath: string,
    content: string,
    reason = "Librarian live edit"
  ): Promise<{
    promoted: boolean;
    candidate: BlueGreenCandidate;
    generation?: number;
    backups?: string[];
  }> {
    const staged = this.stageChanges([{ path: relPath, content }], reason);
    const tested = await this.testCandidate(staged.id);
    if (tested.status !== "passed" || !tested.testReport?.passed) {
      return { promoted: false, candidate: tested };
    }
    const res = this.promoteCandidate(tested.id);
    return {
      promoted: true,
      candidate: res.candidate,
      generation: res.generation,
      backups: res.backups,
    };
  }
}

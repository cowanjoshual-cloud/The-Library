/* Human reading presentation for real Library shelf records.
   No record creation, rewriting, or invented content: only presentation. */

const TECHNICAL_HEADING = /^(?:\d+\.\s*)?(?:Network and Graph Linkages|Neural Network and Memory Weight Status|Contributing Folio References|Recalled Memory and Context Trails|Execution Narrative(?::.*)?)$/i;
const SKIP_LINE = /^(?:Entry File|Session Archive|Rollup claim filed|Pruned stale pages|Linked Folios)\s*:/i;
const MONTH_DAY = /^\d{4}-\d{2}-\d{2}$/;

function cleanInline(value) {
  let text = String(value ?? "").replace(/\s*↪.*$/g, "");
  text = text.replace(/!\[[^\]]*\]\([^)]*\)/g, "");
  text = text.replace(/\[([^\]]+)\]\([^)]*\)/g, (_, label) => isTechnical(label) ? "" : label);
  text = text.replace(/`([^`]*)`/g, (_, code) => isTechnical(code) ? "" : code);
  text = text.replace(/\bentry_\d{8}_\d{6}_[\w-]+/gi, "");
  text = text.replace(/\b[0-9a-f]{16,}\b/gi, "");
  text = text.replace(/(?:file:\/\/)?(?:\/home\/[^\s,)]+|library\/[\w./-]+\.(?:md|jsonl?|py))/gi, "");
  text = text.replace(/\[(?:LoRA eligible)\]/gi, "");
  text = text.replace(/^Pulse claim\s*:/i, "The Librarian’s pulse:");
  text = text.replace(/[*_~]/g, "");
  text = text.replace(/\s+([,.;:])/g, "$1").replace(/\(\s*\)/g, "");
  text = text.replace(/[ \t]{2,}/g, " ").trim();
  return text;
}

function isTechnical(value) {
  const s = String(value ?? "").trim();
  return /^entry_\d/i.test(s) || /^[0-9a-f]{12,}$/i.test(s) ||
    /(?:^|[\\/])(?:home|library)(?:[\\/]|$)/.test(s) ||
    /\.(?:md|jsonl?|py)(?:#.*)?$/i.test(s) ||
    /(?:identity|self_guide)_sha|claim_key|_idempotency_key/i.test(s);
}

function spacedWords(value) {
  return String(value ?? "")
    .replace(/[_-]+/g, " ")
    .replace(/\b(?:[0-9a-f]{8,}|\d{8})\b/gi, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function folioTitle(entry = {}) {
  let title = String(entry.title || entry.subject || "").trim();
  if (!title || /^entry_\d/i.test(title)) title = spacedWords(entry.fields?.slug || "Folio");
  title = title.replace(/^(?:Library Folio|Master Knowledge Folio)\s*:\s*/i, "");
  title = title.replace(/^Dossier\s*[—–-]\s*/i, "");
  title = title.replace(/\s+[—–-]\s+\d{4}-\d{2}-\d{2}\s*$/g, "").trim();

  const idle = title.match(/^Idle Initiative\s+\d{8}\s*(.*)$/i);
  if (idle) {
    const tail = idle[1];
    if (/^Look For A/i.test(tail)) return "Agent-memory research";
    if (/^Measure The Current/i.test(tail)) return "Evaluating the memory system";
    if (/^Review Memory Organization/i.test(tail)) return "Reviewing memory organization";
    if (/^Choose One Useful/i.test(tail)) return "A practical Library improvement";
    title = spacedWords(tail) || "The Librarian’s initiative";
  }
  if (entry.kind === "memory-event" && entry.summary) {
    const observation = cleanInline(entry.summary).split(/(?<=[.!?])\s+/)[0];
    if (observation) return observation.slice(0, 82);
    return "A memory observation";
  }
  if (entry.kind === "panel-trace") return `${spacedWords(title)} activity`;
  if (entry.kind === "soul-entry") return "The Librarian’s working notes";
  if (/^(?:propose|confirm|supersede|retract)\s*[—–-]/i.test(title)) return "A memory observation";
  return title || "Untitled folio";
}

export function folioDate(entry = {}) {
  const day = String(entry.day || entry.date || "").slice(0, 10);
  const time = String(entry.time || "").slice(0, 5);
  if (!MONTH_DAY.test(day)) return "";
  const parsed = new Date(`${day}T12:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return "";
  const readable = new Intl.DateTimeFormat("en-GB", {
    weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
  }).format(parsed);
  return time ? `${readable} · ${time}` : readable;
}

export function folioKind(entry = {}) {
  return ({
    folio: "Session folio", day: "Day book", dossier: "Task dossier",
    knowledge: "Knowledge page", letter: "Letter", project: "Project",
    "memory-event": "Memory observation", "panel-trace": "Panel history",
    "soul-doc": "Librarian’s writing", "soul-state": "Librarian’s journal",
    "soul-entry": "Librarian’s journal",
  })[entry.kind] || "Library folio";
}

export function folioStatus(entry = {}) {
  const status = String(entry.status || "").toLowerCase();
  return ({
    completed: "Completed", done: "Completed", failed: "Did not complete",
    active: "Active", pending: "Awaiting judgment", accepted: "Accepted",
    rejected: "Returned for revision",
  })[status] || "";
}

export function folioSummary(entry = {}) {
  const summary = String(entry.summary || entry.snippet || "").trim();
  if (!summary || summary.includes("|") || /^Library Folio:/i.test(summary)) return "";
  if (cleanInline(summary) === folioTitle(entry) || isTechnical(summary)) return "";
  return cleanInline(summary).slice(0, 240);
}

function readableRequest(value) {
  return String(value ?? "").split(/\n(?:Page excerpts|Previous results)\s*:/i)[0].trim();
}

function pushParagraph(blocks, buffer) {
  if (!buffer.length) return;
  const text = cleanInline(buffer.join(" "));
  if (text && !/^(?:The Library opened this entry|This section details how)/i.test(text)) {
    blocks.push({ type: "paragraph", text });
  }
  buffer.length = 0;
}

export function markdownBlocks(markdown, entry = {}) {
  const source = String(markdown ?? "").replace(/\nEvidence:\s*[\s\S]*$/i, "\n");
  const lines = source.replace(/\r/g, "").split("\n");
  const blocks = [];
  const paragraph = [];
  let skipSection = false;

  for (const raw of lines) {
    const line = raw.trim();
    const heading = line.match(/^(#{1,6})\s+(.+)$/);
    if (heading) {
      pushParagraph(blocks, paragraph);
      let text = cleanInline(heading[2]);
      if (/^Network and Graph Linkages$/i.test(text)) skipSection = true;
      skipSection = TECHNICAL_HEADING.test(text);
      if (skipSection || heading[1].length === 1) continue;
      text = text.replace(/^\d+\.\s*/, "")
        .replace(/^Initial Inquiry and Entry Objective$/i, "The request")
        .replace(/^Final Synthesis and Resolution$/i, "Resolution")
        .replace(/^Executive Knowledge Synthesis$/i, "Synthesis")
        .replace(/^Compiled Knowledge from Evidence$/i, "From the evidence");
      if (text && text.toLowerCase() !== folioTitle(entry).toLowerCase()) {
        blocks.push({ type: "heading", text });
      }
      continue;
    }
    if (skipSection || !line || /^---+$/.test(line) || /^\|/.test(line)) {
      pushParagraph(blocks, paragraph);
      continue;
    }
    if (SKIP_LINE.test(line.replace(/^[-*>\s]+/, "")) || /^(?:Compiled by|The Library opened this entry|This section details how)/i.test(cleanInline(line))) {
      pushParagraph(blocks, paragraph);
      continue;
    }
    const list = line.match(/^[-+]\s+(.+)$/) || line.match(/^\d+[.)]\s+(.+)$/);
    if (list) {
      pushParagraph(blocks, paragraph);
      const text = cleanInline(list[1]);
      if (!text || isTechnical(text)) continue;
      const previous = blocks[blocks.length - 1];
      if (previous?.type === "list") previous.items.push(text);
      else blocks.push({ type: "list", items: [text] });
      continue;
    }
    const quote = line.match(/^>\s?(.*)$/);
    if (quote) {
      pushParagraph(blocks, paragraph);
      const text = cleanInline(quote[1]).replace(/^User Input\s*:/i, "").trim();
      if (text) blocks.push({ type: "quote", text });
      continue;
    }
    if (/^[{[\]}]/.test(line) || isTechnical(line)) {
      pushParagraph(blocks, paragraph);
      continue;
    }
    paragraph.push(line);
  }
  pushParagraph(blocks, paragraph);
  return blocks;
}

function jsonBlocks(data, entry) {
  const blocks = [];
  const request = readableRequest(data.user_prompt || data.prompt || "");
  if (request) {
    blocks.push({ type: "heading", text: "The request" });
    request.split(/\n{2,}/).forEach((part) => {
      const text = cleanInline(part);
      if (text) blocks.push({ type: "quote", text });
    });
  }
  const prose = data.synthesis || data.final_answer || data.answer || data.body ||
    data.text || data.content || data.report || data.summary || data.result || "";
  if (typeof prose === "string" && prose.trim()) {
    const rendered = markdownBlocks(prose, entry);
    if ((data.synthesis || data.final_answer || data.answer) && rendered[0]?.type !== "heading") {
      blocks.push({ type: "heading", text: "Resolution" });
    } else if (!blocks.length && rendered[0]?.type !== "heading") {
      blocks.push({ type: "heading", text: "The account" });
    }
    blocks.push(...rendered);
  }
  return blocks;
}

export function folioBlocks(source = {}, entry = {}) {
  const data = source.data || source.record || null;
  let blocks = [];
  if (data && typeof data === "object" && !Array.isArray(data)) {
    blocks = jsonBlocks(data, entry);
  } else {
    const text = source.content ?? source.text ??
      (Array.isArray(source.lines) ? source.lines.join("\n") : "");
    blocks = markdownBlocks(text, entry);
  }
  if (!blocks.length) {
    blocks.push({ type: "paragraph", text: "No readable account was filed with this record." });
  }
  return blocks;
}

#!/usr/bin/env python3
"""Scan library/entries/*.md, extract title + first 200 chars of body,
flag pairs with >80% word overlap using difflib.SequenceMatcher.
Print duplicate pairs sorted by similarity (descending).
Exit 0 always."""

import glob
import os
import re
import sys
from difflib import SequenceMatcher

ENTRIES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "library", "entries")
BODY_SNIPPET_LEN = 200
SIMILARITY_THRESHOLD = 0.80


def extract_title_and_body(path: str):
    """Return (title_line, first_200_chars_of_body) from a markdown file."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return None, ""

    title = ""
    body_lines = []
    for line in lines:
        stripped = line.strip()
        # First non-empty line that looks like a heading or title
        if not title and stripped:
            # Remove markdown heading markers
            title = re.sub(r"^#+\s*", "", stripped)
            continue
        body_lines.append(line)

    body_text = "".join(body_lines).strip()
    snippet = body_text[:BODY_SNIPPET_LEN]
    return title, snippet


def tokenize(text: str) -> set:
    """Lowercase word tokens for overlap comparison."""
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def main():
    entries_dir = os.path.normpath(ENTRIES_DIR)
    md_files = sorted(glob.glob(os.path.join(entries_dir, "*.md")))

    if not md_files:
        print(f"No .md files found in {entries_dir}")
        return 0

    # Build fingerprints: (filename, title+snippet combined text)
    fingerprints = []
    for path in md_files:
        title, snippet = extract_title_and_body(path)
        if title is None:
            continue
        combined = f"{title} {snippet}"
        tokens = tokenize(combined)
        fingerprints.append((os.path.basename(path), combined, tokens))

    # Compare all pairs
    duplicates = []
    for i in range(len(fingerprints)):
        for j in range(i + 1, len(fingerprints)):
            name_a, text_a, tokens_a = fingerprints[i]
            name_b, text_b, tokens_b = fingerprints[j]

            # Use SequenceMatcher on the combined text
            ratio = SequenceMatcher(None, text_a, text_b).ratio()

            # Also compute word-overlap (Jaccard) as secondary metric
            if tokens_a and tokens_b:
                jaccard = len(tokens_a & tokens_b) / len(tokens_a | tokens_b)
            else:
                jaccard = 0.0

            if ratio > SIMILARITY_THRESHOLD or jaccard > SIMILARITY_THRESHOLD:
                duplicates.append((name_a, name_b, ratio, jaccard))

    # Sort by similarity descending
    duplicates.sort(key=lambda x: x[2], reverse=True)

    if not duplicates:
        print(f"No duplicate pairs found (>{SIMILARITY_THRESHOLD:.0%} similarity) "
              f"among {len(md_files)} folios.")
    else:
        print(f"Found {len(duplicates)} duplicate pair(s) among {len(md_files)} folios:\n")
        for name_a, name_b, ratio, jaccard in duplicates:
            print(f"  Similarity: {ratio:.2%} (Jaccard: {jaccard:.2%})")
            print(f"    A: {name_a}")
            print(f"    B: {name_b}")
            print()

    return 0


if __name__ == "__main__":
    sys.exit(main())

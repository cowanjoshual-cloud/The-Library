#!/usr/bin/env python3
"""Scan library/entries/*.md and print a sorted stats table."""
import os, re, sys

ENTRIES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'library', 'entries')

def extract_title(path):
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            for line in f:
                m = re.match(r'^#\s+(.+)', line)
                if m:
                    return m.group(1).strip()
    except Exception:
        pass
    return '(no title)'

def main():
    entries_dir = os.path.normpath(ENTRIES_DIR)
    if not os.path.isdir(entries_dir):
        print(f'ERROR: {entries_dir} not found', file=sys.stderr)
        sys.exit(1)

    rows = []
    for name in sorted(os.listdir(entries_dir)):
        if not name.endswith('.md'):
            continue
        path = os.path.join(entries_dir, name)
        size = os.path.getsize(path)
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            word_count = len(f.read().split())
        title = extract_title(path)
        rows.append((name, title, word_count, size))

    # Sort by filename for stable output
    rows.sort(key=lambda r: r[0])

    # Print table
    hdr = f"{'File':<72} {'Title':<40} {'Words':>8} {'Bytes':>10}"
    sep = '-' * len(hdr)
    print(hdr)
    print(sep)
    for name, title, wc, sz in rows:
        # Truncate long titles
        t = title[:37] + '...' if len(title) > 40 else title
        print(f'{name:<72} {t:<40} {wc:>8} {sz:>10}')
    print(sep)
    print(f'Total: {len(rows)} folio(s), {sum(r[2] for r in rows)} words, {sum(r[3] for r in rows)} bytes')

if __name__ == '__main__':
    main()

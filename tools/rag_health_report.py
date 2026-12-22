#!/usr/bin/env python3
"""RAG health report for document_rag.sqlite3."""
import sqlite3
import sys

DB = '/home/operator/library_project/library/document_rag.sqlite3'

def main():
    conn = sqlite3.connect(DB)
    cur = conn.cursor()

    # 1. PRAGMA integrity_check
    print('=== PRAGMA integrity_check ===')
    rows = cur.execute('PRAGMA integrity_check').fetchall()
    for row in rows:
        print(row[0])

    # 2. Total document and chunk counts
    docs_count = cur.execute('SELECT COUNT(*) FROM documents').fetchone()[0]
    chunks_count = cur.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
    print(f'\n=== Counts ===')
    print(f'Documents: {docs_count}')
    print(f'Chunks: {chunks_count}')

    # 3. Orphan documents (no chunks)
    orphan_docs = cur.execute('''
        SELECT d.path, d.title FROM documents d
        LEFT JOIN chunks ch ON ch.path = d.path
        WHERE ch.id IS NULL
    ''').fetchall()
    print(f'\n=== Orphan documents (0 chunks): {len(orphan_docs)} ===')
    for o in orphan_docs[:20]:
        print(o)
    if len(orphan_docs) > 20:
        print(f'... and {len(orphan_docs) - 20} more')

    # 4. Orphan chunks (no document)
    orphan_chunks = cur.execute('''
        SELECT ch.id, ch.path, ch.ordinal FROM chunks ch
        LEFT JOIN documents d ON d.path = ch.path
        WHERE d.path IS NULL
    ''').fetchall()
    print(f'\n=== Orphan chunks (no matching document): {len(orphan_chunks)} ===')
    for o in orphan_chunks[:20]:
        print(o)
    if len(orphan_chunks) > 20:
        print(f'... and {len(orphan_chunks) - 20} more')

    # 5. Duplicate (path, ordinal) pairs
    dupes = cur.execute('''
        SELECT path, ordinal, COUNT(*) as cnt FROM chunks
        GROUP BY path, ordinal HAVING cnt > 1
    ''').fetchall()
    print(f'\n=== Duplicate (path, ordinal) pairs: {len(dupes)} ===')
    for d in dupes[:20]:
        print(d)
    if len(dupes) > 20:
        print(f'... and {len(dupes) - 20} more')

    conn.close()
    print('\n=== Done ===')

if __name__ == '__main__':
    main()

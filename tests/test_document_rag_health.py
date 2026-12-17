"""Health checks for the document RAG SQLite database (read-only)."""
import os
import sqlite3

import pytest

DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "library",
    "document_rag.sqlite3",
)


@pytest.fixture()
def ro_conn():
    """Open the RAG database in read-only mode; close after test."""
    assert os.path.isfile(DB_PATH), f"RAG database not found at {DB_PATH}"
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    yield conn
    conn.close()


def test_pragma_integrity_check(ro_conn):
    """PRAGMA integrity_check must return 'ok'."""
    result = ro_conn.execute("PRAGMA integrity_check;").fetchone()[0]
    assert result == "ok", f"Integrity check failed: {result}"


def test_documents_and_chunks_nonzero(ro_conn):
    """Both documents and chunks tables must have at least one row."""
    doc_count = ro_conn.execute("SELECT COUNT(*) FROM documents;").fetchone()[0]
    chunk_count = ro_conn.execute("SELECT COUNT(*) FROM chunks;").fetchone()[0]
    assert doc_count > 0, "No documents in the RAG index"
    assert chunk_count > 0, "No chunks in the RAG index"


def test_no_documents_lacking_chunks(ro_conn):
    """Every document must have at least one associated chunk."""
    orphans = ro_conn.execute(
        "SELECT d.path FROM documents d "
        "LEFT JOIN chunks c ON c.path = d.path "
        "WHERE c.path IS NULL;"
    ).fetchall()
    assert len(orphans) == 0, (
        f"{len(orphans)} document(s) have zero chunks: "
        + ", ".join(row[0] for row in orphans[:10])
    )


def test_sample_search_returns_results(ro_conn):
    """A basic keyword search must return at least one chunk."""
    rows = ro_conn.execute(
        "SELECT c.path, c.title FROM chunks c WHERE c.body LIKE '%library%' LIMIT 5;"
    ).fetchall()
    assert len(rows) > 0, "Sample search for 'library' returned no results"

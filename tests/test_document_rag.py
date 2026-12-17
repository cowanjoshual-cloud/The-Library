from document_rag import DocumentRAG


def test_index_search_and_update_with_provenance(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    storage = project / "library"
    source = project / "notes.md"
    source.write_text("# Orchard\nThe silver orchard contains pears and apples.", encoding="utf-8")

    rag = DocumentRAG(str(project), str(storage))
    result = rag.refresh()
    assert result["errors"] == 0

    hits = rag.search("silver orchard pears")
    assert hits
    assert hits[0]["path"] == str(source.resolve())
    assert "silver orchard" in hits[0]["text"].lower()
    assert "chunk_index" in hits[0]

    source.write_text("# Orchard\nThe blue orchard contains cherries.", encoding="utf-8")
    rag.refresh()
    hits = rag.search("blue orchard cherries")
    assert hits and "cherries" in hits[0]["text"].lower()
    assert not rag.search("silver orchard pears")


def test_added_source_is_persistent_and_removal_respects_overlapping_roots(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    storage = project / "library"
    docs = project / "docs"
    docs.mkdir()
    in_base = docs / "shared.md"
    in_base.write_text("The quartz archive records a shared root.", encoding="utf-8")

    external = tmp_path / "external"
    external.mkdir()
    out_base = external / "separate.md"
    out_base.write_text("The amber archive belongs to an added root.", encoding="utf-8")

    rag = DocumentRAG(str(project), str(storage))
    rag.refresh()
    assert rag.add_root(str(docs))["status"] == "success"
    assert rag.add_root(str(external))["status"] == "success"
    rag.refresh([str(external)])

    assert rag.search("amber archive")
    assert rag.remove_root(str(docs))["status"] == "success"
    assert rag.search("quartz archive")  # still covered by the project base root
    assert rag.remove_root(str(external))["status"] == "success"
    assert not rag.search("amber archive")

    reopened = DocumentRAG(str(project), str(storage))
    assert str(external.resolve()) not in [item["path"] for item in reopened.list_roots()]

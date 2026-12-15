"""Knowledge-page governance, id canonicalisation, listings, communities and ledger bounds."""

from __future__ import annotations

import pytest

from unimem import communities, entity_store, hierarchical, knowledge_pages, memory_control, sagas, session_ledger, wiki


def _wiki_page(root):
    fact = hierarchical.add_fact(root, "Office is Tokyo", scopes=["project:test"])[0]
    registration = wiki.register(root, "company/office", "Where?", [fact.id], context=["project:test"])
    wiki.refresh(root, registration["id"])
    return registration


def test_public_writes_cannot_forge_bindings_or_edit_or_delete_governed_pages(tmp_path):
    root = str(tmp_path)
    registration = _wiki_page(root)
    page = knowledge_pages.get_page(root, "company/office")
    with pytest.raises(TypeError):
        knowledge_pages.update_page(root, "company/office", "Office is Mars", source_binding=page.source_binding)
    for kwargs in ({"content": "Office is Mars"}, {"content": page.content, "title": "Forged"}):
        with pytest.raises(knowledge_pages.GovernedPageError):
            knowledge_pages.update_page(root, "company/office", **kwargs)
    forged = {"sources": registration["data"]["sources"], "scopes": ["project:other"], "source_digest": "x"}
    with pytest.raises(PermissionError):
        knowledge_pages._write_page(root, "company/office", "Mars", "", None, None, False, "x", "", forged)
    with pytest.raises(knowledge_pages.GovernedPageError):
        knowledge_pages.delete_page(root, "company/office")
    assert knowledge_pages.get_page(root, "company/office").content == page.content
    assert knowledge_pages.update_page(root, "company/office", "Mars", dry_run=True)["changed"]


def test_registered_slug_cannot_be_preempted_by_an_unbound_page(tmp_path):
    root = str(tmp_path)
    fact = hierarchical.add_fact(root, "Office is Tokyo", scopes=["project:test"])[0]
    wiki.register(root, "company/office", "Where?", [fact.id], context=["project:test"])
    with pytest.raises(knowledge_pages.GovernedPageError):
        knowledge_pages.update_page(root, "company/office", "Office is Mars")


def test_duplicate_scope_labels_reuse_one_registration(tmp_path):
    root = str(tmp_path)
    fact = hierarchical.add_fact(root, "Office is Tokyo", scopes=["project:test"])[0]
    first = wiki.register(root, "company/office", "Where?", [fact.id], context=["project:test"])
    wiki.refresh(root, first["id"])
    second = wiki.register(root, "company/office", "Where?", [fact.id], context=["project:test", "project:test"])
    assert second["id"] == first["id"]
    assert len(memory_control.records(root, "wiki")) == 1
    wiki.refresh(root, second["id"])
    assert "Tokyo" in knowledge_pages.get_page(root, "company/office").content


def test_page_ids_are_canonical_and_never_share_storage(tmp_path):
    root = str(tmp_path)
    knowledge_pages.update_page(root, "foo/bar", "nested")
    knowledge_pages.update_page(root, "foo__bar", "flat")
    assert knowledge_pages.get_page(root, "foo/bar").content == "nested"
    assert knowledge_pages.get_page(root, "foo_bar").content == "flat"
    assert sorted(p.slug for p in knowledge_pages.list_pages(root)) == ["foo/bar", "foo_bar"]
    assert knowledge_pages._sanitize_slug("foo_/bar") == knowledge_pages._sanitize_slug("foo/_bar") == "foo/bar"


def test_expected_version_is_enforced_for_missing_and_deleted_pages(tmp_path):
    root = str(tmp_path)
    with pytest.raises(knowledge_pages.VersionConflictError):
        knowledge_pages.update_page(root, "notes", "x", expected_version=3)
    knowledge_pages.update_page(root, "notes", "x", expected_version=0)
    assert knowledge_pages.delete_page(root, "notes")
    with pytest.raises(knowledge_pages.VersionConflictError):
        knowledge_pages.update_page(root, "notes", "y", expected_version=1)
    assert knowledge_pages.update_page(root, "notes", "y", expected_version=0)["version"] == 1


def test_listings_sort_before_limit_and_honour_zero(tmp_path):
    root = str(tmp_path)
    for slug in ("a", "b", "c"):
        knowledge_pages.update_page(root, slug, slug)
    assert [p.slug for p in knowledge_pages.list_pages(root, limit=1)] == ["c"]
    assert knowledge_pages.list_pages(root, limit=0) == []
    for saga_id in ("index-rebuild", "zeta", "alpha"):
        sagas.create_saga(root, saga_id, saga_id)
    assert {s.id for s in sagas.list_sagas(root)} == {"index-rebuild", "zeta", "alpha"}
    assert [s.id for s in sagas.list_sagas(root, limit=1)] == ["alpha"]
    assert sagas.list_sagas(root, limit=0) == []


def test_date_only_until_includes_the_whole_day(tmp_path):
    root = str(tmp_path)
    entry = session_ledger.record_usage(root, "s1", "m", 10, 5, cost_usd=0.0)
    day = entry.timestamp[:10]
    assert session_ledger.overall_ledger_summary(root, since=day, until=day)["call_count"] == 1
    assert session_ledger.overall_ledger_summary(root, until="2000-01-01")["call_count"] == 0


def _isolated(monkeypatch, ids, entities=None):
    nodes = {i: {"id": i, "kind": "fact", "title": i, "tags": [], "source_traces": [], "text": i} for i in ids}
    monkeypatch.setattr(communities, "_load_nodes", lambda _root: nodes)
    monkeypatch.setattr(entity_store, "load_entities", lambda _root: entities or {})
    return nodes


def test_community_slug_collisions_keep_both_pages_and_exact_lookup(tmp_path, monkeypatch):
    root = str(tmp_path)
    _isolated(monkeypatch, ["a_b", "a-b"])
    groups = communities.build_communities(root)
    assert set(groups) == {"a_b", "a-b"}
    assert {c["name"] for c in communities.list_communities(root)} == {"a_b", "a-b"}
    assert communities.get_community(root, "a_b")["name"] == "a_b"
    assert communities.get_community(root, "a-b")["name"] == "a-b"
    assert communities.get_community(root, "A B") is None


def test_community_clique_work_is_bounded(tmp_path, monkeypatch):
    ids = [f"n{i:03d}" for i in range(300)]
    entities = {"all": {"memory_ids": ids}, "pair": {"memory_ids": ids[:2]}}
    nodes = _isolated(monkeypatch, ids, entities)
    monkeypatch.setattr(communities, "MAX_EDGE_PAIRS", 10)
    adj = communities._build_adjacency(str(tmp_path), nodes)
    assert adj["n000"] == ["n001"] and adj["n002"] == []

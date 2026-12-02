"""Storage-layer authority, admission and robustness regressions."""

from __future__ import annotations

import hashlib

import pytest

from unimem import compression, hierarchical, kv_capsules, memory_authority, tiering, trace_io


def _proposal(root):
    tid = trace_io.read(trace_io.write_new(root, title="case", context="release", solution="step", tags=["t"]))[0]["id"]
    return compression.propose(
        root,
        "Follow verified release steps",
        level="episode",
        sources=[tid],
        actor="author",
        applies_when="release",
        do_not_apply_when="other",
    )


def _run(root, experiment, helps):
    for _ in range(experiment["trials"]):
        trial = compression.next_trial(root, experiment["id"])
        compression.outcome(root, trial["id"], float((trial["arm"] == "candidate") == helps))


def test_compression_trials_require_the_operator(tmp_path):
    root = str(tmp_path)
    row = _proposal(root)
    experiment = compression.register(root, row["id"], trials=90, seed="fixed")
    trial = compression.next_trial(root, experiment["id"])
    with memory_authority.writer("mallory", "external"):
        with pytest.raises(PermissionError):
            compression.next_trial(root, experiment["id"])
        with pytest.raises(PermissionError):
            compression.outcome(root, trial["id"], 1.0)
    # A non-operator row signed directly into the log does not count as evidence.
    with memory_authority.writer("mallory", "external"):
        compression._append(root, {"id": trial["id"], "event": "outcome", "value": 1.0})
    assert not any(r["event"] == "outcome" for r in compression._events(root))


def test_hurts_veto_covers_experiments_on_the_admitted_revision(tmp_path):
    root = str(tmp_path)
    row = _proposal(root)
    good = compression.register(root, row["id"], trials=300, seed="good")
    bad = compression.register(root, row["id"], trials=300, seed="bad")
    _run(root, good, True)
    _run(root, bad, False)
    assert compression.evaluate(root, bad["id"])["verdict"] == "HURTS"
    compression.review(root, row["id"], good["id"], actor="reviewer", expected_revision=row["revision"])
    assert compression.active(root) == []


MODEL = hashlib.sha256(b"audit-model").hexdigest()


def test_capsule_eviction_requires_the_operator(tmp_path):
    root = str(tmp_path)
    memory = hierarchical.append_facts(root, [{"statement": "Use the padded tray."}])[0][0]
    kv_capsules.build(root, memory.id, MODEL, b"kv", promotion_score=1, promotion_threshold=0.5)
    with memory_authority.writer("mallory", "external"), pytest.raises(PermissionError):
        kv_capsules.evict(root, memory.id, reason="erase")
    assert kv_capsules.get(root, memory.id, MODEL) == b"kv"


def test_disk_capsule_tier_is_bounded(tmp_path):
    pool = kv_capsules.DiskPool(str(tmp_path), max_entries=1)
    pool.put("a" * 64, b"x")
    pool.put("a" * 64, b"y")
    with pytest.raises(ValueError, match="budget"):
        pool.put("b" * 64, b"z")
    pool.delete("a" * 64)
    pool.put("b" * 64, b"z")


def test_warm_admits_each_cold_object_separately(tmp_path, monkeypatch):
    monkeypatch.setattr("os.fsync", lambda _: None)
    root = str(tmp_path)
    facts = [
        {"statement": "Inspect wrist current.", "scopes": ["site:a"]},
        {"statement": "Oil joints.", "scopes": ["site:a"]},
    ]
    live, gone = (fact for fact, _ in hierarchical.append_facts(root, facts))
    tiering.configure(root, "robot-a", region="eu", allowed_regions=["eu"], cold_region="eu", scopes=["site:a"])
    for identity, source in (("live", live.id), ("gone", gone.id)):
        tiering.put(root, "robot-a", identity, {"id": identity}, region="eu", sources=[source], context=["site:a"])
    tiering.hibernate(root, "robot-a", region="eu", context=["site:a"])
    hierarchical.forget_fact(root, gone.id)
    assert tiering.get(root, "robot-a", "live", region="eu", context=["site:a"]) == {"id": "live"}
    assert tiering.warm(root, "robot-a", region="eu", context=["site:a"])["still_cold"] == 1
    assert len(tiering._state(root, "robot-a")["payloads"]) == 1
    hierarchical.forget_fact(root, gone.id, undo=True)
    assert tiering.warm(root, "robot-a", region="eu", context=["site:a"])["state"] == "hot"
    assert tiering.get(root, "robot-a", "gone", region="eu", context=["site:a"]) == {"id": "gone"}
    assert not list((tmp_path / "memory" / "tier-cold").rglob("*.json"))

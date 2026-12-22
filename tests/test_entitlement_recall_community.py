"""Recall and completion-wrappers must work in the community edition.

Regression coverage for the live-deployment defect where the compiled community
image hard-failed every `/v1/memory/reflect` (and the SDK completion wrappers)
because the Enterprise-only signed assurance receipt was recorded
unconditionally. Community keeps the full measurement loop; only the signed,
replayable assurance evidence requires a license.
"""

from __future__ import annotations

import pytest

from unimem import _vendor_key, entitlements, holdout_io, memory_control


@pytest.fixture(autouse=True)
def _enforced_community(monkeypatch, tmp_path):
    """Simulate the compiled community build: enforcement on, no license."""
    for name in ("UNIMEM_LICENSE_KEY", "UNIMEM_LICENSE_FILE", "UNIMEM_LICENSE_PUBLIC_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("UNIMEM_ENFORCE_ENTITLEMENTS", "1")
    monkeypatch.setattr(_vendor_key, "VENDOR_LICENSE_PUBLIC_KEY", "")
    entitlements._CACHE.clear()
    yield
    entitlements._CACHE.clear()


def test_community_reflect_returns_memory_without_assurance_receipts(tmp_path):
    root = str(tmp_path / "store")
    from unimem import additive_extract

    additive_extract.extract(root, "always pin exact dependency versions", local=True)
    # The measurement loop deliberately withholds a random ~10% of memories per
    # occasion (working as designed); pin the rate at zero so this test measures
    # only the entitlement behavior it is written for.
    holdout_io.configure(root, rate=0)
    result = memory_control.reflect(root, "pin exact dependency versions", budget=400)
    assert "pin exact dependency versions" in result["context"]
    assert result["occasion_id"]


def test_community_reflect_writes_no_signed_receipt_but_keeps_occasion_record(tmp_path):
    root = str(tmp_path / "store")
    from unimem import additive_extract, assurance

    additive_extract.extract(root, "drain the queue before rotating keys", local=True)
    holdout_io.configure(root, rate=0)
    result = memory_control.reflect(root, "drain the queue before rotating keys", budget=400)
    assert result["evidence"], "community recall must return the stored evidence"
    # No signed assurance receipt exists in community mode...
    with pytest.raises(FileNotFoundError):
        assurance.recall(root, result["occasion_id"])
    # ...but the unsigned measurement-loop occasion record does.
    import os

    from unimem import paths

    queries = os.path.join(paths.memory_dir(root), "queries.jsonl")
    with open(queries, encoding="utf-8") as fh:
        assert result["occasion_id"] in fh.read()


def test_assurance_receipt_still_recorded_when_entitled(tmp_path, monkeypatch):
    # Source checkout without enforcement allows everything: receipts recorded.
    monkeypatch.delenv("UNIMEM_ENFORCE_ENTITLEMENTS", raising=False)
    entitlements._CACHE.clear()
    root = str(tmp_path / "store")
    from unimem import additive_extract, assurance

    additive_extract.extract(root, "verify the owner before refunding", local=True)
    holdout_io.configure(root, rate=0)
    result = memory_control.reflect(root, "verify the owner before refunding", budget=400)
    receipt = assurance.recall(root, result["occasion_id"])
    assert receipt["id"] == result["occasion_id"]

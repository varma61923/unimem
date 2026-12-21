from __future__ import annotations

import os
import time

import pytest

from unimem import paths


class TestWarnIfImplicitCwdStoreMatchesResolveRootTruthiness:
    def test_an_empty_explicit_falls_through_like_none(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("UNIMEM_ROOT", raising=False)
        monkeypatch.delenv("JUSTDOIT_ROOT", raising=False)

        resolved_empty = paths.resolve_root("")
        resolved_none = paths.resolve_root(None)
        assert resolved_empty == resolved_none

        paths.warn_if_implicit_cwd_store("")
        warned_for_empty = "no store found" in capsys.readouterr().err

        paths.warn_if_implicit_cwd_store(None)
        warned_for_none = "no store found" in capsys.readouterr().err

        assert warned_for_empty == warned_for_none is True

    def test_a_real_explicit_dest_never_warns(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        paths.warn_if_implicit_cwd_store(str(tmp_path / "somewhere"))
        assert capsys.readouterr().err == ""

    def test_an_existing_store_in_cwd_does_not_warn(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("UNIMEM_ROOT", raising=False)
        monkeypatch.delenv("JUSTDOIT_ROOT", raising=False)
        os.makedirs(os.path.join(str(tmp_path), "memory"), exist_ok=True)

        paths.warn_if_implicit_cwd_store(None)
        assert capsys.readouterr().err == ""


@pytest.mark.skipif(os.name != "nt", reason="Windows extended-length path normalization")
def test_extended_length_realpaths_still_compare_within_their_boundary(tmp_path, monkeypatch):
    candidate = os.path.join(str(tmp_path), "memory", "journal.jsonl")
    realpath = os.path.realpath
    expected = realpath(candidate)

    def extended_candidate(path):
        resolved = realpath(path)
        if os.path.abspath(path) == os.path.abspath(candidate):
            return "\\\\?\\" + resolved
        return resolved

    monkeypatch.setattr(os.path, "realpath", extended_candidate)
    assert paths.enforce_boundary(str(tmp_path), candidate) == expected


def test_file_cache_identity_tracks_restored_mtime_edits_and_directories(tmp_path):
    leaf = tmp_path / "source.bin"
    leaf.write_bytes(b"first")
    before_stat = os.stat(leaf)
    before = paths.file_cache_identity(str(leaf))
    assert before[:3] == (before_stat.st_dev, before_stat.st_ino, before_stat.st_mtime_ns)
    assert before[4] == before_stat.st_size
    assert paths.file_cache_identity(str(tmp_path))[4] == os.stat(tmp_path).st_size

    time.sleep(0.02)
    leaf.write_bytes(b"secnd")
    os.utime(leaf, ns=(before_stat.st_atime_ns, before_stat.st_mtime_ns))
    after = paths.file_cache_identity(str(leaf))
    assert after[:3] == before[:3] and after[4] == before[4]
    assert after[3] != before[3]

    with pytest.raises(FileNotFoundError):
        paths.file_cache_identity(str(tmp_path / "missing"))


@pytest.mark.skipif(os.name != "nt", reason="Windows directory junction reparse semantics")
def test_file_cache_identity_follows_windows_reparse_targets(tmp_path):
    import subprocess

    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "junction"
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, text=True, check=False
    )
    if result.returncode:
        pytest.skip("directory junction creation is unavailable")
    identity = paths.file_cache_identity(str(link))
    stat = os.stat(str(link))
    assert identity[0] == stat.st_dev and identity[1] == stat.st_ino


def test_file_cache_identity_keeps_a_pinned_stat_generation_during_replacement(tmp_path):
    first = tmp_path / "first.bin"
    second = tmp_path / "second.bin"
    target = tmp_path / "target.bin"
    first.write_bytes(b"one")
    second.write_bytes(b"two")
    os.replace(first, target)
    pinned = os.stat(target)
    os.replace(second, target)

    identity = paths.file_cache_identity(str(target), pinned)
    current = os.stat(target)
    assert identity[:2] == (pinned.st_dev, pinned.st_ino)
    assert identity[:2] != (current.st_dev, current.st_ino)

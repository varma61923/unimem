"""`unimem init`/`up` honor the store-resolution contract: --dest, then
$UNIMEM_ROOT, then the current directory.

Regression coverage for the shipped-container defect: Dockerfile.local sets
UNIMEM_ROOT=/data, yet init scaffolded into the process cwd (read-only inside
the container) because --dest defaulted to "." and bypassed resolve_root.
"""

import os

from unimem.cli import main


def test_init_honors_unimem_root_when_dest_omitted(tmp_path, monkeypatch):
    target = tmp_path / "env-store"
    target.mkdir()
    monkeypatch.setenv("UNIMEM_ROOT", str(target))
    monkeypatch.chdir(tmp_path)  # cwd differs from the env root on purpose
    assert main(["init"]) == 0
    assert os.path.isdir(os.path.join(str(target), "memory"))


def test_init_explicit_dest_wins_over_unimem_root(tmp_path, monkeypatch):
    env_target = tmp_path / "env-store"
    env_target.mkdir()
    explicit = tmp_path / "explicit-store"
    monkeypatch.setenv("UNIMEM_ROOT", str(env_target))
    assert main(["init", "--dest", str(explicit)]) == 0
    assert os.path.isdir(os.path.join(str(explicit), "memory"))
    assert not os.path.isdir(os.path.join(str(env_target), "memory"))


def test_init_falls_back_to_cwd_without_env(tmp_path, monkeypatch):
    monkeypatch.delenv("UNIMEM_ROOT", raising=False)
    monkeypatch.delenv("JUSTDOIT_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    assert os.path.isdir(os.path.join(str(tmp_path), "memory"))

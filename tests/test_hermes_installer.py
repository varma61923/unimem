"""python -m unimem_hermes install/uninstall/status manages the copy Hermes scans.

Regression coverage for the install-path defect: pip entry points are never
scanned by Hermes for memory providers — discovery only reads
$HERMES_HOME/plugins/<name>/. The installer is the bridge pip cannot be.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_main():
    path = ROOT / "distribution" / "hermes" / "unimem_hermes" / "__main__.py"
    spec = importlib.util.spec_from_file_location("unimem_hermes_main_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


installer = _load_main()


def test_install_copies_exactly_the_files_hermes_scans(tmp_path):
    home = tmp_path / "hermes-home"
    target = installer.install(home)
    assert target == home / "plugins" / "unimem"
    init = target / "__init__.py"
    assert init.exists() and (target / "plugin.yaml").exists()
    # The discovery heuristic is a text scan of the first 8 KiB of __init__.py
    # for "register_memory_provider" or "MemoryProvider" — the copy must satisfy it.
    head = init.read_text(errors="replace")[:8192]
    assert "register_memory_provider" in head or "MemoryProvider" in head


def test_install_is_idempotent_and_overwrites_stale_copies(tmp_path):
    home = tmp_path / "hermes-home"
    target = installer.install(home)
    (target / "__init__.py").write_text("stale")
    installer.install(home)
    assert (target / "__init__.py").read_text() != "stale"


def test_status_reports_the_three_states(tmp_path):
    home = tmp_path / "hermes-home"
    assert "not installed" in installer.status(home)
    installer.install(home)
    assert "installed at" in installer.status(home)
    (installer._target(home) / "plugin.yaml").unlink()
    assert "incomplete" in installer.status(home)


def test_uninstall_removes_the_copy_and_reports_absence(tmp_path):
    home = tmp_path / "hermes-home"
    assert installer.uninstall(home) is False
    installer.install(home)
    assert installer.uninstall(home) is True
    assert not installer._target(home).exists()


def test_cli_dispatch(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(installer, "_hermes_home", lambda: tmp_path)
    assert installer.main(["install"]) == 0
    assert installer.main(["status"]) == 0
    assert "installed" in capsys.readouterr().out
    assert installer.main(["uninstall"]) == 0
    assert installer.main(["uninstall"]) == 1  # second time: nothing to remove
    assert installer.main(["bogus"]) == 2

"""Tests for native compilation discovery, stripping, source-leak auditing, and binary auditing."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import compile_extensions as ce


def test_discover_and_strip_python_sources_keeps_shims_and_data_assets(tmp_path):
    pkg = tmp_path / "unimem"
    (pkg / "commands").mkdir(parents=True)
    (pkg / "__pycache__").mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__main__.py").write_text("from unimem.cli import main\nmain()\n", encoding="utf-8")
    (pkg / "secret_engine.py").write_text("SECRET_FORMULA = 42\n", encoding="utf-8")
    (pkg / "secret_engine.c").write_text("/* generated C */\n", encoding="utf-8")
    (pkg / "secret_engine.cpython-314-x86_64-linux-gnu.so").write_bytes(b"\x7fELF")
    (pkg / "commands" / "query_cmd.py").write_text("def run(): pass\n", encoding="utf-8")
    (pkg / "commands" / "query_cmd.cpython-314-x86_64-linux-gnu.so").write_bytes(b"\x7fELF")
    (pkg / "schema.json").write_text("{}\n", encoding="utf-8")
    (pkg / "__pycache__" / "secret_engine.cpython-314.pyc").write_bytes(b"pyc")

    discovered = ce.discover_modules(pkg)
    dotted = [name for name, _, _ in discovered]
    assert dotted == ["unimem.commands.query_cmd", "unimem.secret_engine"]

    violations = ce.audit_no_source([pkg])
    assert any("uncompiled Python source" in v and "secret_engine.py" in v for v in violations)
    assert any("__pycache__" in v for v in violations)
    assert any("secret_engine.c" in v for v in violations)

    ce.strip_python_sources(pkg, [path for _, path, _ in discovered])
    assert ce.audit_no_source([pkg]) == []
    assert (pkg / "__init__.py").is_file()
    assert (pkg / "__main__.py").is_file()
    assert (pkg / "schema.json").is_file()
    assert (pkg / "secret_engine.cpython-314-x86_64-linux-gnu.so").is_file()
    assert not (pkg / "secret_engine.py").exists()


def test_trampoline_staging_moves_source_out_and_passes_no_source_audit(tmp_path):
    pkg = tmp_path / "hub"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "manage.py").write_text("SECRET_LOGIC = 'hidden'\ndef main(): return 0\n", encoding="utf-8")

    discovered = ce.discover_modules(pkg, keep_trampolines=frozenset({"manage.py"}))
    assert discovered[0][0] == "hub._manage_ext"
    targets = ce.stage_trampolines(discovered)
    assert targets == [("hub._manage_ext", pkg / "_manage_ext.py")]
    assert "SECRET_LOGIC" not in (pkg / "manage.py").read_text(encoding="utf-8")
    assert "SECRET_LOGIC" in (pkg / "_manage_ext.py").read_text(encoding="utf-8")

    ce.strip_python_sources(pkg, [path for _, path in targets])
    assert ce.audit_no_source([pkg]) == []
    assert (pkg / "manage.py").is_file()


def test_audit_binary_rejects_pyinstaller_and_non_native_scripts(tmp_path):
    script = tmp_path / "fake.sh"
    script.write_text("#!/bin/sh\necho secret\n", encoding="utf-8")
    assert ce.audit_binary(script)

    pyinstaller_bin = tmp_path / "pyinstaller-elf"
    pyinstaller_bin.write_bytes(b"\x7fELF" + b"\x00" * 128 + b"PYZ\x00" + b"bytecode")
    violations = ce.audit_binary(pyinstaller_bin)
    assert any("PyInstaller" in v for v in violations)

    native_elf = tmp_path / "native-elf"
    native_elf.write_bytes(b"\x7fELF" + b"\x02\x01\x01" + b"\x00" * 128)
    assert ce.audit_binary(native_elf) == []


def test_cli_check_no_source_and_nuitka_invocation(tmp_path, monkeypatch):
    pkg = tmp_path / "hub"
    (pkg / "alembic" / "versions").mkdir(parents=True)
    (pkg / "alembic" / "versions" / "001.py").write_text("# migration\n", encoding="utf-8")
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "billing.py").write_text("PRICE = 10\n", encoding="utf-8")

    assert ce.main(["check-no-source", str(pkg)]) == 1

    calls: list[list[str]] = []
    monkeypatch.setattr(subprocess, "run", lambda cmd, check: calls.append(cmd))
    built = ce.build_nuitka_extensions(pkg, [("hub.billing", pkg / "billing.py")], strip_symbols=False)
    assert built == [pkg / "billing.py"]
    assert "--module" in calls[0] and "--python-flag=no_docstrings" in calls[0]

    ce.strip_python_sources(pkg, built)
    assert ce.main(["check-no-source", str(pkg)]) == 0


def test_shim_size_limit_rejects_implementation_in_package_facades(tmp_path):
    pkg = tmp_path / "unimem"
    pkg.mkdir()
    oversized = "# facade\n" + ("# implementation detail\n" * 200)
    (pkg / "__init__.py").write_text(oversized, encoding="utf-8")
    assert any("oversized uncompiled Python shim" in v for v in ce.audit_no_source([pkg]))


def test_shipped_package_facades_stay_below_the_compiled_shim_limit():
    root = Path(__file__).resolve().parent.parent
    offenders = []
    for package in (root / "unimem", root / "hub"):
        for path in package.rglob("__init__.py"):
            if "__pycache__" not in path.parts and path.stat().st_size > ce.MAX_SHIM_BYTES:
                offenders.append(str(path.relative_to(root)))
    assert not offenders


def test_every_engine_module_loaded_by_path_or_run_as_a_script_gets_a_trampoline():
    """A compiled extension cannot be run as `__main__` or loaded with spec_from_file_location."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent / "unimem"
    runnable = set()
    for path in root.rglob("*.py"):
        if "__pycache__" in path.parts or path.name in ce.DEFAULT_SHIMS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.If) and "__main__" in ast.unparse(node.test):
                runnable.add(path.name)
    reference = {path.name for path in (root / "reference").glob("*.py")}
    assert reference <= ce.UNIMEM_RUNNABLE_MODULES
    assert runnable <= ce.UNIMEM_RUNNABLE_MODULES, sorted(runnable - ce.UNIMEM_RUNNABLE_MODULES)


def test_invalid_cython_opt_level_is_rejected(tmp_path, monkeypatch):
    pkg = tmp_path / "unimem"
    pkg.mkdir()
    src = pkg / "mod.py"
    src.write_text("X = 1\n", encoding="utf-8")
    monkeypatch.setenv("UNIMEM_CYTHON_OPT", "invalid")
    with pytest.raises(ValueError, match="UNIMEM_CYTHON_OPT"):
        ce.build_cython_extensions(pkg, [("unimem.mod", src)])

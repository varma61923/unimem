"""Install or remove the UniMem memory provider inside a Hermes home.

``pip install unimem-hermes`` puts the provider on the machine, but Hermes
discovers memory providers by scanning ``$HERMES_HOME/plugins/`` — it never
reads pip entry points. This module bridges the two:

    python -m unimem_hermes install    # copy the provider into ~/.hermes/plugins/unimem/
    python -m unimem_hermes uninstall  # remove it
    python -m unimem_hermes status     # report what is where

The copy is a plain directory copy of the two files the provider needs
(__init__.py, plugin.yaml); removing it leaves no trace behind.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

_FILES = ("__init__.py", "plugin.yaml")


def _hermes_home() -> Path:
    try:
        from hermes_constants import get_hermes_home

        return Path(get_hermes_home())
    except Exception:
        return Path.home() / ".hermes"


def _target(home: Path) -> Path:
    return home / "plugins" / "unimem"


def _source() -> Path:
    return Path(__file__).parent


def install(home: Path) -> Path:
    target = _target(home)
    target.mkdir(parents=True, exist_ok=True)
    src = _source()
    for name in _FILES:
        shutil.copyfile(src / name, target / name)
    return target


def uninstall(home: Path) -> bool:
    target = _target(home)
    if not target.is_dir():
        return False
    shutil.rmtree(target)
    return True


def status(home: Path) -> str:
    target = _target(home)
    present = all((target / name).exists() for name in _FILES)
    if present:
        return f"installed at {target}"
    if target.exists():
        return f"incomplete at {target} — run: python -m unimem_hermes install"
    return f"not installed — run: python -m unimem_hermes install (hermes home: {home})"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = args[0] if args else "status"
    home = _hermes_home()
    if action == "install":
        target = install(home)
        print(f"unimem memory provider installed at {target}")
        print("next: hermes memory setup  — pick 'unimem'")
        return 0
    if action == "uninstall":
        if uninstall(home):
            print(f"removed {_target(home)}")
            return 0
        print("unimem memory provider is not installed", file=sys.stderr)
        return 1
    if action == "status":
        print(status(home))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Initialize the store if needed, then exec the requested UniMem command."""

from __future__ import annotations

import os
import subprocess
import sys


def main() -> int:
    root = os.environ.get("UNIMEM_ROOT", "/data")
    cli = os.environ.get("UNIMEM_CLI", "/venv/bin/unimem")
    if not os.path.isdir(os.path.join(root, "memory")):
        subprocess.run([cli, "init", "--dest", root], stdout=subprocess.DEVNULL, check=True)
    args = sys.argv[1:]
    has_dest = any(arg == "--dest" or arg.startswith("--dest=") for arg in args)
    is_help = any(arg in {"-h", "--help"} for arg in args)
    if args and args[0] in {"gateway", "serve"} and not has_dest and not is_help:
        args = [*args, "--dest", root]
    os.execv(cli, [cli, *args])
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

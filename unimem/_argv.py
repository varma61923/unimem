"""Command-line splitting that matches the platform executing the command."""

from __future__ import annotations

import os
import shlex


def split_command(command: str) -> list[str]:
    """Split a user-supplied command without eating Windows path backslashes."""
    if os.name != "nt":
        return shlex.split(command)
    return [
        part[1:-1] if len(part) >= 2 and part[0] == part[-1] and part[0] in {'"', "'"} else part
        for part in shlex.split(command, posix=False)
    ]

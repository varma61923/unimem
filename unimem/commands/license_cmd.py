"""Show, activate and remove the UniMem edition license on this machine."""

from __future__ import annotations

import argparse
import json
import os

from unimem import entitlements


def add_parser(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser(
        "license",
        help="Show the active edition, activate a Team/Enterprise key, or list paid features.",
    )
    sub = parser.add_subparsers(dest="operation")
    status = sub.add_parser("status", help="Show the active edition and which features it unlocks.")
    status.add_argument("--json", action="store_true")
    activate = sub.add_parser("activate", help="Verify a license key and save it for this user.")
    source = activate.add_mutually_exclusive_group(required=False)
    source.add_argument("key", nargs="?", help="License key token (prefer --file, --stdin, or UNIMEM_LICENSE_KEY).")
    source.add_argument("--file", help="Read the license key from a file.")
    source.add_argument("--stdin", action="store_true", help="Read the license key from stdin.")
    sub.add_parser("deactivate", help="Remove the saved license key; Community features keep working.")
    parser.set_defaults(func=run, operation="status", json=False)


def _print_status(as_json: bool) -> int:
    report = entitlements.describe()
    if as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    line = f"UniMem {report['edition']} ({report['build']} build"
    line += ", paid features enforced)" if report["enforced"] else ", all features unlocked for development)"
    print(line)
    if report["org_id"]:
        print(f"  licensed to {report['org_id']}  id {report['license_id']}  expires {report['expires_at']}")
    if report["error"]:
        print(f"  license problem: {report['error']}")
    for name, info in report["features"].items():
        mark = "+" if info["unlocked"] else "-"
        edition = entitlements.EDITION_NAMES[info["plan"]]
        print(f"  {mark} {name:<22} {edition:<11} {info['summary']}")
    print(f"Plans and trials: {report['pricing']}")
    return 0


def _activate(args: argparse.Namespace) -> int:
    import sys
    import tempfile

    if args.file:
        with open(args.file, encoding="utf-8") as handle:
            token = handle.read(65_537).strip()
    elif getattr(args, "stdin", False):
        token = sys.stdin.read(65_537).strip()
    elif args.key:
        print(
            "[unimem] warning: passing a license key as a CLI argument exposes it to local process listings; "
            "prefer --stdin, --file, or UNIMEM_LICENSE_KEY",
            file=sys.stderr,
        )
        token = args.key.strip()
    elif os.environ.get("UNIMEM_LICENSE_KEY", "").strip():
        token = os.environ["UNIMEM_LICENSE_KEY"].strip()
    else:
        raise ValueError("provide a license key via --stdin, --file, or UNIMEM_LICENSE_KEY")
    key, _source = entitlements.authority_key()
    if key is None:
        raise PermissionError("this build has no pinned license authority; it cannot activate paid editions")
    from unimem import capabilities

    claims = capabilities.verify_commercial_license(token, public_key=key)
    path = entitlements.license_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        from unimem import windows_acl

        # Restrict the empty temporary file before license bytes enter it.
        windows_acl.make_owner_only(tmp_path)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(token + "\n")
        from unimem import paths

        paths.replace_file(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    edition = entitlements.EDITION_NAMES.get(claims["plan"], claims["plan"])
    print(f"Activated UniMem {edition} for {claims['org_id']} (expires {claims['expires_at']}). Saved to {path}")
    return 0


def run(args: argparse.Namespace) -> int:
    if args.operation == "activate":
        return _activate(args)
    if args.operation == "deactivate":
        path = entitlements.license_file_path()
        if path.is_symlink() or path.exists():
            path.unlink()
            print(f"Removed {path}. Community features remain available.")
        else:
            print("No saved license key.")
        return 0
    return _print_status(getattr(args, "json", False))

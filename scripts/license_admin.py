#!/usr/bin/env python3
"""Vendor-side UniMem license authority: generate the signing key, issue licenses, embed the public key.

    python scripts/license_admin.py keygen --out ~/secure/unimem-license.key
    python scripts/license_admin.py issue --key ~/secure/unimem-license.key --org acme \\
        --plan enterprise --days 365 --max-agents 500 --mode local --mode onprem
    python scripts/license_admin.py embed-key --public-key <hex>     # release builds only

The private key never belongs in this repository or in CI logs. Keep it offline or in a KMS;
only the public half is embedded in compiled builds.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

VENDOR_KEY_FILE = ROOT / "unimem" / "_vendor_key.py"
_CONSTANT = re.compile(r'^VENDOR_LICENSE_PUBLIC_KEY = ".*"$', re.MULTILINE)


def _keygen(args: argparse.Namespace) -> int:
    import tempfile

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat, PublicFormat

    out = Path(args.out).expanduser()
    if out.is_symlink():
        print(f"refusing to write key through symlink {out}", file=sys.stderr)
        return 1
    if out.exists() and not args.force:
        print(f"refusing to overwrite {out} (use --force)", file=sys.stderr)
        return 1
    key = Ed25519PrivateKey.generate()
    raw = key.private_bytes(Encoding.Raw, PrivateFormat.Raw, NoEncryption())
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{out.name}.", suffix=".tmp", dir=out.parent)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(raw.hex() + "\n")
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, out)
        os.chmod(out, 0o600)
    except BaseException:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    print(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex())
    return 0


def _issue(args: argparse.Namespace) -> int:
    from unimem import capabilities

    private = bytes.fromhex(Path(args.key).expanduser().read_text().strip())
    now = datetime.now(timezone.utc).replace(microsecond=0)
    token = capabilities.issue_commercial_license(
        private_key=private,
        org_id=args.org,
        plan=args.plan,
        deployment_modes=args.mode or ["local"],
        max_agents=args.max_agents,
        features=args.feature or [],
        issued_at=now.isoformat(),
        expires_at=(now + timedelta(days=args.days)).isoformat(),
        license_id=args.license_id or f"lic-{uuid.uuid4().hex[:16]}",
    )
    print(token)
    return 0


def _public_key_hex(raw: str) -> str:
    """Decode a 32-byte Ed25519 public key from hex or base64url without importing unimem."""
    import base64
    import binascii

    try:
        key = bytes.fromhex(raw) if len(raw) == 64 else base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, binascii.Error) as exc:
        raise SystemExit(f"license public key is not hex or base64url: {exc}") from exc
    if len(key) != 32:
        raise SystemExit("license public key must be exactly 32 bytes")
    return key.hex()


def _embed(args: argparse.Namespace) -> int:
    raw = (args.public_key or os.environ.get("UNIMEM_VENDOR_LICENSE_PUBLIC_KEY", "")).strip()
    if not raw:
        print("no public key given (--public-key or UNIMEM_VENDOR_LICENSE_PUBLIC_KEY)", file=sys.stderr)
        return 1
    key = _public_key_hex(raw)
    path = Path(args.file)
    source = path.read_text()
    if not _CONSTANT.search(source):
        print(f"{path} has no VENDOR_LICENSE_PUBLIC_KEY constant", file=sys.stderr)
        return 1
    path.write_text(_CONSTANT.sub(f'VENDOR_LICENSE_PUBLIC_KEY = "{key}"', source, count=1))
    print(f"embedded license authority {key[:8]}...{key[-8:]} into {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    keygen = sub.add_parser("keygen", help="Create the Ed25519 license signing key; prints the public key.")
    keygen.add_argument("--out", required=True)
    keygen.add_argument("--force", action="store_true")
    keygen.set_defaults(func=_keygen)
    issue = sub.add_parser("issue", help="Sign a license token for a customer.")
    issue.add_argument("--key", required=True, help="Private key file from keygen.")
    issue.add_argument("--org", required=True)
    issue.add_argument("--plan", required=True, choices=["team", "scale", "enterprise", "sovereign"])
    issue.add_argument("--days", type=int, default=365)
    issue.add_argument("--max-agents", type=int, default=-1)
    issue.add_argument("--mode", action="append", help="Deployment mode (repeatable); default local.")
    issue.add_argument("--feature", action="append", help="Add-on feature beyond the plan (repeatable).")
    issue.add_argument("--license-id")
    issue.set_defaults(func=_issue)
    embed = sub.add_parser("embed-key", help="Pin the public key into unimem/_vendor_key.py before compiling.")
    embed.add_argument("--public-key")
    embed.add_argument("--file", default=str(VENDOR_KEY_FILE))
    embed.set_defaults(func=_embed)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

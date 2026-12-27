#!/usr/bin/env bash
# Build one compiled (closed-source) UniMem engine wheel for the Python running this script.
#
#   PYTHON=/opt/python/cp312-cp312/bin/python scripts/build_community_wheel.sh dist-community
#
# The wheel carries Cython-compiled extensions only (plus import shims), pins the license
# authority public key from UNIMEM_VENDOR_LICENSE_PUBLIC_KEY, and fails if any engine source
# survives. Inside a manylinux container the result is repaired to a manylinux tag that
# PyPI accepts. The same wheel is the free Community edition and, with a license key, the
# paid editions.
set -euo pipefail

out="${1:-dist-community}"
python="${PYTHON:-python3}"
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

if [ -z "${UNIMEM_VENDOR_LICENSE_PUBLIC_KEY:-}" ] && [ "${UNIMEM_ALLOW_UNPINNED:-}" != "1" ]; then
  echo "UNIMEM_VENDOR_LICENSE_PUBLIC_KEY is not set: paid editions could never activate." >&2
  echo "Set it, or UNIMEM_ALLOW_UNPINNED=1 for a Community-only test build." >&2
  exit 1
fi

"$python" -m pip install --quiet "build>=1.6.1,<2.0" "Cython>=3.1,<4.0" "setuptools>=84.2.1" "wheel>=0.46,<1.0"

mkdir -p "$work/pkg"
tar -C "$here" --exclude=__pycache__ -cf - unimem protocol pyproject.toml README.md LICENSE | tar -C "$work/pkg" -xf -
if [ -n "${UNIMEM_VENDOR_LICENSE_PUBLIC_KEY:-}" ]; then
  "$python" "$here/scripts/license_admin.py" embed-key --file "$work/pkg/unimem/_vendor_key.py"
fi

"$python" "$here/scripts/compile_extensions.py" compile \
  --root "$work/pkg/unimem" \
  --package-prefix unimem \
  --strip-sources \
  --keep-shim __init__.py \
  --keep-shim __main__.py \
  --keep-trampoline cli.py \
  --keep-trampoline warm.py \
  --keep-trampoline hook_bridge.py
"$python" "$here/scripts/compile_extensions.py" check-no-source "$work/pkg/unimem" \
  --allow-shim __init__.py --allow-shim __main__.py

"$python" -m build --wheel --no-isolation "$work/pkg" --outdir "$work/raw"

# setuptools sees no ext_modules and tags the wheel py3-none-any, which would let pip
# install CPython-version- and OS-specific binaries anywhere. Retag it for this interpreter.
tags="$("$python" - <<'EOF'
import sys, sysconfig
ver = f"cp{sys.version_info.major}{sys.version_info.minor}"
print(ver, ver, sysconfig.get_platform().replace("-", "_").replace(".", "_"))
EOF
)"
read -r py_tag abi_tag plat_tag <<<"$tags"
"$python" -m wheel tags --remove --python-tag "$py_tag" --abi-tag "$abi_tag" --platform-tag "$plat_tag" "$work"/raw/*.whl

mkdir -p "$out"
if command -v auditwheel >/dev/null 2>&1; then
  auditwheel repair --wheel-dir "$out" "$work"/raw/*.whl
else
  cp "$work"/raw/*.whl "$out"/
fi

# Audit the artifact itself, not just the build tree: no engine source may ship.
"$python" - "$out" <<'EOF'
import pathlib, re, sys, zipfile
allowed = {"__init__.py", "__main__.py"}
trampoline_re = re.compile(
    r"\A# Compiled extension trampoline \(no proprietary logic\)\.\n"
    r"import importlib as _imp\n\n_ext = _imp\.import_module\('(?P<target>[A-Za-z_][A-Za-z0-9_.]*)'\)\n"
    r'_SKIP = \{"__name__", "__package__", "__file__", "__loader__", "__spec__"\}\n'
    r"globals\(\)\.update\(\{k: v for k, v in vars\(_ext\)\.items\(\) if k not in _SKIP\}\)\n"
    r'if __name__ == "__main__":\n'
    r"    raise SystemExit\(_ext\.main\(\)\)\n\Z"
)
forbidden_ext = (".pyc", ".pyo", ".c", ".h", ".pxd", ".pyx")
leaks = []
wheels = list(pathlib.Path(sys.argv[1]).glob("unimem-*.whl"))
if not wheels:
    sys.exit(f"no unimem-*.whl found in {sys.argv[1]}")
for wheel in wheels:
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for name in sorted(names):
            if not name.startswith("unimem/"):
                continue
            if "/__pycache__/" in name or name.endswith(forbidden_ext):
                leaks.append(f"{wheel.name}:{name}")
                continue
            if not name.endswith(".py"):
                continue
            parent, _, base = name.rpartition("/")
            if base in allowed:
                continue
            data = archive.read(name)
            match = trampoline_re.fullmatch(data.decode("utf-8", errors="ignore")) if len(data) <= 512 else None
            stem = base[:-3]
            ext_prefix = f"{parent}/_{stem}_ext."
            has_compiled = any(cand.startswith(ext_prefix) and cand.endswith((".so", ".pyd")) for cand in names)
            if match is None or match.group("target").rsplit(".", 1)[-1] != f"_{stem}_ext" or not has_compiled:
                leaks.append(f"{wheel.name}:{name}")
if leaks:
    sys.exit("engine source leaked into the wheel:\n  " + "\n  ".join(leaks))
print("wheel audit: no engine source")
EOF
ls -l "$out"

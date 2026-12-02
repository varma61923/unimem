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

"$python" -m pip install --quiet "build==1.6.1" "Cython>=3.1,<4.0" setuptools wheel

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
import pathlib, sys, zipfile
allowed = {"__init__.py", "__main__.py"}
leaks = []
for wheel in pathlib.Path(sys.argv[1]).glob("unimem-*.whl"):
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            base = name.rsplit("/", 1)[-1]
            if name.startswith("unimem/") and name.endswith((".py", ".pyc", ".c", ".pyx")):
                if base in allowed or archive.getinfo(name).file_size <= 512:
                    continue  # import shims and trampolines carry no engine logic
                leaks.append(f"{wheel.name}:{name}")
if leaks:
    sys.exit("engine source leaked into the wheel:\n  " + "\n  ".join(leaks))
print("wheel audit: no engine source")
EOF
ls -l "$out"

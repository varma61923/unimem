#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
# Build-time dependency only: python3 -m pip install "nuitka>=2.6,<3.0" ordered-set zstandard
if [ -n "${UNIMEM_VENDOR_LICENSE_PUBLIC_KEY:-}" ]; then
  python3 scripts/license_admin.py embed-key
fi
if [ "${UNIMEM_ALLOW_UNPINNED:-0}" != "1" ]; then
  python3 - <<'EOF'
import re, sys
src = open("unimem/_vendor_key.py", encoding="utf-8").read()
if not re.search(r'^VENDOR_LICENSE_PUBLIC_KEY = "[0-9a-f]{64}"$', src, re.M):
    sys.exit("UNIMEM_VENDOR_LICENSE_PUBLIC_KEY is empty in unimem/_vendor_key.py: pass UNIMEM_VENDOR_LICENSE_PUBLIC_KEY or set UNIMEM_ALLOW_UNPINNED=1")
EOF
fi
mkdir -p build dist
python3 -m nuitka \
  --standalone \
  --onefile \
  --lto=yes \
  --assume-yes-for-downloads \
  --python-flag=no_docstrings \
  --python-flag=-OO \
  --output-dir=build \
  --output-filename=unimem-local \
  --include-package=unimem \
  --include-package-data=unimem \
  --nofollow-import-to=torch,sentence_transformers,transformers,gliner \
  unimem/__main__.py
mv -f build/unimem-local dist/unimem-local
chmod +x dist/unimem-local
python3 scripts/compile_extensions.py check-binary dist/unimem-local
./dist/unimem-local --version
./dist/unimem-local evolve recipes >/dev/null
printf 'Standalone sealed native binary: dist/unimem-local\n'

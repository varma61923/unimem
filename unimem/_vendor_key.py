"""Pinned UniMem license-authority public key (Ed25519, hex).

Release builds overwrite this constant before compilation (see
`scripts/license_admin.py embed-key` and `.github/workflows/private-release.yml`).
An empty value means the build has no license authority: paid features stay
locked in compiled builds, and only source checkouts may supply a key through
`UNIMEM_LICENSE_PUBLIC_KEY`.
"""

VENDOR_LICENSE_PUBLIC_KEY = ""

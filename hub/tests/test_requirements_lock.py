from __future__ import annotations

import pathlib
import re

from packaging.requirements import Requirement

HUB_DIR = pathlib.Path(__file__).resolve().parent.parent
REQUIREMENTS = HUB_DIR / "requirements.txt"
LOCK = HUB_DIR / "requirements-lock.txt"

_PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s#]+)")


def _parse_pins(path: pathlib.Path) -> dict[str, str]:
    pins: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = _PIN_RE.match(line)
        if match:
            name = re.sub(r"[-_.]+", "-", match.group(1)).lower()
            pins[name] = match.group(2)
    return pins


def test_the_lock_file_is_nonempty_and_parses():
    pins = _parse_pins(LOCK)
    assert len(pins) > 30, "requirements-lock.txt looks truncated or unparseable"


def _parse_requirements(path: pathlib.Path) -> dict[str, Requirement]:
    requirements: dict[str, Requirement] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        requirement = Requirement(line)
        name = re.sub(r"[-_.]+", "-", requirement.name).lower()
        requirements[name] = requirement
    return requirements


def test_every_direct_requirement_is_bounded_and_agrees_with_the_lock():
    direct = _parse_requirements(REQUIREMENTS)
    locked = _parse_pins(LOCK)
    assert direct, "requirements.txt's own requirements failed to parse"

    exact = sorted(
        name for name, requirement in direct.items() if any(spec.operator == "==" for spec in requirement.specifier)
    )
    assert not exact, f"direct requirement(s) use exact pins instead of bounded ranges: {exact}"

    missing = sorted(set(direct) - set(locked))
    assert not missing, (
        f"direct requirement(s) {missing} have no entry in requirements-lock.txt -- "
        "regenerate the lock (see its own header)"
    )

    mismatched = {
        name: (str(direct[name].specifier), locked[name])
        for name in direct
        if name in locked and not direct[name].specifier.contains(locked[name], prereleases=True)
    }
    assert not mismatched, (
        f"locked version(s) fall outside direct bounded ranges (requirements.txt, lock): {mismatched} -- "
        "the lock is stale; regenerate it (see its own header)"
    )


def test_the_lock_scope_matches_the_shipped_image_python():
    production = (HUB_DIR.parent / "Dockerfile").read_text(encoding="utf-8")
    development = (HUB_DIR.parent / "deploy/docker/Dockerfile.hub-dev").read_text(encoding="utf-8")
    production_images = re.findall(r"^FROM\s+(\S+)", production, flags=re.M)
    assert production_images, "Dockerfile has no base images"
    assert all("cgr.dev/chainguard/python:" in image for image in production_images)
    assert all("@sha256:" in image for image in production_images), "production Chainguard images must pin digests"
    assert "python -m venv --without-pip /venv" in production

    development_images = re.findall(
        r"^FROM\s+(python:(\d+\.\d+)-slim(?:@sha256:[0-9a-f]{64})?)", development, flags=re.M
    )
    assert development_images, "deploy/docker/Dockerfile.hub-dev does not use a python slim base"
    assert all("@sha256:" in image for image, _version in development_images), "development base must pin a digest"
    versions = {version for _image, version in development_images}
    assert len(versions) == 1, f"development stages disagree on Python versions: {sorted(versions)}"
    version = next(iter(versions))
    header = LOCK.read_text(encoding="utf-8").replace("\r\n", "\n").split("\n\n", 1)[0]
    assert re.search(rf"generated on Python {re.escape(version)}\.\d+", header)
    assert "Python 3.15 runtime" in header

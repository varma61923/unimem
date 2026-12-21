"""Publishing requires successful CI for the actual checkout, never an older or forked run."""

import io
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest
import yaml

from scripts import check_release_ci as gate
from scripts import first_recall_smoke as smoke

SHA = "a" * 40
REPO = "owner/unimem"


def run(**changes):
    return {
        "id": 10,
        "head_sha": SHA,
        "head_repository": {"full_name": REPO},
        "event": "push",
        "path": ".github/workflows/ci.yml@main",
        "status": "completed",
        "conclusion": "success",
        **changes,
    }


@pytest.mark.parametrize(
    "changes",
    [
        {"head_sha": "b" * 40},
        {"head_repository": {"full_name": "fork/unimem"}},
        {"head_repository": None},
        {"event": "pull_request"},
        {"path": ".github/workflows/unrelated.yml"},
        {"status": "in_progress", "conclusion": None},
        {"conclusion": "failure"},
        {"conclusion": "cancelled"},
        {"id": "invalid"},
    ],
)
def test_ci_evidence_must_be_successful_and_bound_to_this_exact_trusted_commit(changes):
    with pytest.raises(ValueError):
        gate.successful_run({"workflow_runs": [run(**changes)]}, REPO, SHA)


def test_an_older_success_cannot_hide_a_new_failed_or_pending_run():
    for status in ("in_progress", "completed"):
        with pytest.raises(ValueError, match="newest"):
            gate.successful_run(
                {"workflow_runs": [run(id=1), run(id=2, status=status, conclusion="failure")]}, REPO, SHA
            )
    assert gate.successful_run({"workflow_runs": [run(id=1, conclusion="failure"), run(id=2)]}, REPO, SHA) == 2
    assert gate.successful_run({"workflow_runs": [run(event="workflow_dispatch")]}, REPO, SHA) == 10


@pytest.mark.parametrize("payload", [[], {}, {"workflow_runs": None}])
def test_missing_or_malformed_ci_evidence_fails_closed(payload):
    with pytest.raises(ValueError):
        gate.successful_run(payload, REPO, SHA)


def test_ci_api_request_is_bounded_and_does_not_print_credentials(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_SHA", "b" * 40)
    monkeypatch.setenv("GITHUB_TOKEN", "fixture-private-token")
    monkeypatch.delenv("GITHUB_API_URL", raising=False)

    class Opener:
        def open(self, request, *, timeout):
            assert timeout == 15
            assert "head_sha=" + SHA in request.full_url
            assert request.headers["Authorization"] == "Bearer fixture-private-token"
            return io.BytesIO(json.dumps({"workflow_runs": [run()]}).encode())

    monkeypatch.setattr(gate.urllib.request, "build_opener", lambda *_: Opener())
    assert gate.main(["--sha", SHA]) == 0
    assert "fixture-private-token" not in capsys.readouterr().out

    refused_body = io.BytesIO(b"fixture-private-token")

    def refused(*_):
        raise HTTPError("https://api.github.com", 503, "unavailable", {}, refused_body)

    monkeypatch.setattr(gate.urllib.request, "build_opener", refused)
    assert gate.main(["--sha", SHA]) == 1
    assert refused_body.closed
    assert "fixture-private-token" not in capsys.readouterr().err


def test_ci_redirects_are_refused_before_authentication_can_cross_origins():
    body = io.BytesIO(b"redirect response")
    with pytest.raises(ValueError, match="redirect"):
        gate._NoRedirect().redirect_request(None, body, 302, "redirect", {}, "https://elsewhere.example")
    assert body.closed


def test_both_publish_jobs_require_the_ci_gate_and_the_wheel_journey_is_wired():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
    jobs = yaml.safe_load(path.read_text())["jobs"]
    for name in ("publish-pypi", "publish-npm"):
        assert "verify-ci" in jobs[name]["needs"]
    assert jobs["verify-ci"]["permissions"] == {"contents": "read", "actions": "read"}
    assert any("git rev-parse HEAD" in step.get("run", "") for step in jobs["verify-ci"]["steps"])
    assert any("first_recall_smoke.py" in step.get("run", "") for step in jobs["build"]["steps"])


def test_shell_sources_use_lf_line_endings():
    root = Path(__file__).resolve().parents[1]
    offenders = []
    for path in [*root.glob("*.sh"), *(root / "scripts").glob("*.sh"), *(root / "deploy").glob("**/*.sh")]:
        if b"\r" in path.read_bytes():
            offenders.append(str(path.relative_to(root)))
    assert not offenders


def test_dependency_sources_use_bounded_ranges_instead_of_exact_pins():
    root = Path(__file__).resolve().parents[1]
    exact_pin = re.compile(r"[\"']?[A-Za-z0-9_.-]+(?:\[[^]]+\])?==\d")
    exact_npm_install = re.compile(r"npm\s+install[^\n]*[\"']?@?[A-Za-z0-9_./-]+@\d")
    lower_bounded_requirement = re.compile(
        r"[\"']([A-Za-z0-9_.-]+(?:\[[^]]+\])?>=\d[^\"']*)[\"']|(?:^|\s)([A-Za-z0-9_.-]+(?:\[[^]]+\])?>=\d[^\s#]*)"
    )
    python_sources = [*(root / ".github" / "workflows").glob("*.yml")]
    python_sources.extend(root.glob("*.sh"))
    python_sources.extend((root / "scripts").glob("*.sh"))
    python_sources.extend(root.glob("Dockerfile*"))
    python_sources.extend((root / "deploy").glob("**/Dockerfile*"))
    python_sources.extend((root / "docs").glob("*.md"))
    python_sources.append(root / "README.md")
    package_manifests = []
    skipped_dirs = {".git", ".hub-lock-venv", ".pytest_cache", ".venv", "__pycache__", "node_modules", "target"}
    for base, dirs, files in os.walk(root):
        dirs[:] = [name for name in dirs if name not in skipped_dirs]
        for filename in files:
            path = Path(base) / filename
            if filename == "pyproject.toml" or (filename.startswith("requirements") and filename.endswith(".txt")):
                if filename != "requirements-lock.txt":
                    python_sources.append(path)
            elif filename == "package.json":
                package_manifests.append(path)

    offenders = []
    unbounded_python_offenders = []
    # setuptools is a compile-time bootstrap tool, never shipped in the runtime
    # images. It deliberately floats forward so future Python/compiler releases
    # are not blocked by an artificial ceiling; runtime dependencies stay bounded.
    forward_compatible_bootstrap = {"setuptools"}
    for path in python_sources:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if exact_pin.search(line) or exact_npm_install.search(line):
                offenders.append(f"{path.relative_to(root)}:{number}")
            for match in lower_bounded_requirement.finditer(line):
                requirement = (match.group(1) or match.group(2)).split(";", 1)[0]
                requirement_name = re.split(r"[>=<~!\[]", requirement, maxsplit=1)[0].lower()
                if "<" not in requirement and requirement_name not in forward_compatible_bootstrap:
                    unbounded_python_offenders.append(f"{path.relative_to(root)}:{number}:{requirement}")
    assert not offenders
    assert not unbounded_python_offenders

    manifest_names = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "overrides")
    resolved_manifest_names = ("dependencies", "devDependencies", "optionalDependencies", "overrides")
    platform_enforced_exact_versions = {("distribution/zapier/package.json", "dependencies", "zapier-platform-core")}
    npm_offenders = []
    unbounded_npm_offenders = []
    for path in package_manifests:
        relative = path.relative_to(root)
        manifest = json.loads(path.read_text(encoding="utf-8"))
        for section in manifest_names:
            for name, spec in manifest.get(section, {}).items():
                if (
                    isinstance(spec, str)
                    and spec[:1].isdigit()
                    and (relative.as_posix(), section, name) not in platform_enforced_exact_versions
                ):
                    npm_offenders.append(f"{relative}:{section}:{name}@{spec}")
                if (
                    section in resolved_manifest_names
                    and isinstance(spec, str)
                    and (spec in {"*", "latest"} or (spec.startswith(">=") and "<" not in spec))
                ):
                    unbounded_npm_offenders.append(f"{relative}:{section}:{name}@{spec}")
    assert not npm_offenders
    assert not unbounded_npm_offenders


def test_jvm_gradle_and_rust_dependency_sources_use_forward_compatible_ranges():
    root = Path(__file__).resolve().parents[1]

    cargo_exact = re.compile(r"version\s*=\s*\"=|^\s*[A-Za-z0-9_-]+\s*=\s*\"=", re.M)
    cargo_offenders = []
    for path in root.rglob("Cargo.toml"):
        if any(part in {"target", ".git"} for part in path.parts):
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if cargo_exact.search(line):
                cargo_offenders.append(f"{path.relative_to(root)}:{number}")
    assert not cargo_offenders

    pom = root / "sdk" / "jvm" / "pom.xml"
    namespace = {"m": "http://maven.apache.org/POM/4.0.0"}
    document = ET.parse(pom)
    dependency_offenders = []
    for dependency in document.findall(".//m:dependencies/m:dependency", namespace):
        artifact = dependency.findtext("m:artifactId", default="", namespaces=namespace)
        version = (dependency.findtext("m:version", default="", namespaces=namespace) or "").strip()
        if version[:1].isdigit():
            dependency_offenders.append(f"sdk/jvm/pom.xml:{artifact}@{version}")
    assert not dependency_offenders

    # Maven cannot resolve version ranges for build plugins (MNG-6351). Those
    # three plugin pins are therefore platform-enforced; Dependabot moves them.
    # All library/test dependencies above still use bounded ranges.
    properties = {
        element.tag.rsplit("}", 1)[-1]: (element.text or "").strip()
        for element in document.findall(".//m:properties/*", namespace)
    }
    allowed_exact_plugins = {
        "maven-compiler-plugin",
        "maven-surefire-plugin",
        "kotlin-maven-plugin",
    }
    exact_plugins = set()
    plugin_offenders = []
    for plugin in document.findall(".//m:build/m:plugins/m:plugin", namespace):
        artifact = plugin.findtext("m:artifactId", default="", namespaces=namespace)
        version = (plugin.findtext("m:version", default="", namespaces=namespace) or "").strip()
        if version.startswith("${") and version.endswith("}"):
            version = properties.get(version[2:-1], "")
        if version[:1].isdigit():
            exact_plugins.add(artifact)
            if artifact not in allowed_exact_plugins:
                plugin_offenders.append(f"sdk/jvm/pom.xml:{artifact}@{version}")
    assert not plugin_offenders
    assert exact_plugins == allowed_exact_plugins
    assert (properties.get("kotlin.version") or "").startswith("[")
    assert not (properties.get("kotlin.plugin.version") or "").startswith("[")

    gradle = root / "distribution" / "jetbrains" / "build.gradle.kts"
    gradle_offenders = []
    exact_dependency = re.compile(r"[\"'][A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+:\d")
    exact_plugin = re.compile(r"\bversion\s+[\"']\d")
    for number, line in enumerate(gradle.read_text(encoding="utf-8").splitlines(), 1):
        if exact_dependency.search(line) or exact_plugin.search(line):
            gradle_offenders.append(f"distribution/jetbrains/build.gradle.kts:{number}")
        # intellijIdea("2025.3.3") is the one IDE compatibility target the
        # plugin is compiled/tested against, not a floating dependency spec.
        if "intellijIdea" in line and not re.search(r"intellijIdea\([\"']\d", line):
            gradle_offenders.append(f"distribution/jetbrains/build.gradle.kts:{number}:intellijIdea")
    assert not gradle_offenders


def test_smoke_uses_one_decreasing_deadline_and_checks_real_recall_content(monkeypatch):
    monkeypatch.setattr(smoke.sys, "argv", ["smoke"])
    monkeypatch.setattr(smoke.shutil, "which", lambda _: "/installed/unimem")
    ticks = iter(range(100))
    monkeypatch.setattr(smoke.time, "perf_counter", lambda: next(ticks))
    timeouts = []

    def execute(args, **kwargs):
        assert args[0] == "/installed/unimem"
        assert kwargs["env"]["UNIMEM_OFFLINE"] == "1"
        timeouts.append(kwargs["timeout"])
        return SimpleNamespace(returncode=0, stdout=json.dumps({"items": [{"text": smoke.STATEMENT}]}))

    monkeypatch.setattr(smoke.subprocess, "run", execute)
    assert smoke.main() == 0
    assert len(timeouts) == 3 and timeouts[0] > timeouts[1] > timeouts[2] > 0


def test_stalled_smoke_subprocess_returns_a_controlled_error(monkeypatch, capsys):
    monkeypatch.setattr(smoke.sys, "argv", ["smoke", "--timeout", "0.01"])
    monkeypatch.setattr(smoke.shutil, "which", lambda _: "/installed/unimem")

    def stalled(args, **kwargs):
        raise smoke.subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(smoke.subprocess, "run", stalled)
    assert smoke.main() == 1
    assert "first-recall smoke failed" in capsys.readouterr().err


@pytest.mark.parametrize("payload", [[], {"items": None}, {"items": [None]}, {"items": [{"text": 1}]}])
def test_malformed_recall_output_refuses_the_release_journey(monkeypatch, capsys, payload):
    monkeypatch.setattr(smoke.sys, "argv", ["smoke"])
    monkeypatch.setattr(smoke.shutil, "which", lambda _: "/installed/unimem")
    monkeypatch.setattr(
        smoke.subprocess, "run", lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=json.dumps(payload))
    )
    assert smoke.main() == 1
    assert "first-recall smoke failed" in capsys.readouterr().err

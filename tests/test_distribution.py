import json
import os
import re
from pathlib import Path

import pytest

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "distribution")
MARKET = os.path.join(ROOT, "claude-marketplace")
PLUGIN = os.path.join(MARKET, "plugins", "unimem")


def _json(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return json.load(fh)


def test_the_marketplace_entry_matches_the_plugin_it_points_at():
    market = _json(MARKET, ".claude-plugin", "marketplace.json")
    manifest = _json(PLUGIN, ".claude-plugin", "plugin.json")
    assert market["owner"]["name"] and market["name"]
    (entry,) = market["plugins"]
    assert entry["name"] == manifest["name"]
    assert entry["source"] == "./plugins/unimem" and os.path.isdir(os.path.join(MARKET, entry["source"]))


def test_the_plugin_version_is_the_package_version():
    with open(os.path.join(os.path.dirname(ROOT), "pyproject.toml"), encoding="utf-8") as fh:
        version = re.search(r'^version = "([^"]+)"', fh.read(), re.M).group(1)
    assert _json(PLUGIN, ".claude-plugin", "plugin.json")["version"] == version
    server = _json(ROOT, "mcp-registry", "server.json")
    assert server["version"] == version and server["packages"][0]["version"] == version


@pytest.mark.parametrize("skill", ["install-unimem", "prove-memory"])
def test_each_skill_has_a_name_and_a_description_that_says_when_to_use_it(skill):
    text = Path(os.path.join(PLUGIN, "skills", skill, "SKILL.md")).read_text(encoding="utf-8")
    front = re.match(r"---\n(.*?)\n---\n", text, re.S).group(1)
    fields = dict(line.split(": ", 1) for line in front.splitlines())
    assert fields["name"] == skill and "Use when" in fields["description"]


def test_the_skills_name_only_commands_that_exist():
    import argparse

    from unimem.cli import build_parser

    def choices(parser):
        for action in parser._actions:
            if isinstance(action, argparse._SubParsersAction):
                return action.choices
        return {}

    top = choices(build_parser())
    for skill in ("install-unimem", "prove-memory"):
        text = Path(os.path.join(PLUGIN, "skills", skill, "SKILL.md")).read_text(encoding="utf-8")
        for first, second in re.findall(r"^unimem ([a-z]+)(?: ([a-z]+))?", text, re.M):
            assert first in top, f"{skill}: `unimem {first}` is not a command"
            sub = choices(top[first])
            if sub and second:
                assert second in sub, f"{skill}: `unimem {first} {second}` is not a command"


def test_the_mcp_registry_entry_obeys_the_published_schema_limits():
    server = _json(ROOT, "mcp-registry", "server.json")
    assert re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", server["name"])
    assert 1 <= len(server["description"]) <= 100
    package = server["packages"][0]
    assert package["registryType"] == "pypi" and package["transport"] == {"type": "stdio"}
    assert package["packageArguments"] == [{"type": "positional", "value": "serve"}]


def test_the_mcp_server_the_plugin_registers_is_the_real_command():
    cfg = _json(PLUGIN, ".mcp.json")["mcpServers"]["unimem"]
    assert cfg == {"command": "unimem", "args": ["serve"]}


def test_marketplace_metadata_uses_the_repository_license():
    with open(os.path.join(os.path.dirname(ROOT), "LICENSE"), encoding="utf-8") as stream:
        license_text = stream.read(4096)
    assert "UniMem Commercial License" in license_text
    plugin = _json(PLUGIN, ".claude-plugin", "plugin.json")
    vscode = _json(ROOT, "vscode", "package.json")
    assert plugin["license"] == vscode["license"] == "Apache-2.0"
    with open(os.path.join(os.path.dirname(ROOT), "pyproject.toml"), encoding="utf-8") as stream:
        assert 'license = "LicenseRef-UniMem-Commercial"' in stream.read()


def test_crdt_extra_only_pins_the_automerge_release_on_interpreters_that_have_wheels():
    tomllib = pytest.importorskip("tomllib")  # Python 3.11+; the version check needs no coverage on 3.10
    packaging_markers = pytest.importorskip("packaging.markers")
    with open(os.path.join(os.path.dirname(ROOT), "pyproject.toml"), "rb") as stream:
        requirements = tomllib.load(stream)["project"]["optional-dependencies"]["crdt"]
    (pin,) = [item for item in requirements if item.startswith("automerge")]
    marker = packaging_markers.Marker(pin.split(";", 1)[1].strip())
    # automerge 1.0.0rc1 publishes wheels for CPython 3.8-3.12 only; elsewhere pip would try, and fail, to build it.
    assert marker.evaluate({"python_version": "3.12"})
    for version in ("3.13", "3.14", "3.15"):
        assert not marker.evaluate({"python_version": version}), version


def test_fastembed_extra_bounds_onnxruntime_to_interpreters_that_have_wheels():
    tomllib = pytest.importorskip("tomllib")  # Python 3.11+; the version check needs no coverage on 3.10
    packaging_markers = pytest.importorskip("packaging.markers")
    packaging_requirements = pytest.importorskip("packaging.requirements")
    with open(os.path.join(os.path.dirname(ROOT), "pyproject.toml"), "rb") as stream:
        requirements = tomllib.load(stream)["project"]["optional-dependencies"]["fastembed"]
    pins = [packaging_requirements.Requirement(item) for item in requirements if item.startswith("onnxruntime")]
    assert len(pins) == 2
    markers = {}
    for requirement in pins:
        operators = {specifier.operator for specifier in requirement.specifier}
        assert operators == {">=", "<"}
        floor = next(specifier.version for specifier in requirement.specifier if specifier.operator == ">=")
        assert any(specifier.version == "2.0" for specifier in requirement.specifier if specifier.operator == "<")
        markers[floor] = packaging_markers.Marker(str(requirement.marker))
    for version in ("3.10", "3.11", "3.12", "3.13"):
        assert markers["1.23.2"].evaluate({"python_version": version}), version
    for version in ("3.14", "3.15"):
        assert markers["1.30.0"].evaluate({"python_version": version}), version
        assert not markers["1.23.2"].evaluate({"python_version": version}), version
    for version in ("3.10", "3.11", "3.12", "3.13"):
        assert not markers["1.30.0"].evaluate({"python_version": version}), version

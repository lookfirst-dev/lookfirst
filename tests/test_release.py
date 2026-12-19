"""The release setup stays consistent: one version everywhere, a release workflow that
matches the publisher PyPI trusts, pinned actions, and an npm pointer that runs nothing."""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
RELEASE = WORKFLOWS / "release.yml"
NPM = ROOT / "npm"


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def workflow(path: Path) -> dict:
    data = yaml.safe_load(path.read_text())
    data["on"] = data.pop(True, data.get("on"))  # YAML reads a bare `on:` key as true
    return data


def test_the_plugin_and_the_release_notes_match_the_package_version() -> None:
    plugin = json.loads((ROOT / "plugin" / ".claude-plugin" / "plugin.json").read_text())
    assert plugin["version"] == version()
    assert (ROOT / "docs" / f"RELEASE-NOTES-{version()}.md").exists()


def test_the_release_workflow_matches_the_publisher_pypi_trusts() -> None:
    """PyPI trusts owner lookfirst-dev, repo lookfirst, workflow release.yml, environment pypi."""
    data = workflow(RELEASE)
    assert data["on"] == {"push": {"tags": ["v*"]}}
    publish = data["jobs"]["publish"]
    assert publish["environment"]["name"] == "pypi"
    assert publish["permissions"]["id-token"] == "write"
    (upload,) = [s for s in publish["steps"] if "pypa/gh-action-pypi-publish@" in s.get("uses", "")]
    assert "password" not in upload.get("with", {})  # trusted publishing: no stored token


def step_using(steps: list[dict], action: str) -> dict:
    (step,) = [s for s in steps if s.get("uses", "").startswith(action + "@")]
    return step


def test_every_published_file_gets_pypi_and_github_attestations() -> None:
    publish = workflow(RELEASE)["jobs"]["publish"]
    assert publish["permissions"]["attestations"] == "write"
    steps = publish["steps"]
    names = [s.get("uses", s.get("run", "")).split("@")[0] for s in steps]
    build = names.index("uv build --no-sources")
    attest = names.index("actions/attest-build-provenance")
    upload = names.index("pypa/gh-action-pypi-publish")
    assert build < attest < upload  # attested before anything is published
    assert step_using(steps, "pypa/gh-action-pypi-publish")["with"]["attestations"] is True
    subjects = step_using(steps, "actions/attest-build-provenance")["with"]["subject-path"]
    assert subjects.split() == ["dist/*.whl", "dist/*.tar.gz"]


def test_the_github_release_carries_the_same_files_as_pypi() -> None:
    jobs = workflow(RELEASE)["jobs"]
    kept = step_using(jobs["publish"]["steps"], "actions/upload-artifact")["with"]
    assert kept["path"].split() == ["dist/*.whl", "dist/*.tar.gz"]
    assert kept["if-no-files-found"] == "error"
    release = jobs["github-release"]
    assert release["needs"] == "publish"
    got = step_using(release["steps"], "actions/download-artifact")["with"]
    assert (got["name"], got["path"]) == (kept["name"], "dist")
    assert "--verify-tag \\\n  dist/*.whl dist/*.tar.gz" in release["steps"][-1]["run"]


def test_only_the_publish_job_can_ask_for_a_publishing_identity() -> None:
    data = workflow(RELEASE)
    assert data["permissions"] == {"contents": "read"}
    for name, job in data["jobs"].items():
        if name != "publish":
            assert "id-token" not in job.get("permissions", {}), name


def test_a_release_checks_the_tag_and_runs_the_tests_before_publishing() -> None:
    jobs = workflow(RELEASE)["jobs"]
    assert jobs["publish"]["needs"] == "check"
    steps = str(jobs["check"]["steps"])
    assert "uv version --short" in steps
    assert "RELEASE-NOTES-" in steps
    assert "uv run pytest" in steps


@pytest.mark.parametrize("path", sorted(WORKFLOWS.glob("*.yml")), ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_commit(path: Path) -> None:
    for line in path.read_text().splitlines():
        m = re.search(r"uses:\s*(\S+)", line)
        if m:
            assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", m.group(1)), line.strip()


def test_the_npm_pointer_installs_and_runs_nothing() -> None:
    package = json.loads((NPM / "package.json").read_text())
    assert package["name"] == "lookfirst"
    assert package["license"] == "Apache-2.0"
    assert "scripts" not in package  # no install scripts of any kind
    for key in ("dependencies", "optionalDependencies", "peerDependencies", "bundleDependencies"):
        assert key not in package, key
    assert set(package["files"]) == {"bin/lookfirst.js", "README.md"}
    assert package["bin"] == {"lookfirst": "bin/lookfirst.js"}
    script = (NPM / "bin" / "lookfirst.js").read_text()
    for risky in ("require(", "import ", "import(", "fetch(", "eval(", "Function("):
        assert risky not in script, risky  # it only prints a message
    assert "uv tool install lookfirst" in (NPM / "README.md").read_text()


def test_the_readme_names_the_npm_pointer_as_an_official_source() -> None:
    text = (ROOT / "README.md").read_text()
    assert "package on npm only points here and installs nothing" in text

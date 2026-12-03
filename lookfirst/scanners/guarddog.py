"""GuardDog: code patterns that malicious packages use.

GuardDog 3.2 reports "risks": threat patterns, each with its own severity of low, medium
or high. On trusted packages it's noisy: when lookfirst tested it (9 Nov 2026), 5 of 8
popular PyPI packages had a "high" risk, mostly in tests, examples and dev scripts. So
its risks are worth knowing and never change the verdict, and those in tests, examples,
docs and dev scripts are only counted. Scanning a local folder sends nothing anywhere.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from lookfirst.core.textsafe import one_line
from lookfirst.scanners.base import ToolFailed, last_line, run_tool
from lookfirst.static.files import exists
from lookfirst.targets.models import ResolvedTarget

INSTALL_HINT = "uv tool install --python 3.12 guarddog"
# GuardDog's patterns never change the verdict, and on a big repo it can take minutes
# (68 seconds of a 106-second check of microsoft/vscode). It runs alongside lookfirst's own
# checks and stops at this limit; the report then says it didn't finish.
TIME_LIMIT = 20  # seconds

# The files GuardDog 3.2 reads. Each of its 54 rules names the files it applies to
# (`path_include` in guarddog/analyzer/sourcecode/*.yar), and these are all of them. It
# still walks past every other file once per rule, which took most of its time on big
# repos: django's code files took 29 seconds in the whole folder and 5 on their own
# (3 Dec 2026). So GuardDog gets a folder of just these files, linked, not copied.
CODE_SUFFIXES = frozenset(
    {".py", ".pyx", ".pyi", ".pth", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs"}
    | {".go", ".rb", ".gemspec", ".rs", ".sh"}
)
CODE_NAMES = frozenset({"package.json", "setup.py", "extconf.rb", "Rakefile"})
# GuardDog reads about 150 to 200 of those files a second, and runs well side by side:
# angular's 3,211 code files took 16 seconds in one run and 7 in three. So the files are
# split across up to MAX_RUNS runs at once, one per two processor cores, with at most
# FILES_PER_RUN each. If there are more, it reads install files and the project's own
# code first, and the report says how many it left out.
MAX_RUNS = 3
FILES_PER_RUN = 1_000
_WALK_LIMIT = 100_000  # files looked at, so a huge local folder can't stall the check
# Folders with copies of other projects' code, read after the project's own.
_DEPENDENCY_DIRS = frozenset({"node_modules", ".venv", "venv", "site-packages", "__pycache__"})
_RULE = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}$")
_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

# What each GuardDog threat rule means, finishing the sentence "The code ...".
WORDING: dict[str, str] = {
    "threat-filesystem-autostart": "sets itself up to start automatically",
    "threat-filesystem-destruction": "deletes files or folders in bulk",
    "threat-filesystem-read": "reads sensitive files, such as keys and settings",
    "threat-network-dns-exfil": "hides data in DNS lookups",
    "threat-network-exfil-messenger": "holds a chat-service token or webhook that can receive data",
    "threat-network-exfil-sysinfo": "sends details about this computer over the network",
    "threat-network-exfiltration": "links to a domain often used to collect stolen data",
    "threat-network-outbound-shady-links": "links to a URL shortener or file-sharing site",
    "threat-network-reverse-shell": "can give someone remote control of this computer",
    "threat-npm-dependency-confusion": "shows signs of a dependency-confusion attack",
    "threat-npm-http-dependency": "installs a dependency from a web address, not the registry",
    "threat-npm-preinstall-script": "runs a script before it installs",
    "threat-process-cryptomining": "mines cryptocurrency",
    "threat-process-download-exec": "downloads a file and runs it",
    "threat-process-hooks": "runs system tools from its install hooks",
    "threat-process-injection-dll": "injects code into other programs",
    "threat-process-memory": "reads other programs' memory",
    "threat-process-powershell-encoded": "runs hidden or encoded PowerShell",
    "threat-process-spawn-silent": "starts programs with all their output hidden",
    "threat-process-sysinfo": "runs system tools to collect information",
    "threat-runtime-dynamic-loader": "loads code while it runs",
    "threat-runtime-enumeration": "surveys this computer and its network",
    "threat-runtime-environment-read": "reads environment variables, which often hold secrets",
    "threat-runtime-keylogging": "records keystrokes",
    "threat-runtime-obfuscation": "hides what its code does",
    "threat-runtime-obfuscation-api": "hides which functions it calls",
    "threat-runtime-obfuscation-base64exec": "runs code hidden in base64",
    "threat-runtime-obfuscation-chr": "runs code built from character codes",
    "threat-runtime-obfuscation-dynamic-eval": "runs JavaScript that decodes itself",
    "threat-runtime-obfuscation-general": "hides what its code does",
    "threat-runtime-obfuscation-hidden-code": "hides code behind blank space or aliases",
    "threat-runtime-obfuscation-import-exec": "runs code through dynamic imports",
    "threat-runtime-obfuscation-js-mangling": "mangles JavaScript names to hide what it does",
    "threat-runtime-obfuscation-log-suppress": "turns off logging while running hidden code",
    "threat-runtime-obfuscation-pyarmor": "is obfuscated with PyArmor",
    "threat-runtime-obfuscation-steganography": "runs code hidden inside an image or other data",
    "threat-runtime-obfuscation-unicode": "uses unusual characters that can hide code",
    "threat-runtime-screencapture": "takes screenshots",
    "threat-runtime-self-propagation": "publishes copies of itself to a package registry",
    "threat-runtime-system-info": "collects details about this computer",
    "threat-setup-import-aliasing": "renames dangerous functions in its setup script",
    "threat-setup-network-in-install": "uses the network from its setup script",
    "threat-setup-suspicious-imports": "imports unusual modules in its setup script",
}


@dataclass(frozen=True)
class Risk:
    rule: str
    severity: str  # GuardDog's own: low, medium or high
    meaning: str  # finishes "The code ..."
    path: str  # relative to the scanned folder
    line: int | None
    code: str


def ecosystems_for(target: ResolvedTarget) -> list[str]:
    """Which GuardDog scanners apply: the package's own registry, or for a repo or folder,
    what it is at its root."""
    kind = target.spec.kind
    if kind in ("npm", "pypi"):
        return [kind]
    if kind == "mcp_command" and target.spec.package is not None:
        return [target.spec.package.ecosystem]
    root = target.root
    if root is None:
        return []
    found = []
    if exists(root, "package.json"):
        found.append("npm")
    if any(exists(root, n) for n in ("pyproject.toml", "setup.py", "setup.cfg")):
        found.append("pypi")
    if any(exists(root, n) for n in ("action.yml", "action.yaml")):
        found.append("github_action")
    return found


@dataclass(frozen=True)
class CodeFiles:
    """The files GuardDog gets: relative POSIX paths, most important first."""

    picked: list[str]
    total: int  # how many files GuardDog could read
    walk_stopped: bool = False  # the folder had more files than lookfirst looks at

    @property
    def left_out(self) -> int:
        return self.total - len(self.picked)


def _is_code(name: str) -> bool:
    return name in CODE_NAMES or os.path.splitext(name)[1].lower() in CODE_SUFFIXES


def _is_install_file(name: str) -> bool:
    return name in CODE_NAMES or name.endswith((".sh", ".gemspec"))


def code_files(root: Path, *, later: Callable[[str], bool]) -> CodeFiles:
    """The files under root that GuardDog reads, never following links or entering .git.

    Install files come first, then the rest of the project's code, shallowest first.
    Files in the folders `later` names (tests, examples, docs) and in dependency folders
    come last."""
    found: list[tuple[int, int, str]] = []
    stack, seen, stopped = [""], 0, False
    while stack and not stopped:
        rel = stack.pop()
        try:
            with os.scandir(root / rel if rel else root) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            path = f"{rel}/{entry.name}" if rel else entry.name
            if entry.is_dir(follow_symlinks=False):
                if entry.name != ".git":
                    stack.append(path)
                continue
            seen += 1
            if seen > _WALK_LIMIT:
                stopped = True
                break
            if not entry.is_file(follow_symlinks=False) or not _is_code(entry.name):
                continue
            parts = path.split("/")
            if later(path) or any(p in _DEPENDENCY_DIRS for p in parts[:-1]):
                rank = 2
            else:
                rank = 0 if _is_install_file(entry.name) else 1
            found.append((rank, len(parts), path))
    found.sort()
    return CodeFiles([p for _, _, p in found[: FILES_PER_RUN * runs()]], len(found), stopped)


def runs() -> int:
    """How many GuardDog runs this computer can take at once."""
    return max(1, min(MAX_RUNS, (os.cpu_count() or 2) // 2))


def link_files(root: Path, files: list[str], dest: Path) -> list[Path]:
    """Lay the files out in one folder per GuardDog run under dest, each keeping the
    files' paths so GuardDog reports them as in root. Hard links where possible, else
    copies; never symbolic links, so GuardDog can't be led outside root."""
    count = max(1, min(runs(), -(-len(files) // FILES_PER_RUN)))
    folders = [dest / str(i) for i in range(count)]
    for folder in folders:
        folder.mkdir(parents=True)
    made: set[Path] = set(folders)
    for i, rel in enumerate(files):
        source, target = root / rel, folders[i % count] / rel
        if source.is_symlink() or not source.is_file():
            continue  # changed since the walk
        if target.parent not in made:
            target.parent.mkdir(parents=True, exist_ok=True)
            made.add(target.parent)
        try:
            os.link(source, target, follow_symlinks=False)
        except OSError:
            shutil.copyfile(source, target)
    return folders


def scan(executable: Path, ecosystem: str, folder: Path) -> list[Risk]:
    out = run_tool(
        executable, [ecosystem, "scan", str(folder), "--output-format=json"], timeout=TIME_LIMIT
    )
    text = out.stdout.strip()
    if out.returncode != 0 and not text.startswith("{"):
        detail = one_line(last_line(out.stderr), 120)
        raise ToolFailed(f"stopped with an error ({detail})" if detail else "stopped with an error")
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ToolFailed("its output couldn't be read") from exc
    risks = data.get("risks") if isinstance(data, dict) else None
    found = [r for r in (_risk(item) for item in risks or []) if r is not None]
    return sorted(found, key=lambda r: (_SEVERITY_ORDER.get(r.severity, 3), r.path, r.line or 0))


def _risk(item: object) -> Risk | None:
    if not isinstance(item, dict):
        return None
    rule = str(item.get("threat_rule") or "")
    if not _RULE.match(rule):
        return None
    location = str(item.get("threat_location") or item.get("file_path") or "")
    path, _, line = location.rpartition(":")
    if not line.isdigit():
        path, line = location, ""
    rel = PurePosixPath(path)
    if not path or rel.is_absolute() or ".." in rel.parts:
        path = rel.name or "(unknown file)"
    description = str(item.get("threat_description") or "")
    meaning = WORDING.get(rule) or _from_description(description) or "matches a malware pattern"
    code = str(item.get("threat_match") or item.get("threat_code") or "").strip()
    return Risk(
        rule=rule,
        severity=str(item.get("severity") or "").lower(),
        meaning=meaning,
        path=one_line(path, 200),
        line=int(line) if line else None,
        code=one_line(code.split("\n")[0], 200),
    )


def _from_description(description: str) -> str:
    """GuardDog's own wording ("Detects reading of ..."), for rules newer than WORDING."""
    text = one_line(description, 120).strip().rstrip(".")
    if text.lower().startswith("detects "):
        return "matches GuardDog's check for " + text[8:]
    return text

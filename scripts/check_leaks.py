#!/usr/bin/env python3
"""Look for things that should not leave your network before a repo goes public.

A workflow exported from a real n8n instance describes that instance: ids,
credential names, internal hostnames, addresses, the people it emails. None of
that is a secret in the password sense, and all of it is a map. This reads every
file git would publish and reports what it finds.

Built-in checks:

  private-ip    an RFC 1918 address (10/8, 172.16/12, 192.168/16)
  email         an address outside the reserved example domains
  instance-id   n8n's `meta.instanceId`, which identifies one installation
  credential    a node's `credentials` block (credential id and name)
  n8n-id        an id minted by one instance: a workflow.json `id`, an
                `errorWorkflow`, a resource locator's `cachedResultUrl`, or a
                locator in `list` or `id` mode pointing at a 16-character id
  denylist      a term from .leak-denylist (see below)

The id checks are what a repo that is *published* wants, and exactly what a
private working repo does not: there, workflow.json needs its `id` for
push_workflow.py to update anything. Pass --allow-ids in a private repo to keep
the other checks and drop `credential` and `n8n-id`.

.leak-denylist, in the repo root and gitignored, holds what only you know to
look for -- your domain, hostnames, project names. One entry per line: plain
text is matched case-insensitively anywhere in a line; `re:` starts a regular
expression (also case-insensitive); `#` starts a comment. See
.leak-denylist.example.

A line that has to keep something the checks flag can end with the marker
`leak-check: ignore`, which skips that line.

Usage:
    scripts/check_leaks.py                # every file git tracks or would add
    scripts/check_leaks.py --staged       # only what is staged, for a pre-commit hook
    scripts/check_leaks.py --allow-ids    # private repo: skip credential and id checks
    scripts/check_leaks.py path ...       # only these files or directories

Exits 1 if anything was found. It reads files; it never changes one.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DENYLIST_FILE = REPO_ROOT / ".leak-denylist"
IGNORE_MARKER = "leak-check: ignore"
MAX_BYTES = 2_000_000

PRIVATE_IP_RE = re.compile(
    r"(?<![\d.])(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d{1,3}\.\d{1,3}(?![\d.])"
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# Domains reserved for documentation (RFC 2606 / RFC 6761), plus the address
# git hosts put in commit trailers.
SAFE_EMAIL_RE = re.compile(
    r"@(?:[A-Za-z0-9-]+\.)*(?:example\.(?:com|org|net)|[A-Za-z0-9-]+\.(?:example|invalid|test|localhost))$"
    r"|^noreply@|@users\.noreply\.github\.com$",
    re.IGNORECASE,
)
INSTANCE_ID_RE = re.compile(r'"instanceId"\s*:\s*"[0-9a-fA-F]{32,}"')
N8N_ID_RE = re.compile(r"^[A-Za-z0-9]{16}$")


def git_files(staged: bool) -> list[Path] | None:
    cmd = ["git", "-C", str(REPO_ROOT)]
    cmd += ["diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"] if staged else \
           ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    try:
        out = subprocess.run(cmd, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return [REPO_ROOT / name for name in out.decode("utf-8", errors="replace").split("\0") if name]


def walk(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for raw in paths:
        p = Path(raw).resolve()
        if p.is_dir():
            files += sorted(f for f in p.rglob("*") if f.is_file() and ".git" not in f.parts)
        else:
            files.append(p)
    return files


def load_denylist() -> list[tuple[str, re.Pattern]]:
    if not DENYLIST_FILE.exists():
        return []
    rules = []
    for number, raw in enumerate(DENYLIST_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            pattern = re.compile(line[3:].strip() if line.startswith("re:") else re.escape(line), re.IGNORECASE)
        except re.error as e:
            sys.exit(f"{DENYLIST_FILE.name} line {number}: bad regular expression: {e}")
        rules.append((line, pattern))
    return rules


def scan_lines(text: str, denylist: list[tuple[str, re.Pattern]]) -> list[tuple[int, str, str]]:
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        if IGNORE_MARKER in line:
            continue
        for match in PRIVATE_IP_RE.finditer(line):
            found.append((number, "private-ip", match.group(0)))
        for match in EMAIL_RE.finditer(line):
            if not SAFE_EMAIL_RE.search(match.group(0)):
                found.append((number, "email", match.group(0)))
        if INSTANCE_ID_RE.search(line):
            found.append((number, "instance-id", "meta.instanceId"))
        for label, pattern in denylist:
            match = pattern.search(line)
            if match:
                found.append((number, "denylist", f"{match.group(0)!r} (rule: {label})"))
    return found


def scan_workflow_json(path: Path, data) -> list[tuple[int, str, str]]:
    """Structural checks on a parsed workflow.json or node file. Line 0 = whole file."""
    found = []
    if not isinstance(data, dict):
        return found
    if path.name == "workflow.json":
        if data.get("id"):
            found.append((0, "n8n-id", f"workflow id {data['id']!r}"))
        error_workflow = (data.get("settings") or {}).get("errorWorkflow")
        if error_workflow:
            found.append((0, "n8n-id", f"settings.errorWorkflow {error_workflow!r}"))
    for kind, credential in (data.get("credentials") or {}).items():
        if isinstance(credential, dict):
            found.append((0, "credential", f"{kind}: {credential.get('name')!r} ({credential.get('id')})"))

    def walk_value(obj, trail: str) -> None:
        if isinstance(obj, dict):
            if obj.get("__rl") is True:
                if obj.get("cachedResultUrl"):
                    found.append((0, "n8n-id", f"{trail}.cachedResultUrl {obj['cachedResultUrl']!r}"))
                value = obj.get("value")
                if obj.get("mode") in ("list", "id") and isinstance(value, str) and N8N_ID_RE.match(value):
                    found.append((0, "n8n-id", f"{trail} points at id {value!r}"))
            for key, value in obj.items():
                walk_value(value, f"{trail}.{key}" if trail else key)
        elif isinstance(obj, list):
            for index, value in enumerate(obj):
                walk_value(value, f"{trail}[{index}]")

    walk_value(data.get("parameters"), "parameters")
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="*", help="files or directories to check instead of what git would publish")
    parser.add_argument("--staged", action="store_true", help="check only staged files")
    parser.add_argument("--allow-ids", action="store_true", help="skip the credential and n8n-id checks")
    parser.add_argument("-q", "--quiet", action="store_true", help="print findings only, no summary when clean")
    args = parser.parse_args()

    if args.paths:
        files = walk(args.paths)
    else:
        files = git_files(args.staged)
        if files is None:
            files = walk([str(REPO_ROOT)])
    denylist = load_denylist()
    skip_kinds = {"credential", "n8n-id"} if args.allow_ids else set()

    total = 0
    checked = 0
    for path in files:
        if not path.is_file() or path.resolve() == DENYLIST_FILE.resolve():
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        checked += 1
        findings = scan_lines(text, denylist)
        if path.suffix == ".json" and "workflows" in path.parts:
            try:
                findings += scan_workflow_json(path, json.loads(text))
            except ValueError:
                pass
        findings = [f for f in findings if f[1] not in skip_kinds]
        try:
            shown = path.resolve().relative_to(REPO_ROOT)
        except ValueError:
            shown = path
        for number, kind, detail in sorted(findings):
            where = f"{shown}:{number}" if number else str(shown)
            print(f"{where}: {kind}: {detail}")
        total += len(findings)

    if total:
        print(f"\n{total} finding(s) in {checked} file(s) checked.", file=sys.stderr)
        return 1
    if not args.quiet:
        rules = f"{len(denylist)} denylist rule(s)" if denylist else "no .leak-denylist (built-in checks only)"
        print(f"clean: {checked} file(s) checked, {rules}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Push a workflows/<slug>/ directory to a live n8n instance over the REST API.

The point of this script is node ids. Importing a reassembled JSON through the
n8n UI's "Import from File" makes n8n's *frontend* mint a fresh id for every
node, which churns every node filename and all of connections.json on the way
back down. `PUT /api/v1/workflows/{id}` has no such behaviour: it stores the
nodes array exactly as given, ids included. So pushing here makes this repo the
owner of node ids, and they stop moving.

By default it updates an existing workflow only. The target is the `id` in the
directory's workflow.json, which is also how disassemble.py finds the directory
again on the way back. A directory whose workflow.json has no `id` yet -- a
workflow written in the repo first, or one cloned from someone else's repo --
is created with --create, which then writes the new id into workflow.json so
every later push is an ordinary update.

Before sending anything it fetches the live workflow and prints a node-level
diff, so a change someone made in the UI since the last disassemble shows up as
something this push is about to overwrite, rather than vanishing silently.

Usage:
    scripts/push_workflow.py workflows/<slug>
    scripts/push_workflow.py workflows/<slug> --dry-run
    scripts/push_workflow.py workflows/<slug> --create    # first push of a new workflow
    scripts/push_workflow.py --all -y
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from n8n_repo.api import ApiError, api_call, load_config
from n8n_repo.assemble import reassemble_workflow
from n8n_repo.jsonio import dump_json, dumps_json, load_json
from n8n_repo.lint import check_expressions
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_debug, log_fatal, write_out

WORKFLOWS_DIR = REPO_ROOT / "workflows"

# Everything n8n's workflow schema accepts on a write. The rest of what
# reassemble.py emits (id, active, versionId, meta, tags) is read-only server
# side and is rejected outright -- "request/body/id is read-only" -- so the
# request body has to be built from this whitelist rather than sent as-is.
WRITABLE_KEYS = (
    "name",
    "description",
    "nodes",
    "connections",
    "settings",
    "staticData",
    "pinData",
    "nodeGroups",
)

# Compared live-vs-source to decide whether a push has anything to do.
COMPARED_KEYS = ("name", "connections", "settings", "pinData", "nodeGroups")


def build_body(source: dict) -> dict:
    return {k: source[k] for k in WRITABLE_KEYS if k in source}


def flatten(value, prefix: str = "") -> dict[str, object]:
    """Dotted-path view of a nested value, so diffs can name the leaf that moved."""
    if isinstance(value, dict):
        out: dict[str, object] = {}
        for k, v in value.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
        return out
    if isinstance(value, list):
        out = {}
        for i, v in enumerate(value):
            out.update(flatten(v, f"{prefix}[{i}]"))
        return out
    return {prefix: value}


def changed_paths(live, src) -> list[str]:
    a, b = flatten(live), flatten(src)
    return sorted(p for p in set(a) | set(b) if a.get(p, object()) != b.get(p, object()))


def diff_nodes(live_nodes: list[dict], src_nodes: list[dict]) -> dict:
    live_by_id = {n["id"]: n for n in live_nodes}
    src_by_id = {n["id"]: n for n in src_nodes}
    added = [src_by_id[i] for i in src_by_id.keys() - live_by_id.keys()]
    removed = [live_by_id[i] for i in live_by_id.keys() - src_by_id.keys()]
    renamed, changed = [], []
    for node_id in live_by_id.keys() & src_by_id.keys():
        live, src = live_by_id[node_id], src_by_id[node_id]
        if live == src:
            continue
        if live.get("name") != src.get("name"):
            renamed.append((live["name"], src["name"]))
        keys = sorted(k for k in set(live) | set(src) if live.get(k) != src.get(k))
        details = []
        for key in keys:
            if isinstance(live.get(key), (dict, list)) or isinstance(src.get(key), (dict, list)):
                details += [f"{key}.{p}" if p else key for p in changed_paths(live.get(key), src.get(key))]
            else:
                details.append(key)
        changed.append((src.get("name"), details))
    return {
        "added": sorted(added, key=lambda n: n["name"]),
        "removed": sorted(removed, key=lambda n: n["name"]),
        "renamed": sorted(renamed),
        "changed": sorted(changed),
    }


def diff_workflow(live: dict, source: dict) -> dict:
    nodes = diff_nodes(live.get("nodes") or [], source.get("nodes") or [])
    fields = {}
    for key in COMPARED_KEYS:
        live_val, src_val = live.get(key), source.get(key)
        if key in ("pinData", "nodeGroups") and not live_val and not src_val:
            continue
        if live_val != src_val:
            fields[key] = changed_paths(live_val, src_val) if isinstance(src_val, (dict, list)) else [key]
    return {"nodes": nodes, "fields": fields}


def is_empty(diff: dict) -> bool:
    n = diff["nodes"]
    return not (n["added"] or n["removed"] or n["renamed"] or n["changed"] or diff["fields"])


def render_diff(diff: dict) -> list[str]:
    lines = []
    n = diff["nodes"]
    for node in n["added"]:
        lines.append(f"  + node {node['name']!r} ({node['id'][:8]})")
    for node in n["removed"]:
        lines.append(f"  - node {node['name']!r} ({node['id'][:8]}) -- live only, will be deleted")
    for old, new in n["renamed"]:
        lines.append(f"  ~ node renamed {old!r} -> {new!r}")
    for name, details in n["changed"]:
        lines.append(f"  ~ node {name!r}: {', '.join(details)}")
    for key, details in sorted(diff["fields"].items()):
        lines.append(f"  ~ {key}: {', '.join(details)}")
    return lines


def confirm(prompt: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        log_fatal("refusing to push non-interactively without -y/--yes")
    return input(f"{prompt} [y/N] ").strip().lower() in ("y", "yes")


def write_back(wf_dir: Path, fetched: dict) -> list[str]:
    """Sync the server-owned fields in workflow.json with what the server now holds."""
    path = wf_dir / "workflow.json"
    meta = load_json(path)
    notes = []
    for key in ("id", "versionId", "active"):
        if key in fetched and meta.get(key) != fetched[key]:
            notes.append(f"{key}: {meta.get(key)!r} -> {fetched[key]!r}")
            meta[key] = fetched[key]
    if notes:
        dump_json(meta, path)
    return notes


def create_one(config: dict, wf_dir: Path, source: dict, args) -> bool:
    """First push of a workflow the instance has never seen. Returns True if created."""
    name = source.get("name") or wf_dir.name
    label = f"{wf_dir.name} ({name!r})"
    # name, nodes, connections and settings are what the create schema requires;
    # the optional keys are sent only when they hold something.
    required = ("name", "nodes", "connections", "settings")
    body = {k: v for k, v in build_body(source).items() if k in required or v}
    body.setdefault("settings", {"executionOrder": "v1"})
    write_out(f"{label}: not on the instance yet -- {len(source['nodes'])} node(s) to create")
    if args.dry_run:
        write_out("--dry-run: would POST /workflows")
        log_debug(dumps_json(body))
        return False
    # n8n allows two workflows with one name, and nothing here could tell them
    # apart afterwards, so a name that is already taken stops the create.
    cursor = None
    while True:
        params = {"limit": 250, **({"cursor": cursor} if cursor else {})}
        page = api_call(config, "GET", "/workflows", params=params)
        for wf in page.get("data") or []:
            if wf.get("name") == name:
                log_fatal(
                    f"{label}: a workflow with this name already exists ({wf.get('id')}). "
                    "Put that id in workflow.json to update it, or rename one of them."
                )
        cursor = page.get("nextCursor")
        if not cursor:
            break
    if not confirm(f"Create {name!r} on {config['base_url']} (it will not be published)?", args.yes):
        write_out(f"{label}: skipped")
        return False
    try:
        created = api_call(config, "POST", "/workflows", body=body, fatal=False)
    except ApiError as e:
        log_fatal(f"{label}: POST /workflows failed with HTTP {e.status}: {e.detail()}")
    fetched = api_call(config, "GET", f"/workflows/{created['id']}")
    src_ids = {n["id"] for n in source["nodes"]}
    new_ids = {n["id"] for n in fetched["nodes"]}
    if src_ids != new_ids:
        log_fatal(
            f"{label}: created as {created['id']}, but node ids did NOT survive -- "
            f"{len(src_ids - new_ids)} missing, {len(new_ids - src_ids)} unexpected. "
            "Export it and disassemble before doing anything else."
        )
    write_out(f"{label}: created as {fetched['id']}, {len(new_ids)} node ids preserved, not published")
    for note in write_back(wf_dir, fetched):
        write_out(f"  workflow.json {note}")
    return True


def push_one(config: dict, wf_dir: Path, args) -> bool:
    """Returns True if the workflow ended up in sync (pushed, or already was)."""
    source = reassemble_workflow(wf_dir)

    problems = check_expressions(source)
    if problems:
        log_fatal(f"{wf_dir}: refusing to push:\n" + "\n".join(f"  {msg}" for msg in problems))

    workflow_id = source.get("id")
    if not workflow_id:
        if not args.create:
            log_fatal(
                f"{wf_dir}: workflow.json has no 'id', so there's nothing to update. "
                "Pass --create to create it on the instance."
            )
        return create_one(config, wf_dir, source, args)

    try:
        live = api_call(config, "GET", f"/workflows/{workflow_id}", fatal=False)
    except ApiError as e:
        if e.status == 404:
            log_fatal(
                f"{wf_dir}: no workflow {workflow_id!r} on this instance. "
                "The id in workflow.json belongs to another instance: remove it and push with --create."
            )
        log_fatal(f"{wf_dir}: GET /workflows/{workflow_id} failed with HTTP {e.status}: {e.detail()}")

    diff = diff_workflow(live, source)
    label = f"{wf_dir.name} ({workflow_id}, {live['name']!r})"
    if is_empty(diff):
        write_out(f"{label}: already in sync, nothing to push")
        return True

    write_out(f"{label}:")
    for line in render_diff(diff):
        write_out(line)

    body = build_body(source)
    if args.dry_run:
        write_out(f"--dry-run: would PUT /workflows/{workflow_id}"
                  f"{'?publishIfActive=false' if args.draft else ''}")
        log_debug(dumps_json(body))
        return False

    if live.get("active") and not args.draft:
        question = f"Push and REPUBLISH {live['name']!r} (it is live now)?"
    elif live.get("active"):
        question = f"Push {live['name']!r} as a draft, leaving the published version running?"
    else:
        question = f"Push {live['name']!r} (not currently published)?"
    if not confirm(question, args.yes):
        write_out(f"{label}: skipped")
        return False

    params = {"publishIfActive": "false"} if args.draft else None
    try:
        api_call(config, "PUT", f"/workflows/{workflow_id}", params=params, body=body, fatal=False)
    except ApiError as e:
        if e.status == 409:
            log_fatal(
                f"{label}: HTTP 409 -- {e.detail()}\n"
                "The update itself was saved as a draft; publish it from the UI once the conflict clears."
            )
        log_fatal(f"{label}: PUT failed with HTTP {e.status}: {e.detail()}")

    fetched = api_call(config, "GET", f"/workflows/{workflow_id}")
    src_ids = {n["id"] for n in source["nodes"]}
    new_ids = {n["id"] for n in fetched["nodes"]}
    if src_ids != new_ids:
        log_fatal(
            f"{label}: node ids did NOT survive the push -- "
            f"{len(src_ids - new_ids)} missing, {len(new_ids - src_ids)} unexpected. "
            "Re-export and disassemble before doing anything else."
        )

    residual = diff_workflow(fetched, source)
    state = "published" if fetched.get("active") else "not published"
    write_out(f"{label}: pushed, {len(new_ids)} node ids preserved, {state}, versionId {fetched['versionId']}")
    if not is_empty(residual):
        write_out(f"{label}: WARNING -- the server did not store everything as sent:")
        for line in render_diff(residual):
            write_out(line)
    for note in write_back(wf_dir, fetched):
        write_out(f"  workflow.json {note}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("workflow_dir", nargs="?", help="a workflows/<slug> directory")
    parser.add_argument("--all", action="store_true", help="push every workflow directory")
    parser.add_argument("--dry-run", action="store_true", help="print the diff, send nothing")
    parser.add_argument("-y", "--yes", action="store_true", help="don't prompt before pushing")
    parser.add_argument(
        "--draft",
        action="store_true",
        help="save as a draft instead of republishing an already-published workflow",
    )
    parser.add_argument(
        "--create",
        action="store_true",
        help="create the workflow if its workflow.json has no id yet (never publishes it)",
    )
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)

    if args.all == bool(args.workflow_dir):
        parser.error("give exactly one of a workflow_dir or --all")

    if args.all:
        # Same rule as reassemble.py --all: a directory with no workflow.json yet (a
        # Data Table contract waiting on its first workflow) isn't a workflow to push.
        wf_dirs = sorted(p for p in WORKFLOWS_DIR.iterdir() if (p / "workflow.json").is_file())
    else:
        wf_dirs = [Path(args.workflow_dir)]
        if not (wf_dirs[0] / "workflow.json").exists():
            parser.error(f"{wf_dirs[0]} doesn't look like a workflow directory (no workflow.json)")

    config = load_config()
    for wf_dir in wf_dirs:
        push_one(config, wf_dir, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

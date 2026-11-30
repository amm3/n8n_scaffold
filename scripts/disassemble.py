#!/usr/bin/env python3
"""Explode raw n8n workflow export(s) into the workflows/ tree.

Usage:
    scripts/disassemble.py <path...>

Each <path> is either:
  - a single n8n workflow export (a JSON object with a "nodes" key), or
  - an n8n "export all" file (a JSON array of workflow objects), or
  - a directory, in which case every *.json file directly inside it is
    processed the same way (non-recursive).

Flags:
  --dry-run     report what would change, write nothing
  -y, --yes     don't prompt before deleting stale node files
  -v, -vv       increase output verbosity (info, then debug)
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from n8n_repo.connections import flatten_connections
from n8n_repo.jsonio import dump_json, load_json, read_text_file
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_debug, log_warning
from n8n_repo.nodefiles import list_node_def_files, sidecar_files_for_stem
from n8n_repo.sidecars import extract_sidecars, write_sidecars
from n8n_repo.slugify import node_stem, slugify

WORKFLOWS_DIR = REPO_ROOT / "workflows"


def iter_workflow_dicts(paths: list[str]):
    for raw_path in paths:
        p = Path(raw_path)
        if p.is_dir():
            files = sorted(p.glob("*.json"))
        else:
            files = [p]
        for f in files:
            log_debug(f"loading {f}")
            data = load_json(f)
            if isinstance(data, list):
                for wf in data:
                    yield f, wf
            elif isinstance(data, dict) and "nodes" in data:
                yield f, data
            else:
                log_warning(f"skipping {f}: doesn't look like an n8n workflow export")


def find_existing_workflow_dir(workflow_id: str) -> Path | None:
    if not WORKFLOWS_DIR.exists():
        return None
    for wf_json in WORKFLOWS_DIR.glob("*/workflow.json"):
        try:
            data = load_json(wf_json)
        except Exception:
            continue
        if data.get("id") == workflow_id:
            return wf_json.parent
    return None


def confirm(prompt: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    reply = input(f"{prompt} [y/N] ").strip().lower()
    return reply in ("y", "yes")


def process_workflow(wf: dict, dry_run: bool, assume_yes: bool) -> None:
    workflow_id = wf.get("id")
    name = wf.get("name", "(unnamed)")
    slug = slugify(name)
    report: list[str] = []
    log_debug(f"processing workflow {name!r} ({workflow_id})")

    existing_dir = find_existing_workflow_dir(workflow_id) if workflow_id else None
    target_dir = WORKFLOWS_DIR / slug

    if existing_dir and existing_dir != target_dir:
        report.append(f"~ workflow renamed: \"{existing_dir.name}\" -> \"{slug}\"")
        if not dry_run:
            WORKFLOWS_DIR.mkdir(parents=True, exist_ok=True)
            existing_dir.rename(target_dir)
    elif existing_dir is None:
        report.append(f"+ new workflow: \"{name}\" ({workflow_id})")
        if not dry_run:
            target_dir.mkdir(parents=True, exist_ok=True)

    nodes_dir = target_dir / "nodes"
    if not dry_run:
        nodes_dir.mkdir(parents=True, exist_ok=True)

    # Existing node-definition files -> id -> (path, stem)
    existing_by_id: dict[str, tuple[Path, str]] = {}
    for def_path in list_node_def_files(nodes_dir):
        try:
            existing_node = load_json(def_path)
        except Exception:
            continue
        existing_by_id[existing_node.get("id")] = (def_path, def_path.stem)
    log_debug(f"found {len(existing_by_id)} existing node file(s) in {nodes_dir}")

    incoming_nodes = wf.get("nodes", [])
    log_debug(f"{len(incoming_nodes)} node(s) in incoming workflow")
    incoming_ids = set()
    name_to_id: dict[str, str] = {}

    added, renamed, modified, unchanged = [], [], [], []

    for node in incoming_nodes:
        node_id = node["id"]
        node_name = node["name"]
        incoming_ids.add(node_id)
        name_to_id[node_name] = node_id
        stem = node_stem(node_name, node_id)
        new_def_path = nodes_dir / f"{stem}.json"
        content, sidecars = extract_sidecars(node, stem)

        prior = existing_by_id.get(node_id)
        if prior is None:
            added.append(node_name)
        else:
            old_path, old_stem = prior
            if old_stem != stem:
                old_name_guess = old_stem.rsplit("__", 1)[0].replace("-", " ")
                renamed.append(f"\"{old_name_guess}\" -> \"{node_name}\"")
            else:
                old_content = load_json(old_path)
                old_sidecars = {
                    p.name: read_text_file(p) for p in sidecar_files_for_stem(nodes_dir, old_stem)
                }
                if old_content == content and old_sidecars == sidecars:
                    unchanged.append(node_name)
                else:
                    modified.append(node_name)
            if not dry_run:
                for stale in sidecar_files_for_stem(nodes_dir, old_stem):
                    stale.unlink()
                if old_stem != stem:
                    old_path.unlink()

        if not dry_run:
            dump_json(content, new_def_path)
            write_sidecars(nodes_dir, sidecars)

    removed = [
        (old_path, old_stem)
        for nid, (old_path, old_stem) in existing_by_id.items()
        if nid not in incoming_ids
    ]
    if removed:
        names = [s.rsplit("__", 1)[0].replace("-", " ") for _, s in removed]
        report.append(f"- removed nodes: {', '.join(names)}")
        if not dry_run:
            if confirm(f"Delete {len(removed)} stale node file(s) from \"{name}\"?", assume_yes):
                for old_path, old_stem in removed:
                    for stale in sidecar_files_for_stem(nodes_dir, old_stem):
                        stale.unlink()
                    old_path.unlink()
            else:
                report.append("  (kept on disk -- rerun with confirmation to remove)")

    if added:
        report.append(f"+ added nodes: {', '.join(added)}")
    if renamed:
        report.append(f"~ renamed nodes: {', '.join(renamed)}")
    if modified:
        report.append(f"M modified nodes: {', '.join(modified)}")
    if not (added or renamed or modified or removed) and existing_dir is not None:
        report.append("  no node changes")

    if not dry_run:
        edges = flatten_connections(wf.get("connections", {}), name_to_id)
        dump_json(edges, target_dir / "connections.json")

        pin_data = wf.get("pinData") or {}
        pin_data_path = target_dir / "pin-data.json"
        if pin_data:
            dump_json(pin_data, pin_data_path)
        elif pin_data_path.exists():
            pin_data_path.unlink()

        workflow_meta = {k: v for k, v in wf.items() if k not in ("nodes", "connections", "pinData")}
        dump_json(workflow_meta, target_dir / "workflow.json")

    print(f"\n{name} ({workflow_id}):")
    for line in report:
        print(f"  {line}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paths", nargs="+", help="exported workflow JSON file(s) or director(y/ies)")
    parser.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    parser.add_argument("-y", "--yes", action="store_true", help="don't prompt before deleting stale files")
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)

    log_debug(f"processing {len(args.paths)} path(s): {args.paths}")
    for _src_file, wf in iter_workflow_dicts(args.paths):
        process_workflow(wf, dry_run=args.dry_run, assume_yes=args.yes)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

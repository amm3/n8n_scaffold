"""Rebuild a workflows/<slug>/ directory into the JSON shape n8n expects.

Lives in the package rather than in reassemble.py because two entry points
need it: reassemble.py (writes it to a file for a UI import) and
push_workflow.py (sends it to a live instance). Pure reader of workflows/ --
never writes back into it.
"""
from __future__ import annotations

from pathlib import Path

from n8n_repo.connections import rebuild_connections
from n8n_repo.jsonio import load_json
from n8n_repo.logutil import log_debug
from n8n_repo.nodefiles import list_node_def_files
from n8n_repo.sidecars import inline_sidecars

# Key order n8n itself uses in an export, as observed in real exports.
KEY_ORDER = [
    "name",
    "nodes",
    "pinData",
    "connections",
    "active",
    "settings",
    "versionId",
    "meta",
    "nodeGroups",
    "id",
    "tags",
]


def reassemble_workflow(wf_dir: Path) -> dict:
    log_debug(f"reassembling {wf_dir}")
    workflow_meta = load_json(wf_dir / "workflow.json")
    nodes_dir = wf_dir / "nodes"

    nodes = []
    id_to_name: dict[str, str] = {}
    name_to_id: dict[str, str] = {}
    def_paths = list_node_def_files(nodes_dir)
    log_debug(f"found {len(def_paths)} node file(s) in {nodes_dir}")
    for def_path in def_paths:
        raw = load_json(def_path)
        resolved = inline_sidecars(raw, nodes_dir)
        nodes.append(resolved)
        id_to_name[resolved["id"]] = resolved["name"]
        name_to_id[resolved["name"]] = resolved["id"]
    nodes.sort(key=lambda n: n["name"])

    connections_path = wf_dir / "connections.json"
    edges = load_json(connections_path) if connections_path.exists() else []
    connections = rebuild_connections(edges, id_to_name, name_to_id)

    pin_data_path = wf_dir / "pin-data.json"
    pin_data = load_json(pin_data_path) if pin_data_path.exists() else {}

    injected = {"nodes": nodes, "pinData": pin_data, "connections": connections}
    remaining = dict(workflow_meta)
    result = {}
    for key in KEY_ORDER:
        if key in injected:
            result[key] = injected[key]
        elif key in remaining:
            result[key] = remaining.pop(key)
    for k, v in remaining.items():
        result[k] = v
    return result

"""Helpers for telling a node-definition file apart from its sidecar files
within a workflow's nodes/ directory.

A node-definition file is named '<stem>.json' where stem ('<slug>__<id8>')
never itself contains a dot. A sidecar is named '<stem>.<dotted-field-path><ext>',
which always contains at least one extra dot before its extension. So "exactly
one dot in the filename" reliably picks out definition files.
"""

import re
from pathlib import Path

_NODE_DEF_RE = re.compile(r"^[^.]+\.json$")


def is_node_def_file(filename: str) -> bool:
    return bool(_NODE_DEF_RE.match(filename))


def list_node_def_files(nodes_dir: Path) -> list[Path]:
    if not nodes_dir.exists():
        return []
    return sorted(p for p in nodes_dir.iterdir() if p.is_file() and is_node_def_file(p.name))


def sidecar_files_for_stem(nodes_dir: Path, stem: str) -> list[Path]:
    if not nodes_dir.exists():
        return []
    prefix = f"{stem}."
    return [
        p
        for p in nodes_dir.iterdir()
        if p.is_file() and p.name.startswith(prefix) and not is_node_def_file(p.name)
    ]

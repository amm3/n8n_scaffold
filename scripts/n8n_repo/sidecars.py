"""Extraction of long multi-line string parameter values into sidecar files.

A node's parameters (and its top-level `notes` field, if present) are walked
recursively. Any string leaf containing a newline is pulled out into its own
file next to the node's JSON, and replaced in place with a `{"$ref": "<file>"}`
sentinel -- a single-key object shape that real n8n parameter values never take.
"""

from pathlib import Path
from typing import Any

from .jsonio import read_text_file, write_text_file

EXT_BY_FIELD = {
    "jscode": ".js",
    "functioncode": ".js",
    "pycode": ".py",
    "html": ".html",
    "css": ".css",
    "text": ".md",
    "prompt": ".md",
    "systemmessage": ".md",
    "markdown": ".md",
    "message": ".md",
    "notes": ".md",
    "jsonbody": ".json",
    "sql": ".sql",
}
DEFAULT_EXT = ".txt"

SIDECAR_TOP_LEVEL_FIELDS = ("parameters", "notes")


def _ext_for(leaf_key: str) -> str:
    return EXT_BY_FIELD.get(leaf_key.lower(), DEFAULT_EXT)


def _is_ref(obj: Any) -> bool:
    return isinstance(obj, dict) and set(obj.keys()) == {"$ref"} and isinstance(obj["$ref"], str)


def extract_sidecars(node: dict, stem: str) -> tuple[dict, dict[str, str]]:
    """Returns (node_with_refs, {sidecar_filename: content})."""
    sidecars: dict[str, str] = {}

    def walk(obj: Any, path_parts: list[str]) -> Any:
        if isinstance(obj, dict):
            return {k: walk(v, path_parts + [k]) for k, v in obj.items()}
        if isinstance(obj, list):
            return [walk(v, path_parts + [str(i)]) for i, v in enumerate(obj)]
        if isinstance(obj, str) and "\n" in obj:
            field_path = ".".join(path_parts)
            leaf_key = path_parts[-1] if path_parts else "value"
            filename = f"{stem}.{field_path}{_ext_for(leaf_key)}"
            sidecars[filename] = obj
            return {"$ref": filename}
        return obj

    new_node = dict(node)
    for top_key in SIDECAR_TOP_LEVEL_FIELDS:
        if top_key in node:
            new_node[top_key] = walk(node[top_key], [top_key])
    return new_node, sidecars


def inline_sidecars(node: dict, sidecar_dir: Path) -> dict:
    """Inverse of extract_sidecars: resolve every {"$ref": ...} back to its string content."""

    def walk(obj: Any) -> Any:
        if _is_ref(obj):
            return read_text_file(sidecar_dir / obj["$ref"])
        if isinstance(obj, dict):
            return {k: walk(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [walk(v) for v in obj]
        return obj

    return walk(node)


def write_sidecars(sidecar_dir: Path, sidecars: dict[str, str]) -> None:
    for filename, content in sidecars.items():
        write_text_file(sidecar_dir / filename, content)

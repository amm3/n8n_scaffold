"""Checks a reassembled workflow for mistakes n8n only reports at runtime.

Everything here is about failures that are invisible locally and silent in the
UI until a node actually runs -- so push_workflow.py refuses the push rather
than letting a dead node sit in a live workflow until the next scheduled run.
"""

from __future__ import annotations

from typing import Any

LINTED_NODE_FIELDS = ("parameters", "notes")


def _expression_bodies(text: str):
    """The text n8n will try to parse for each {{ }} block in a parameter value.

    n8n ends a block at the first `}}` it finds, string literals included, so
    this reproduces that split rather than matching braces properly.
    """
    rest = text
    while True:
        start = rest.find("{{")
        if start == -1:
            return
        end = rest.find("}}", start + 2)
        if end == -1:
            return
        yield rest[start + 2 : end]
        rest = rest[end + 2 :]


def _unbalanced_expressions(node: dict) -> list[str]:
    """Dotted paths in `node` whose expression body has lopsided braces.

    A body with more `{` than `}` means the expression the author wrote ran on
    past the `}}` that n8n stopped at -- almost always a JSON example inside a
    quoted string, as in {"filter": {"status": "open"}}. What n8n
    parses is then cut off mid-literal, and the node throws "invalid syntax"
    for every item, before it resolves anything.
    """
    found: list[str] = []

    def walk(obj: Any, path_parts: list[str]) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                walk(v, path_parts + [str(k)])
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, path_parts + [str(i)])
        elif isinstance(obj, str) and obj.startswith("="):
            for body in _expression_bodies(obj):
                if body.count("{") != body.count("}"):
                    found.append(".".join(path_parts))
                    return

    for field in LINTED_NODE_FIELDS:
        if field in node:
            walk(node[field], [field])
    return found


def check_expressions(workflow: dict) -> list[str]:
    """Problems found in `workflow`, one readable line each. Empty means clean."""
    problems = []
    for node in workflow.get("nodes") or []:
        for path in _unbalanced_expressions(node):
            problems.append(
                f"node {node.get('name')!r}: {path} has an expression with unbalanced "
                "braces. n8n closes a {{ }} block at the first }} even inside a quoted "
                "string, so this resolves to \"invalid syntax\" at runtime. Rewrite it "
                "without braces, or space them apart so no }} appears."
            )
    return problems

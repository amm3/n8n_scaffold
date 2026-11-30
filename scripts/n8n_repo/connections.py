"""Translate between n8n's native connections shape (nested arrays keyed by
source node NAME) and our flat, id-keyed edge list.

Native shape:
    {
      "<source name>": {
        "<connection type e.g. main>": [
          [ {"node": "<target name>", "type": "main", "index": 0}, ... ],  # output index 0
          [ ... ]                                                          # output index 1
        ]
      }
    }
Trailing unconnected output indices are omitted entirely (confirmed against
real exports: an `If` node with only its true branch wired emits a single-slot
array, not a two-slot array with an empty second entry).
"""

from collections import defaultdict
from typing import Any


def flatten_connections(native: dict, name_to_id: dict[str, str]) -> list[dict]:
    edges: list[dict] = []
    for from_name, by_type in native.items():
        from_id = name_to_id.get(from_name)
        if from_id is None:
            raise ValueError(f"connections reference unknown source node name: {from_name!r}")
        for conn_type, outputs in by_type.items():
            for output_index, targets in enumerate(outputs):
                for target in targets or []:
                    to_name = target["node"]
                    to_id = name_to_id.get(to_name)
                    if to_id is None:
                        raise ValueError(f"connections reference unknown target node name: {to_name!r}")
                    edges.append(
                        {
                            "from": {"id": from_id, "name": from_name},
                            "output": conn_type,
                            "outputIndex": output_index,
                            "to": {"id": to_id, "name": to_name},
                            "inputIndex": target.get("index", 0),
                        }
                    )
    edges.sort(
        key=lambda e: (
            e["from"]["name"],
            e["output"],
            e["outputIndex"],
            e["to"]["name"],
            e["inputIndex"],
        )
    )
    return edges


def _resolve(ref: dict, id_to_name: dict[str, str], name_to_id: dict[str, str], role: str) -> str:
    ref_id = ref.get("id")
    if ref_id is not None and ref_id in id_to_name:
        return id_to_name[ref_id]
    ref_name = ref.get("name")
    if ref_name is not None and ref_name in name_to_id:
        return ref_name
    raise ValueError(f"connections.json {role} edge references unknown node: {ref!r}")


def rebuild_connections(
    edges: list[dict], id_to_name: dict[str, str], name_to_id: dict[str, str]
) -> dict[str, Any]:
    # from_name -> conn_type -> {output_index: [target, ...]}
    groups: dict[str, dict[str, dict[int, list]]] = defaultdict(lambda: defaultdict(dict))
    for e in edges:
        from_name = _resolve(e["from"], id_to_name, name_to_id, "from")
        to_name = _resolve(e["to"], id_to_name, name_to_id, "to")
        conn_type = e["output"]
        out_idx = e["outputIndex"]
        bucket = groups[from_name][conn_type].setdefault(out_idx, [])
        bucket.append({"node": to_name, "type": conn_type, "index": e.get("inputIndex", 0)})

    native: dict[str, Any] = {}
    for from_name in sorted(groups.keys()):
        native[from_name] = {}
        for conn_type in sorted(groups[from_name].keys()):
            idx_map = groups[from_name][conn_type]
            max_idx = max(idx_map.keys())
            native[from_name][conn_type] = [idx_map.get(i, []) for i in range(max_idx + 1)]
    return native

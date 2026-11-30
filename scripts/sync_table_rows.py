#!/usr/bin/env python3
"""Push rows from repo JSON files into n8n Data Tables, upserting on one key column.

Talks to a live n8n instance, like create_data_table.py. Reads N8N_BASE_URL and
N8N_API_KEY from .env in the repo root (see .env.example); real environment
variables win over it.

Why this exists: some tables hold configuration or prose that gets iterated on
-- category definitions, rubrics, a list of sites to poll -- and that belongs
where git can diff and review it, not in a table cell. The repo file is the
source of truth and this script is the one-way push into n8n. It knows nothing
about any one table: each file names its own table and key column.

A file holds one block, or a list of them:

    {
      "table": "Demo Triage Categories",   # the Data Table's name; must match exactly one table
      "key": "category",                   # the column that identifies a row
      "rows": [{"category": "billing", "definition": "...", "active": true}, ...]
    }

Each row is matched on its key column alone, so every upsert carries a single
condition and there is no matchType to get wrong. A column a row leaves out keeps
whatever the table holds: an update sends the table's current values for it.

The script compares first and writes only rows that are new or differ, so
re-running an unchanged file sends nothing and leaves updatedAt alone. It never
deletes. A table row whose key isn't in the file is listed and left where it is;
retire a row by giving it an `active: false` column in the file instead, since
other rows may still point at it.

Usage:
    scripts/sync_table_rows.py workflows/demo-triage/categories.json --dry-run
    scripts/sync_table_rows.py workflows/demo-triage/categories.json

--dry-run still sends each changed row, with n8n's server-side dryRun set, so the
preview exercises the real request without writing anything.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from create_data_table import list_tables
from n8n_repo.api import api_call, load_config
from n8n_repo.jsonio import load_json
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_fatal, write_out


def key_filter(column: str, value: str) -> dict:
    return {"type": "and", "filters": [{"columnName": column, "condition": "eq", "value": value}]}


def load_blocks(paths: list[str]) -> list[dict]:
    blocks = []
    for path in paths:
        data = load_json(Path(path))
        for block in data if isinstance(data, list) else [data]:
            if not isinstance(block, dict):
                log_fatal(f"{path}: each block must be an object with table, key and rows")
            table, key, rows = block.get("table"), block.get("key"), block.get("rows")
            if not isinstance(table, str) or not table.strip():
                log_fatal(f'{path}: a block needs a non-empty "table"')
            if not isinstance(key, str) or not key.strip():
                log_fatal(f'{path}: block for {table!r} needs a non-empty "key"')
            if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
                log_fatal(f'{path}: block for {table!r} needs "rows" to be an array of objects')
            blocks.append({"path": path, "table": table, "key": key, "rows": rows})
    return blocks


def find_table(tables: list[dict], name: str) -> dict:
    matches = [t for t in tables if t["name"] == name]
    if not matches:
        log_fatal(f"no data table named {name!r} -- create it first with scripts/create_data_table.py")
    if len(matches) > 1:
        ids = ", ".join(t["id"] for t in matches)
        log_fatal(f"{len(matches)} data tables are named {name!r} ({ids}); rename all but one first")
    return matches[0]


def type_ok(value, column_type: str) -> bool:
    if value is None:
        return True
    if column_type in ("string", "date"):
        return isinstance(value, str)
    if column_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if column_type == "boolean":
        return isinstance(value, bool)
    return False


def same(a, b, column_type: str) -> bool:
    # n8n hands back null for a string column nothing was ever written to, and the
    # files write "" for "nothing here"; treating them alike keeps re-runs quiet.
    if column_type == "string":
        return (a or "") == (b or "")
    if column_type == "number" and a is not None and b is not None:
        return float(a) == float(b)
    return a == b


def check_rows(block: dict, columns: dict[str, str]) -> None:
    key, where = block["key"], f"{block['path']} ({block['table']})"
    if key not in columns:
        log_fatal(f"{where}: key column {key!r} is not a column of the table")
    seen = set()
    for row in block["rows"]:
        value = row.get(key)
        if not isinstance(value, str) or not value.strip():
            log_fatal(f"{where}: every row needs a non-empty string {key!r}; got {row!r}")
        if value in seen:
            log_fatal(f"{where}: duplicate {key} {value!r}")
        seen.add(value)
        for column, cell in row.items():
            if column not in columns:
                log_fatal(f"{where}: row {value!r} has column {column!r}, which the table doesn't")
            if not type_ok(cell, columns[column]):
                log_fatal(f"{where}: row {value!r} column {column!r} is {cell!r}, not a {columns[column]}")


def table_rows(config: dict, table_id: str) -> list[dict]:
    # The rows endpoint pages only by nextCursor; a skip parameter is silently ignored.
    rows, cursor = [], None
    while True:
        params = {"limit": 200}
        if cursor:
            params["cursor"] = cursor
        page = api_call(config, "GET", f"/data-tables/{table_id}/rows", params=params)
        rows.extend(page["data"])
        cursor = page.get("nextCursor")
        if not cursor:
            return rows


def column_types(table: dict) -> dict[str, str]:
    return {c["name"]: c["type"] for c in table["columns"]}


def sync_block(config: dict, table: dict, block: dict, dry_run: bool) -> None:
    columns = column_types(table)
    key = block["key"]

    present: dict[str, dict] = {}
    for row in table_rows(config, table["id"]):
        value = row.get(key)
        if value in present:
            log_fatal(f"{table['name']}: two rows already share {key} {value!r}; fix the table by hand first")
        present[value] = row

    writes, unchanged = [], 0
    for row in block["rows"]:
        current = present.get(row[key])
        if current is None:
            writes.append((row, row, []))
            continue
        changed = [c for c, cell in row.items() if not same(cell, current.get(c), columns[c])]
        if not changed:
            unchanged += 1
            continue
        merged = {c: current.get(c) for c in columns}
        merged.update(row)
        writes.append((row, merged, changed))

    inserts = sum(1 for _, _, changed in writes if not changed)
    write_out(f"{table['name']} ({table['id']}): {inserts} to insert, "
              f"{len(writes) - inserts} to update, {unchanged} unchanged")
    for row, data, changed in writes:
        body = {"filter": key_filter(key, row[key]), "data": data, "dryRun": dry_run}
        api_call(config, "POST", f"/data-tables/{table['id']}/rows/upsert", body=body)
        verb = "updated" if changed else "inserted"
        if dry_run:
            verb = "would update" if changed else "would insert"
        detail = f": {', '.join(changed)}" if changed else ""
        write_out(f"  {verb} {row[key]!r}{detail}")

    in_file = {row[key] for row in block["rows"]}
    stale = sorted(str(k) for k in present if k not in in_file)
    if stale:
        write_out(f"  {len(stale)} row(s) in the table are not in the file (left alone): "
                  f"{', '.join(map(repr, stale))}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="+", help="JSON files of {table, key, rows} blocks")
    parser.add_argument("--dry-run", action="store_true", help="report what would change without writing")
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)

    # Every block is checked against its live table before anything is sent, so a
    # typo in the last file can't leave the first one half-synced.
    blocks = load_blocks(args.files)
    config = load_config()
    tables = list_tables(config)
    resolved = []
    for block in blocks:
        table = find_table(tables, block["table"])
        check_rows(block, column_types(table))
        resolved.append((table, block))
    for table, block in resolved:
        sync_block(config, table, block, args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

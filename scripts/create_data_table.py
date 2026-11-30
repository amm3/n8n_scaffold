#!/usr/bin/env python3
"""Create an n8n Data Table from a JSON spec, over the Public REST API.

Talks to a live n8n instance, like export_latest_execution.py and unlike
disassemble.py/reassemble.py. Reads N8N_BASE_URL and N8N_API_KEY from .env in
the repo root (see .env.example); real environment variables win over it.

Why this exists rather than a seed CSV: a table made by importing a CSV in the
n8n UI infers `text` for every column unless the CSV carries a placeholder row
to steer it. This endpoint takes column types explicitly, so a table created
here needs no placeholder row and no manual cleanup afterwards. Keeping the
spec in the repo also means a table's shape is reviewed like code.

A spec file looks like:

    {
      "name": "Demo Tickets",
      "columns": [
        {"name": "ticket_id", "type": "string"},
        {"name": "word_count", "type": "number"}
      ]
    }

Types are string | number | boolean | date. Column names must start with a
letter and hold only letters, digits and underscores (n8n's own constraint).

Usage:
    scripts/create_data_table.py --list
    scripts/create_data_table.py spec.json            # create, or report existing
    scripts/create_data_table.py spec.json --dry-run   # print the request, send nothing
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from n8n_repo.api import api_call, load_config
from n8n_repo.jsonio import dumps_json, load_json
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_fatal, write_out

VALID_TYPES = ("string", "number", "boolean", "date")
COLUMN_NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,62}$")


def list_tables(config: dict) -> list[dict]:
    return api_call(config, "GET", "/data-tables", params={"limit": 100})["data"]


def describe(table: dict) -> str:
    cols = sorted(table.get("columns", []), key=lambda c: c.get("index", 0))
    rendered = ", ".join(f"{c['name']}:{c['type']}" for c in cols)
    return f"{table['id']}  {table['name']!r}\n    {rendered}"


def validate_spec(spec: dict) -> None:
    if not isinstance(spec.get("name"), str) or not spec["name"].strip():
        log_fatal('spec needs a non-empty "name"')
    columns = spec.get("columns")
    if not isinstance(columns, list) or not columns:
        log_fatal('spec needs a non-empty "columns" array')
    seen = set()
    for col in columns:
        name, ctype = col.get("name"), col.get("type")
        if not isinstance(name, str) or not COLUMN_NAME_RE.match(name):
            log_fatal(
                f"column name {name!r} is not usable: it must start with a letter and "
                "contain only letters, digits and underscores (max 63 characters)"
            )
        if name in seen:
            log_fatal(f"duplicate column name: {name!r}")
        seen.add(name)
        if ctype not in VALID_TYPES:
            log_fatal(f"column {name!r} has type {ctype!r}; must be one of {', '.join(VALID_TYPES)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("spec", nargs="?", help="JSON file with {name, columns:[{name,type}], projectId?}")
    parser.add_argument("--list", action="store_true", help="list existing data tables and exit")
    parser.add_argument("--dry-run", action="store_true", help="print the request body without sending it")
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)

    config = load_config()

    if args.list:
        for table in list_tables(config):
            write_out(describe(table))
        return 0

    if not args.spec:
        parser.error("a spec file is required unless --list is given")

    spec = load_json(Path(args.spec))
    validate_spec(spec)

    body = {"name": spec["name"], "columns": [{"name": c["name"], "type": c["type"]} for c in spec["columns"]]}
    if spec.get("projectId"):
        body["projectId"] = spec["projectId"]

    if args.dry_run:
        sys.stdout.write(dumps_json(body))
        return 0

    # Idempotent by name: re-running after a partial setup should print the id
    # you need rather than making a second table with the same name, which n8n
    # allows and which would then be ambiguous in every node's resource locator.
    for table in list_tables(config):
        if table["name"] == spec["name"]:
            write_out("a data table with this name already exists; not creating another")
            write_out(describe(table))
            return 0

    created = api_call(config, "POST", "/data-tables", body=body)
    write_out("created")
    write_out(describe(created))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

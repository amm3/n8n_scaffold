#!/usr/bin/env python3
"""Export the full execution detail (JSON) of the most-recently-run n8n workflow.

Talks to a live n8n instance over its Public REST API -- unlike
disassemble.py/reassemble.py, which only ever touch local files.

Usage:
    scripts/export_latest_execution.py                    # prints JSON to stdout
    scripts/export_latest_execution.py -o latest.json      # writes to a file
    scripts/export_latest_execution.py --list              # list recently-run workflows
    scripts/export_latest_execution.py -w "Demo Triage"            # by name
    scripts/export_latest_execution.py -w AbCdEfGhIjKlMnOp          # by id

Reads N8N_BASE_URL and N8N_API_KEY from a .env file in the repo root (see
.env.example). Real environment variables of the same name take precedence
over the .env file.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from n8n_repo.api import ApiError, api_call, api_get, load_config
from n8n_repo.jsonio import dumps_json
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_fatal, log_warning, write_status

DEFAULT_SCAN_LIMIT = 50


def fetch_all_workflows(config: dict) -> list[dict]:
    workflows: list[dict] = []
    cursor = None
    while True:
        params = {"limit": 250}
        if cursor:
            params["cursor"] = cursor
        resp = api_get(config, "/workflows", params=params)
        workflows.extend(resp.get("data") or [])
        cursor = resp.get("nextCursor")
        if not cursor:
            break
    return workflows


def resolve_workflow_filter(config: dict, value: str) -> tuple[str, str | None]:
    """Resolve a --workflow value (an id, an exact name, or a unique name substring)
    to (workflow_id, name)."""
    workflows = fetch_all_workflows(config)

    for wf in workflows:
        if wf.get("id") == value:
            return wf["id"], wf.get("name")

    lowered = value.lower()

    def format_candidates(candidates: list[dict]) -> str:
        return "\n".join(f"  {wf.get('id')}  {wf.get('name')}" for wf in candidates)

    exact_matches = [wf for wf in workflows if (wf.get("name") or "").lower() == lowered]
    if len(exact_matches) == 1:
        return exact_matches[0]["id"], exact_matches[0].get("name")
    if len(exact_matches) > 1:
        log_fatal(f"Multiple workflows are named {value!r}; use the id instead:\n{format_candidates(exact_matches)}")

    substring_matches = [wf for wf in workflows if lowered in (wf.get("name") or "").lower()]
    if len(substring_matches) == 1:
        return substring_matches[0]["id"], substring_matches[0].get("name")
    if len(substring_matches) > 1:
        log_fatal(
            f"{len(substring_matches)} workflows match {value!r}; be more specific or use the id:\n"
            f"{format_candidates(substring_matches)}"
        )

    log_fatal(f"No workflow found matching id or name {value!r}. Use --list to see available workflows.")


def fetch_latest_execution_id(config: dict, scan_limit: int, workflow_id: str | None = None) -> str:
    params = {"limit": scan_limit}
    if workflow_id:
        params["workflowId"] = workflow_id
        write_status(f"Scanning the {scan_limit} most recent executions of workflow {workflow_id}...")
    else:
        write_status(f"Scanning the {scan_limit} most recent executions...")
    resp = api_get(config, "/executions", params=params)
    executions = resp.get("data") or []
    if not executions:
        target = f"workflow {workflow_id}" if workflow_id else "this n8n instance"
        log_fatal(f"No executions found for {target}")
    latest = max(executions, key=lambda e: e.get("startedAt") or "")
    return latest["id"]


def list_recent_workflows(config: dict, scan_limit: int) -> str:
    write_status(f"Scanning the {scan_limit} most recent executions...")
    resp = api_get(config, "/executions", params={"limit": scan_limit})
    executions = resp.get("data") or []
    if not executions:
        log_fatal("No executions found on this n8n instance")

    latest_by_workflow: dict[str, dict] = {}
    for ex in executions:
        wf_id = ex.get("workflowId")
        if not wf_id:
            continue
        current = latest_by_workflow.get(wf_id)
        if current is None or (ex.get("startedAt") or "") > (current.get("startedAt") or ""):
            latest_by_workflow[wf_id] = ex

    write_status("Looking up workflow names...")
    names = {wf["id"]: wf.get("name") for wf in fetch_all_workflows(config)}

    rows = sorted(latest_by_workflow.values(), key=lambda e: e.get("startedAt") or "", reverse=True)
    lines = [
        "\t".join(
            [
                ex["workflowId"],
                names.get(ex["workflowId"]) or "(unknown workflow)",
                ex.get("status", "unknown"),
                ex.get("startedAt", "?"),
            ]
        )
        for ex in rows
    ]
    return "\n".join(lines) + "\n"


def fetch_execution_detail(config: dict, execution_id: str) -> dict:
    write_status(f"Fetching full detail for execution {execution_id}...")
    return api_get(config, f"/executions/{execution_id}", params={"includeData": "true"})


def resolve_workflow_name(config: dict, detail: dict) -> str | None:
    name = (detail.get("workflowData") or {}).get("name")
    if name:
        return name
    workflow_id = detail.get("workflowId")
    if not workflow_id:
        return None
    try:
        workflow = api_call(config, "GET", f"/workflows/{workflow_id}", fatal=False)
        return workflow.get("name")
    except ApiError as e:
        log_warning(f"Could not look up name for workflow {workflow_id}: {e}")
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-o", "--output", help="write to this file instead of stdout")
    parser.add_argument(
        "--scan-limit",
        type=int,
        default=DEFAULT_SCAN_LIMIT,
        help=f"how many recent executions to inspect (default: {DEFAULT_SCAN_LIMIT})",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--list",
        action="store_true",
        help="list recently-executed workflows (id, name, last status, last run time) instead of exporting",
    )
    mode_group.add_argument(
        "-w",
        "--workflow",
        help="only consider executions of this workflow, matched by id, exact name, or a unique name substring",
    )
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)

    config = load_config()

    if args.list:
        text = list_recent_workflows(config, args.scan_limit)
    else:
        workflow_id = None
        if args.workflow:
            workflow_id, filter_name = resolve_workflow_filter(config, args.workflow)
            write_status(f"Filtering to workflow '{filter_name}' ({workflow_id})")

        execution_id = fetch_latest_execution_id(config, args.scan_limit, workflow_id)
        detail = fetch_execution_detail(config, execution_id)
        workflow_name = resolve_workflow_name(config, detail)

        status = detail.get("status", "unknown")
        started_at = detail.get("startedAt", "?")
        write_status(
            f"Execution {execution_id} for workflow '{workflow_name or detail.get('workflowId')}' "
            f"-- status={status}, started={started_at}"
        )
        text = dumps_json(detail)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        write_status(f"Wrote {out_path}")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

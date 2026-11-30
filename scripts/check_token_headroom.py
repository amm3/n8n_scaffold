#!/usr/bin/env python3
"""Flag Anthropic model calls that ran out of output budget.

An LLM call whose `completionTokens` lands exactly on its configured `max_tokens`
was cut off mid-generation. Sometimes that is loud -- the structured-output parser
rejects the truncated JSON and the workflow says so. Sometimes it is silent: the
auto-fix repairs it into valid-but-incomplete output, or the call was prose that
nothing validates. This finds both.

It has to run from outside n8n. A Code node cannot see a model node's token usage:
`$('Node').all()` reads a node's `main` output, and model nodes emit only under
`ai_languageModel`, so there is no `main` branch to read.

The cap is read from each execution's own `workflowData`, not from the workflow as
it stands today, so historical runs are judged against the cap they actually ran
with. A node with no `maxTokensToSample` set inherits LangChain's 4096 default --
n8n only sends `max_tokens` itself when a thinking mode is active.

OpenAI nodes are skipped: they report `tokenUsageEstimate` rather than authoritative
usage, so there is nothing trustworthy to compare.

Usage:
    scripts/check_token_headroom.py                     # newest run of each workflow
    scripts/check_token_headroom.py -w "Demo Triage"     # one workflow, by name or id
    scripts/check_token_headroom.py -e 4996              # one execution
    scripts/check_token_headroom.py --warn-at 0.75       # widen the near-cap warning

Exits 1 if any call sat exactly on its cap, so it can be wired to cron or launchd.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from n8n_repo.api import api_get, load_config
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_fatal, write_out, write_status

ANTHROPIC_NODE = "@n8n/n8n-nodes-langchain.lmChatAnthropic"
# What LangChain falls back to when n8n passes maxTokens: undefined. n8n's own
# DEFAULT_MAX_TOKENS is the same number, so this holds either way.
LANGCHAIN_DEFAULT_MAX_TOKENS = 4096
DEFAULT_SCAN_LIMIT = 100
DEFAULT_WARN_AT = 0.9


def resolve_workflow(config: dict, value: str) -> tuple[str, str]:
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
    for wf in workflows:
        if wf.get("id") == value:
            return wf["id"], wf.get("name") or value
    lowered = value.lower()
    matches = [w for w in workflows if lowered in (w.get("name") or "").lower()]
    if len(matches) == 1:
        return matches[0]["id"], matches[0].get("name") or value
    if not matches:
        log_fatal(f"No workflow matches id or name {value!r}")
    names = "\n".join(f"  {w.get('id')}  {w.get('name')}" for w in matches)
    log_fatal(f"{len(matches)} workflows match {value!r}; be more specific:\n{names}")
    raise AssertionError("unreachable")


def latest_execution_per_workflow(config: dict, scan_limit: int) -> list[str]:
    """One cheap listing call, then keep only the newest execution of each workflow.

    Full execution detail is large -- one run of a busy workflow can be several MB -- so
    the point here is to fetch as few of them as possible.
    """
    write_status(f"Scanning the {scan_limit} most recent executions...")
    resp = api_get(config, "/executions", params={"limit": scan_limit})
    newest: dict[str, dict] = {}
    for ex in resp.get("data") or []:
        wf_id = ex.get("workflowId")
        if not wf_id:
            continue
        current = newest.get(wf_id)
        if current is None or (ex.get("startedAt") or "") > (current.get("startedAt") or ""):
            newest[wf_id] = ex
    return [ex["id"] for ex in sorted(newest.values(), key=lambda e: e.get("startedAt") or "", reverse=True)]


def anthropic_caps(detail: dict) -> dict[str, int]:
    """Node name -> the max_tokens that execution actually ran with."""
    caps = {}
    for node in (detail.get("workflowData") or {}).get("nodes") or []:
        if node.get("type") != ANTHROPIC_NODE:
            continue
        options = (node.get("parameters") or {}).get("options") or {}
        caps[node["name"]] = options.get("maxTokensToSample") or LANGCHAIN_DEFAULT_MAX_TOKENS
    return caps


def inspect(detail: dict, warn_at: float) -> list[dict]:
    caps = anthropic_caps(detail)
    if not caps:
        return []
    run_data = ((detail.get("data") or {}).get("resultData") or {}).get("runData") or {}
    findings = []
    for node_name, cap in caps.items():
        for run_index, run in enumerate(run_data.get(node_name) or []):
            consumers = [s.get("previousNode") for s in (run.get("source") or []) if s]
            for branch in (run.get("data") or {}).get("ai_languageModel") or []:
                for item in branch:
                    usage = (item.get("json") or {}).get("tokenUsage") or {}
                    used = usage.get("completionTokens")
                    if not isinstance(used, int):
                        continue
                    if used >= cap:
                        level = "AT CAP"
                    elif used >= cap * warn_at:
                        level = "near"
                    else:
                        continue
                    findings.append({
                        "level": level,
                        "node": node_name,
                        "run": run_index,
                        "consumer": consumers[0] if consumers else "?",
                        "used": used,
                        "cap": cap,
                    })
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    target = parser.add_mutually_exclusive_group()
    target.add_argument("-w", "--workflow", help="only this workflow, by id, name, or unique name substring")
    target.add_argument("-e", "--execution", help="only this execution id")
    parser.add_argument("--scan-limit", type=int, default=DEFAULT_SCAN_LIMIT,
                        help=f"executions to consider when picking the newest per workflow (default: {DEFAULT_SCAN_LIMIT})")
    parser.add_argument("--warn-at", type=float, default=DEFAULT_WARN_AT,
                        help=f"warn at this fraction of the cap (default: {DEFAULT_WARN_AT})")
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)
    config = load_config()

    if args.execution:
        execution_ids = [args.execution]
    elif args.workflow:
        workflow_id, name = resolve_workflow(config, args.workflow)
        write_status(f"Filtering to workflow '{name}' ({workflow_id})")
        resp = api_get(config, "/executions", params={"workflowId": workflow_id, "limit": 1})
        data = resp.get("data") or []
        if not data:
            log_fatal(f"No executions found for workflow '{name}'")
        execution_ids = [data[0]["id"]]
    else:
        execution_ids = latest_execution_per_workflow(config, args.scan_limit)

    at_cap = 0
    checked = 0
    lines = []
    for execution_id in execution_ids:
        write_status(f"Fetching execution {execution_id}...")
        detail = api_get(config, f"/executions/{execution_id}", params={"includeData": "true"})
        if not anthropic_caps(detail):
            continue
        checked += 1
        name = (detail.get("workflowData") or {}).get("name") or detail.get("workflowId")
        started = (detail.get("startedAt") or "?")[:16]
        for f in inspect(detail, args.warn_at):
            if f["level"] == "AT CAP":
                at_cap += 1
            lines.append(
                f"  {f['level']:<6} {name} [{execution_id}] {started}\n"
                f"         {f['node']} run{f['run']} (for {f['consumer']}): "
                f"{f['used']} of {f['cap']} completion tokens"
            )

    if lines:
        write_out("\n".join(lines) + "\n")
    write_out(
        f"{checked} execution(s) with Anthropic calls checked; "
        f"{at_cap} call(s) at cap, {len(lines) - at_cap} near cap.\n"
    )
    if at_cap:
        write_out(
            "A call at its cap was cut off mid-generation. Raising maxTokensToSample is usually the "
            "wrong fix -- if thinking is unbounded it will just use the extra room. Pin "
            "thinkingMode/effort on the node (typeVersion 1.5) instead.\n"
        )
    return 1 if at_cap else 0


if __name__ == "__main__":
    sys.exit(main())

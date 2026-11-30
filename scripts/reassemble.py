#!/usr/bin/env python3
"""Reassemble a workflows/<slug>/ directory back into n8n-import-ready JSON.

Pure reader of workflows/ -- never writes back into it. The assembly itself
lives in n8n_repo/assemble.py, shared with push_workflow.py.

Usage:
    scripts/reassemble.py workflows/<slug>              # prints JSON to stdout
    scripts/reassemble.py workflows/<slug> -o out.json   # writes to a file
    scripts/reassemble.py --all                          # writes dist/<slug>.json for every workflow
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

from n8n_repo.assemble import reassemble_workflow
from n8n_repo.jsonio import dump_json, dumps_json
from n8n_repo.logutil import add_verbosity_args, configure_logging, log_debug

WORKFLOWS_DIR = REPO_ROOT / "workflows"
DIST_DIR = REPO_ROOT / "dist"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("workflow_dir", nargs="?", help="a workflows/<slug> directory")
    parser.add_argument("--all", action="store_true", help="reassemble every workflow into dist/<slug>.json")
    parser.add_argument("-o", "--output", help="write to this file instead of stdout (single-workflow mode only)")
    add_verbosity_args(parser)
    args = parser.parse_args()
    configure_logging(args.v, args.vv)

    if args.all:
        if args.workflow_dir or args.output:
            parser.error("--all cannot be combined with a workflow_dir or -o")
        if not WORKFLOWS_DIR.exists():
            parser.error(f"no such directory: {WORKFLOWS_DIR}")
        DIST_DIR.mkdir(parents=True, exist_ok=True)
        # A directory can hold only a Data Table contract until its first workflow
        # lands, so only one with a workflow.json counts.
        wf_dirs = sorted(p for p in WORKFLOWS_DIR.iterdir() if (p / "workflow.json").is_file())
        log_debug(f"found {len(wf_dirs)} workflow dir(s) in {WORKFLOWS_DIR}")
        for wf_dir in wf_dirs:
            result = reassemble_workflow(wf_dir)
            out_path = DIST_DIR / f"{wf_dir.name}.json"
            dump_json(result, out_path)
            print(f"wrote {out_path}")
        return 0

    if not args.workflow_dir:
        parser.error("a workflow_dir is required unless --all is given")

    wf_dir = Path(args.workflow_dir)
    if not (wf_dir / "workflow.json").exists():
        parser.error(f"{wf_dir} doesn't look like a workflow directory (no workflow.json)")

    result = reassemble_workflow(wf_dir)
    text = dumps_json(result)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

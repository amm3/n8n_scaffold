"""Create, call and remove a temporary webhook workflow on a live instance.

This is the harness for testing part of a workflow for real without touching the
workflow itself: copy the nodes under test out of the repo (reassemble_workflow
gives them to you by name), put a Webhook in front and whatever collects the
answer behind, and run inputs through that copy. A model swap, a prompt change
or a rewritten Code node can then be scored against recorded inputs before
anything live changes.

    workflow, path = build_my_eval_workflow()      # your own: nodes + a Webhook
    with temporary_workflow(config, workflow) as workflow_id:
        url = webhook_url(config, path)
        wait_for_webhook(url, probe_body={"items": []})
        replies = post_json(url, {"items": batch})
        usage = token_usage(config, replies[0]["execution_id"], ["My Model"])

Four things about n8n's API shape this, each of which fails silently or
confusingly if you get it wrong:

- A webhook 404s for a moment after its workflow is published. Probe it with a
  request that costs nothing (an empty batch) before the first real one.
- DELETE on a published workflow answers 409. Archiving is the step that
  unpublishes; the delete works straight after.
- Deleting a workflow deletes its executions. Read token usage, or anything
  else you want from /executions/{id}, before leaving the `with` block.
- A Code node cannot see a model sub-node's token usage: sub-nodes emit under
  `ai_languageModel` and have no `main` output to read. It has to be read from
  the execution, from outside, which is what token_usage does.

The webhook in a temporary workflow is unauthenticated unless you add auth to it.
Give it a random path (secrets.token_hex) and it lives for one run.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from contextlib import contextmanager

from n8n_repo.api import ApiError, api_call, api_get
from n8n_repo.logutil import log_fatal, log_warning, write_status

DEFAULT_POST_TIMEOUT = 300
DEFAULT_WAIT_TRIES = 15
WAIT_SECONDS = 2


def webhook_url(config: dict, path: str) -> str:
    """The production URL of a published workflow's Webhook node."""
    return f"{config['base_url']}/webhook/{path.lstrip('/')}"


def post_json(url: str, body, timeout: float = DEFAULT_POST_TIMEOUT, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8")
    all_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=all_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    return json.loads(raw) if raw else None


def wait_for_webhook(url: str, probe_body, tries: int = DEFAULT_WAIT_TRIES, headers: dict | None = None) -> None:
    """Block until a just-published webhook stops answering 404.

    `probe_body` should be a request the workflow answers without doing any real
    work -- an empty batch, or one its validation refuses -- because it is sent
    for real. Any answer other than a 404 counts as registered, a 4xx included;
    a 5xx is raised, since it means the workflow itself is broken.
    """
    for _ in range(tries):
        try:
            post_json(url, probe_body, headers=headers)
            return
        except urllib.error.HTTPError as e:
            if e.code == 404:
                time.sleep(WAIT_SECONDS)
            elif e.code < 500:
                return  # a 400, 401 or 403 is the workflow answering: it is registered
            else:
                raise
    log_fatal(f"{url} still 404s {tries * WAIT_SECONDS}s after publishing")


def remove_workflow(config: dict, workflow_id: str) -> None:
    """Archive, then delete. Warns instead of raising, so it is safe in a `finally`."""
    try:
        api_call(config, "POST", f"/workflows/{workflow_id}/archive", fatal=False)
        api_call(config, "DELETE", f"/workflows/{workflow_id}", fatal=False)
        write_status(f"deleted temporary workflow {workflow_id}")
    except ApiError as e:
        log_warning(
            f"could not remove temporary workflow {workflow_id}: HTTP {e.status} {e.body[:200]} "
            "-- delete it by hand"
        )


@contextmanager
def temporary_workflow(config: dict, workflow: dict, publish: bool = True):
    """Create `workflow` ({name, nodes, connections, settings}), yield its id, remove it.

    The workflow is removed even if the body raises. Its executions go with it.
    """
    created = api_call(config, "POST", "/workflows", body=workflow)
    workflow_id = created["id"]
    write_status(f"created temporary workflow {workflow_id}")
    try:
        if publish:
            api_call(config, "POST", f"/workflows/{workflow_id}/publish")
        yield workflow_id
    finally:
        remove_workflow(config, workflow_id)


def token_usage(config: dict, execution_id: str, model_nodes: list[str]) -> dict:
    """Token totals for the named model sub-nodes in one execution.

    `estimated` is True if any call reported `tokenUsageEstimate` instead of
    `tokenUsage`. n8n's OpenAI node does that, and the estimate is not the
    provider's own count: do not compare costs across providers with it.
    """
    detail = api_get(config, f"/executions/{execution_id}", params={"includeData": "true"})
    run_data = ((detail.get("data") or {}).get("resultData") or {}).get("runData") or {}
    usage = {"model_runs": 0, "prompt": 0, "completion": 0, "max_completion": 0, "estimated": False}
    for node_name in model_nodes:
        for run in run_data.get(node_name) or []:
            for branch in (run.get("data") or {}).get("ai_languageModel") or []:
                for item in branch or []:
                    payload = item.get("json") or {}
                    tokens = payload.get("tokenUsage")
                    if tokens is None:
                        tokens = payload.get("tokenUsageEstimate") or {}
                        usage["estimated"] = True
                    usage["model_runs"] += 1
                    usage["prompt"] += tokens.get("promptTokens", 0)
                    usage["completion"] += tokens.get("completionTokens", 0)
                    usage["max_completion"] = max(usage["max_completion"], tokens.get("completionTokens", 0))
    return usage

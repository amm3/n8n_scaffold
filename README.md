# n8n workflows as code, built with Claude

A small toolkit for keeping [n8n](https://n8n.io) workflows in git and developing
them with an AI coding agent such as [Claude Code](https://claude.com/claude-code).

n8n exports a workflow as one large JSON file, with every Code node's JavaScript
and every prompt escaped onto a single line. That is hard to review and close to
useless for an agent: a one-line change to a prompt is a diff across the whole
workflow. This repo stores each workflow **exploded** instead, one file per
node, with code and prompts in real `.js` and `.md` files, and pushes changes
back to a live instance over n8n's REST API.

What is here:

- **The round trip.** `disassemble.py` explodes an export into `workflows/`,
  `reassemble.py` rebuilds it, and `push_workflow.py` sends a directory straight
  to a live instance with node ids preserved and a diff printed first.
- **Offline checks.** `run_node.js` runs a Code node's JavaScript under plain
  Node, so logic is tested in milliseconds without n8n. A lint catches an
  expression mistake n8n only reports at runtime.
- **Live checks.** Scripts that read a real execution back: the full run data,
  and whether any model call was cut off at its token cap.
- **Data Tables as code.** Table shapes and configuration rows live in the repo
  and are pushed to n8n, so they are reviewed like everything else.
- **What an agent needs to know.** [`CLAUDE.md`](CLAUDE.md) is the working
  agreement Claude Code reads on every session, and
  [`docs/n8n-gotchas.md`](docs/n8n-gotchas.md) is a list of n8n behaviours that
  fail silently, each one found the hard way.
- **A demo workflow**, [`workflows/demo-triage/`](workflows/demo-triage/), that
  uses all of it.

Everything is standard-library Python 3.9+ and Node 18+. There is nothing to
install.

## Quick start

No n8n instance is needed for the first three commands:

```bash
python3 -m unittest discover -s tests -v            # the toolkit's own tests
node workflows/demo-triage/tests/test_nodes.js      # the demo's Code nodes, offline
python3 scripts/reassemble.py workflows/demo-triage -o demo-triage.json   # the JSON n8n expects
```

To run the demo for real you need a self-hosted n8n with Data Tables, an API
key (n8n: Settings → n8n API), and an Anthropic credential in n8n.

```bash
cp .env.example .env        # then fill in N8N_BASE_URL and N8N_API_KEY

# 1. Create the demo's two Data Tables from their specs
python3 scripts/create_data_table.py workflows/demo-triage/categories-table-spec.json
python3 scripts/create_data_table.py workflows/demo-triage/tickets-table-spec.json

# 2. Fill the categories table from the repo file
python3 scripts/sync_table_rows.py workflows/demo-triage/categories.json

# 3. Create the workflow on your instance (it is not published)
python3 scripts/push_workflow.py workflows/demo-triage --create
```

Then, in the n8n UI: open **Demo Triage**, choose your Anthropic credential on
the **Classifier Model** node, and publish. Send it a ticket:

```bash
curl -s -X POST https://n8n.example.com/webhook/demo-triage -H 'Content-Type: application/json' \
  -d '{"subject": "Charged twice this month", "body": "My card shows two charges for the March invoice. Please refund the duplicate."}'
```

```json
{"ok": true, "ticket_id": "exec-1234", "category": "billing", "urgency": 2, "reason": "..."}
```

Two things to know before you go further:

- **Step 3 wrote your workflow's id into `workflows/demo-triage/workflow.json`.**
  That is what makes every later push an update. It is also specific to your
  instance, so do not commit it to a public fork (see
  [Before you publish](#before-you-publish)).
- **The credential you picked exists only on the instance.** The repo copy of
  Classifier Model has none, so the next push would remove it. Bring it back
  first: export the workflow from the n8n UI and run
  `python3 scripts/disassemble.py <export.json>`. The node file gains a
  `credentials` block holding the credential's id and name, never its secret.

[`workflows/demo-triage/README.md`](workflows/demo-triage/README.md) walks
through what each part of the demo is there to show, and suggests a first change
to make with Claude.

## Working with Claude

Open this repo in Claude Code and it reads [`CLAUDE.md`](CLAUDE.md) on its own.
That file tells it how the exploded format works, how to test and push, what
needs your say-so (pushing to a published workflow republishes it at once), and
which n8n behaviours to check before trusting a green run.

The loop that works:

1. Describe the change. Claude edits the node's `.js`, `.md` or `.json` file.
2. Claude runs the offline tests, then `push_workflow.py <dir> --dry-run` and
   shows you the diff against the live workflow.
3. You approve; it pushes. Node ids survive, so the next diff is small too.
4. After a real run, `export_latest_execution.py` gives Claude what actually
   happened, node by node, in place of a screenshot and a description.

The conventions under [`docs/templates/`](docs/templates/) are what keep that
loop honest over months: a `CONTRACT.md` per workflow that states what other
systems may rely on, and a hand-off note format for telling another codebase's
maintainer (or its agent) what changed.

## Layout

```
workflows/
  <workflow-slug>/
    workflow.json       # everything except nodes/connections/pinData: name, active,
                         # settings, versionId, meta, nodeGroups, id, tags
    connections.json     # flat, sorted list of edges (see below)
    pin-data.json         # only present if the workflow has pinned execution data
    nodes/
      <node-slug>__<id8>.json                      # one file per node, full node object
      <node-slug>__<id8>.<param.path>.<ext>          # sidecar: an extracted long/multi-line
                                                       # parameter value (jsCode -> .js,
                                                       # a prompt/systemMessage -> .md, etc.)
dist/                   # reassemble.py --all output; gitignored, not checked in
```

**Node filenames** are `<slug-of-name>__<first-8-hex-of-id>.json`. The id suffix
guarantees uniqueness (two different node names can slugify to the same string)
and survives renames *within* n8n, which is what makes rename-detection
possible. Push with `push_workflow.py` and it survives the trip to n8n and back
too; a hand "Import from File" is the one thing that still destroys it — see the
node-id entry under known discrepancies below.

**Workflow directories** are just `<slug-of-name>/`. `disassemble.py` scans every `workflows/*/workflow.json`'s
`id` field to notice a workflow was renamed and rename the directory to match.

## Sidecar files (long code/prompt/HTML fields)

Any string value inside a node's `parameters` (or its `notes` field) that
contains a newline gets pulled out into its own file next to the node's JSON,
with a real extension (`.js`, `.md`, `.html`, `.py`, `.sql`, or `.txt` as a
fallback) so it diffs and renders like actual code/prose instead of one
escaped JSON line. The node's own JSON keeps a placeholder in that field:

```json
"jsCode": { "$ref": "code-in-javascript__2b217ad4.jsCode.js" }
```

`reassemble.py` resolves every `$ref` back into the literal string before
reconstructing the node. Sidecar files are written and read **verbatim** — no
newline is added or stripped — so this round-trips exactly regardless of
whether the original string happened to end in `\n`.

## `connections.json`

n8n's native `connections` object is keyed by source node **name**, with
nested arrays whose position encodes output index (e.g. an `If` node's
true/false branches). That's exactly what makes connections painful to
hand-edit or diff. Instead, `connections.json` is a flat list of edges keyed
by the node's stable **id**, with the current name included as a read-only
annotation for humans:

```json
{
  "from": { "id": "79ec3ae4-...", "name": "Schedule Trigger" },
  "output": "main", "outputIndex": 0,
  "to":   { "id": "9aa7d641-...", "name": "HTTP Request" },
  "inputIndex": 0
}
```

`reassemble.py` resolves `from`/`to` by `id` first; if you hand-add an edge
with no `id` (or a stale one), it falls back to matching the current `name`
against the workflow's node files. So you can hand-edit this file using just
node names if that's easier — `id` is what `disassemble.py` always fills in
for you.

**On a rename:** because the edge references the node's `id`, the *graph
structure* in `connections.json` never has to change — only the `name`
annotation on the affected edges updates (to stay accurate), which shows up
as a small, obviously-a-rename diff (old name → new name on 1-2 lines), not a
restructuring. Reassembly is correct either way since `name` is cosmetic.

## Known, harmless discrepancies

- **The UI's "Import from File" regenerates every node id**: n8n's *frontend*
  assigns fresh ids to every node when you import a workflow from a file, so a
  round trip through that path comes back with the same nodes under entirely
  new ids. Historically this was the single biggest source of diff noise here —
  every node file deleted and rewritten under a new `__<id8>` suffix,
  `connections.json` rewritten wholesale because every `from`/`to` id in it
  changed, and `disassemble.py`'s summary rendered useless (it detects renames
  by matching node ids, so with none matching it reports every node as removed
  and every node as added).

  **`push_workflow.py` avoids this entirely.** The regeneration is a frontend
  behaviour, not a server one: `PUT /api/v1/workflows/{id}` stores the nodes
  array exactly as given, ids included. Pushing over the API therefore makes
  this repo the owner of node ids, and they stop moving: push a workflow, read
  it back, and `disassemble.py` reports "no node changes".

  The old behaviour still applies if you ever import by hand, so if a commit
  does show the whole tree churning, that's where it came from — read `git
  diff` rather than the disassemble summary for that turn.
- **`versionId` / `meta.instanceId` churn**: n8n regenerates these on every
  save, even with no real content change. Expect them to flip in
  `workflow.json` after every UI edit — this is expected n8n behavior, not a
  bug in these scripts.
- **Empty connection stubs are dropped**: n8n's own export sometimes leaves a
  node with an explicit-but-empty connections entry (e.g. `"main": [[]]`),
  usually a leftover from a since-deleted wire in the UI. This carries no
  executable meaning (a missing key and an empty-array key behave identically
  to n8n), and preserving it would mean tracking "this node exists but has no
  outgoing wiring" for every node in the workflow, which is pure noise. These
  scripts drop it; reassembled workflows are functionally identical.
- **Node array order**: `reassemble.py` emits `nodes` sorted by name for
  human readability. n8n does not care about array order.
- **Expression references on hand-renamed nodes**: n8n's UI automatically
  rewrites `$('Old Name')`-style expression references elsewhere in a
  workflow when you rename a node there. If you instead hand-edit a node's
  `name` field directly in its exploded JSON, nothing rewrites those
  references for you. `disassemble.py`'s rename report is the mitigation — it
  tells you explicitly when a rename happened, so you know to grep the
  workflow's `nodes/` directory for the old name if you're worried about
  stale expression references. A dedicated `rename-node` helper that also
  patches those is a natural follow-up if this becomes a real pain point.

## Usage

Explode one or more raw n8n exports (files or a directory of them) into `workflows/`:

```bash
python3 scripts/disassemble.py "Some Workflow.json"
python3 scripts/disassemble.py path/to/export-dir/
```

Add `--dry-run` to preview without writing, `-y`/`--yes` to skip the prompt
before deleting node files for nodes that were removed upstream. The script
prints a per-workflow summary (added / renamed / modified / removed) so you
can see what changed before even running `git diff`.

Rebuild a single workflow's JSON (for re-import into n8n):

```bash
python3 scripts/reassemble.py workflows/demo-triage -o demo-triage.json
# or, to stdout:
python3 scripts/reassemble.py workflows/demo-triage
```

Rebuild everything into `dist/` (gitignored build output):

```bash
python3 scripts/reassemble.py --all
```

### Pushing a workflow to n8n

`scripts/push_workflow.py` replaces the "reassemble to a file, then Import from
File" half of the round trip. It updates an existing workflow in place over the
REST API, resolved by the `id` in the directory's `workflow.json`, which is what
keeps node ids stable. A directory whose `workflow.json` has no `id` yet is
created with `--create`; the new id is written back, and every later push is an
ordinary update. Same `.env` setup as the other API scripts.

Before sending anything it fetches the live workflow and prints a node-level
diff, so a change someone made in the UI since the last `disassemble.py` shows
up as something the push is about to overwrite rather than vanishing silently.
A workflow that already matches is reported as in sync and skipped.

```bash
python3 scripts/push_workflow.py workflows/demo-triage --dry-run  # diff only
python3 scripts/push_workflow.py workflows/demo-triage            # prompts first
python3 scripts/push_workflow.py --all -y                          # every workflow
python3 scripts/push_workflow.py workflows/demo-triage --create   # first push of a new one
```

Notes worth knowing:

- **A push to a published workflow republishes it immediately**, which is what
  the prompt says out loud before you confirm. `--draft` saves the update as a
  draft against the still-running published version instead.
- `active`, `id`, `versionId`, `meta` and `tags` are read-only server side (the
  API rejects them outright — `request/body/id is read-only`), so the request
  body is built from a whitelist. A push can never publish, unpublish or
  re-tag a workflow as a side effect.
- After a successful push it re-reads the workflow and **fails loudly if the
  node ids didn't survive**, then writes the server's new `versionId` back into
  `workflow.json` so the repo stays honest. Expect that one-line diff to commit.
- A node's `credentials` block is part of the node, so it is pushed like
  everything else. A credential picked in the UI and never brought back into
  the repo is removed by the next push. The diff shows it as a `credentials`
  change on that node; export and `disassemble.py` first to keep it.
- `settings` is sent whole, so a setting present live but missing from
  `workflow.json` would be dropped. The pre-push diff is what catches that: an
  error workflow chosen in the UI after the last disassemble shows up as a
  `settings` change the push is about to undo.

### Exporting the latest execution

`scripts/export_latest_execution.py` talks to a *live* n8n instance over its
Public REST API (rather than local files) to pull the full JSON detail — including every node's input/output
data — for whichever workflow last ran. Handy for debugging a run without
opening the n8n UI. Stdlib-only, same as the other scripts (`urllib`, no
`pip install` needed).

Copy `.env.example` to `.env` (gitignored) and fill in `N8N_BASE_URL` and an
API key from n8n's Settings -> API page, then:

```bash
python3 scripts/export_latest_execution.py                # prints JSON to stdout
python3 scripts/export_latest_execution.py -o latest.json  # writes to a file

# not sure which workflow/id to use? list recently-run workflows first:
python3 scripts/export_latest_execution.py --list

# scope to one workflow's most recent run, by id or by (partial) name:
python3 scripts/export_latest_execution.py -w AbCdEfGhIjKlMnOp
python3 scripts/export_latest_execution.py -w "Demo Triage"
```

### Data Tables from repo files

`scripts/create_data_table.py` creates a Data Table from a JSON spec, with
column types stated, and is safe to re-run: a table with that name is reported,
not duplicated.

```bash
python3 scripts/create_data_table.py --list
python3 scripts/create_data_table.py workflows/demo-triage/tickets-table-spec.json
python3 scripts/create_data_table.py workflows/demo-triage/tickets-table-spec.json --dry-run
```

`scripts/sync_table_rows.py` pushes rows from a repo file into a table. The file
names its table and key column and lists the rows; the script upserts only rows
that are new or differ, and never deletes. A table row the file does not name
is listed and left alone. Use it for tables that are really configuration:
category definitions, rubrics, a list of sites to poll.

```bash
python3 scripts/sync_table_rows.py workflows/demo-triage/categories.json --dry-run
python3 scripts/sync_table_rows.py workflows/demo-triage/categories.json
```

`--dry-run` is server-side: n8n's data-table API takes a `dryRun` flag, so the
preview exercises the real request. Leave a column the workflow itself writes
out of the file, or every sync will put the file's stale value back.

### Testing a Code node offline

`scripts/run_node.js` runs a Code node's sidecar file the way n8n does, against
items you supply:

```bash
node scripts/run_node.js workflows/demo-triage/nodes/validate-request__6b34ceee.parameters.jsCode.js \
  --input workflows/demo-triage/tests/fixtures/webhook-ok.json
```

From a test it is a function; see
[`workflows/demo-triage/tests/test_nodes.js`](workflows/demo-triage/tests/test_nodes.js)
for the pattern. It supplies `$input`, `$json`, `$('Node Name')`, `$execution`,
`$workflow` and a stubbed `this.helpers.httpRequest`, and it hides `URL`,
`URLSearchParams` and `require`, because n8n's Code sandbox does not have them
and code that reaches for them in a `try`/`catch` fails silently there. It
checks a node's logic, not its wiring.

### Checking for truncated model calls

`scripts/check_token_headroom.py` reads recent executions and flags any
Anthropic model call whose output landed on its `max_tokens` cap, which means it
was cut off. A workflow cannot notice this about itself (a Code node cannot see
a model sub-node's token usage), so it runs from outside. Run it after the first
live run of any new model node. It exits 1 on a hit, so it can sit in cron.

```bash
python3 scripts/check_token_headroom.py
python3 scripts/check_token_headroom.py -w "Demo Triage"
```

### Testing part of a workflow for real

`scripts/n8n_repo/throwaway.py` is a helper for evaluation scripts: it creates a
temporary webhook workflow, waits for the webhook to register, and archives and
deletes the workflow afterwards, with a function for reading token usage back
before the executions disappear. Build the temporary workflow from the nodes
under test (`reassemble_workflow` hands them to you by name), and you can score
a model swap or a prompt change against recorded inputs without touching the
real workflow. Its docstring has the outline.

## Before you publish

A workflow exported from a real instance describes that instance: workflow and
table ids, credential names, internal hostnames and addresses, the people it
emails. `scripts/check_leaks.py` reads every file git would publish and reports
them.

```bash
python3 scripts/check_leaks.py              # everything git tracks or would add
python3 scripts/check_leaks.py --staged     # what is about to be committed
git config core.hooksPath .githooks         # run it on every commit
```

Copy `.leak-denylist.example` to `.leak-denylist` (gitignored) and add what only
you know to look for: your domain, hostnames, project names.

The id and credential checks suit a repo that is published, like this one. In a
private working repo, `workflow.json` needs its `id`, so pass `--allow-ids`
there (and in the hook) to keep the address, email and denylist checks only.

Two ways to keep a workflow free of instance ids, both used by the demo:

- Point Data Table nodes at a table **by name** (the node's "By Name" mode), not
  by picking from the list, which stores the table's id and project path.
- Leave `credentials` out of the public copy and document which node needs one.

## Typical workflow

- **Editing in the n8n UI**: make your change, export the workflow (or all
  workflows) from n8n, run `disassemble.py` against the export, review the
  printed summary and `git diff`, commit.
- **Editing the exploded files directly** (by hand or with an agent): edit the
  relevant `nodes/*.json`, its sidecar `.js`/`.md` file, or `connections.json`,
  then `push_workflow.py <dir> --dry-run` to review the diff and
  `push_workflow.py <dir>` to send it. No export/disassemble is needed
  afterwards — the push already leaves the repo and the instance agreeing,
  bar the `versionId` line it writes back for you.

  `reassemble.py <dir> -o <file>.json` plus a UI "Import from File" still works
  and is the fallback if the API is unavailable, but it costs you every node id
  (see the discrepancies section above).

## Status

Built against self-hosted n8n 2.x. The Data Table and publish/archive endpoints
it uses are recent additions to n8n's public API, and n8n moves quickly: if a
call fails, read your instance's own `/api/v1/openapi.yml` before assuming the
feature is missing.

## Licence

[MIT](LICENSE). The scripts call n8n's API and contain none of its code; n8n itself
is licensed separately by its authors.

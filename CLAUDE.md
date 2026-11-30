# Working in this repo

This repo holds n8n workflows as exploded files and pushes them to a live n8n
instance over its REST API. `README.md` explains the format in full; this file
is what to do and what to watch for.

## Layout

```
workflows/<slug>/
  workflow.json                 name, settings, id, versionId (no nodes)
  connections.json              flat list of edges, keyed by node id
  nodes/<node-slug>__<id8>.json one node
  nodes/<stem>.parameters.<field>.<ext>   a long field pulled out: .js code, .md prompt
  CONTRACT.md, *-table-spec.json, tests/  what the workflow promises, its tables, its tests
scripts/                        the tools (stdlib Python, plain Node; nothing to install)
docs/n8n-gotchas.md             n8n behaviours that fail silently
```

To change a Code node or a prompt, edit the sidecar file. The node's `.json`
holds `{"$ref": "<sidecar filename>"}` in that field; leave it alone.

## The loop

1. Edit the files under `workflows/<slug>/`.
2. Test offline:
   - `python3 -m unittest discover -s tests` (format, references, expression lint)
   - `node workflows/<slug>/tests/test_nodes.js` if the workflow has one
   - `node scripts/run_node.js <code.js> --input items.json` for a single node
3. `python3 scripts/push_workflow.py workflows/<slug> --dry-run` and read the
   diff. It compares against the live workflow, so it also shows anything
   changed in the UI that the push would overwrite.
4. Push: `python3 scripts/push_workflow.py workflows/<slug>` (add `-y` when
   there is no terminal to answer the prompt).
5. After a real run, read what happened:
   `python3 scripts/export_latest_execution.py -w "<name>" -o temp/run.json`.
   After the first live run of a new model node, also run
   `python3 scripts/check_token_headroom.py -w "<name>"`.

Push with the script. Do not hand the user a reassembled file to import: the
UI's import regenerates every node id, which renames every node file.

## Ask first

- **Pushing to a published workflow republishes it immediately.** That changes
  production. Show the dry-run diff and get a yes before pushing; offer
  `--draft` when the change should not go live yet.
- Creating or deleting anything on the instance: workflows, Data Tables, rows.
- Anything that spends real money on model calls, with a rough figure.
- A diff that shows the push removing something you did not change (a
  credential, a setting, a node). Someone edited it in the UI. Stop and say so;
  the fix is usually to export and `disassemble.py` first.

Reading from the instance (executions, workflows, table rows) needs no
permission.

## Rules for editing

- **Never change a node's `id`,** and never rename a node file by hand. The
  filename is derived from the name and id; `disassemble.py` maintains it.
- **Renaming a node:** change `name` in its file, then search the workflow's
  `nodes/` directory for the old name. Expressions such as `$('Old Name')` in
  other nodes are not rewritten for you. Run `disassemble.py` on a reassembled
  copy, or rename the files to match, so the test suite's naming check passes.
- **Adding a node by hand:** give it a fresh UUID, name the file
  `<slug-of-name>__<first 8 of id>.json`, name any sidecar
  `<stem>.parameters.<field>.<ext>`, and add its edges to `connections.json`.
  Copy `typeVersion` and parameter shapes from an existing node of the same
  type; do not write them from memory.
- **Edges** can be written with names only (`{"from": {"name": "A"}, ...}`);
  ids are filled in by the next `disassemble.py`.
- **Expressions** start with `=` and must never contain `}}` except to close a
  block. The push refuses a workflow that breaks this.
- **Keep every sidecar referenced.** The tests fail on an orphan file or a
  dangling `$ref`.
- **Node `notes` are the documentation.** When a setting exists for a reason
  that is not obvious (Return All, Execute Once, a retry choice, a token cap),
  say why in the node's notes. The next reader is usually an agent with no
  memory of this session.
- Do not commit `.env`, anything under `temp/` or `dist/`, or execution exports.
  They contain live data.

## Before trusting a green run

n8n reports success for several kinds of wrong. Check these first; each is
explained in `docs/n8n-gotchas.md`.

- An **AI Agent** node must receive one item at a time (loop in front of it).
- A **Data Table get** needs Return All, and Execute Once if upstream can emit
  several items. Two filter conditions need `matchType: allConditions`.
- A node after a **Filter, an If branch or a sub-workflow** does not run when
  that emits nothing. Test the quiet path.
- An **Anthropic model** node needs an explicit Max Tokens and, with thinking,
  a pinned effort. A reply that lands exactly on the cap was cut off.
- On an **LLM chain**, `onError` and `retryOnFail` cannot both work. Structured
  output `autoFix` does nothing when the repair model thinks.
- In a **Code node**, `URL` and `URLSearchParams` do not exist, and a model
  sub-node's token usage cannot be read.
- Count rows and items against what you expected. "It emitted something" is not
  the check.

When something about n8n's behaviour matters to a design, verify it: read the
node's source, or build a throwaway workflow (`scripts/n8n_repo/throwaway.py`)
and measure. Then add what you learned to `docs/n8n-gotchas.md`, with the date
and how it was established.

## Conventions

- **`CONTRACT.md`** in a workflow's directory states what other systems may rely
  on: the request and response, the table columns and who writes each, what is
  guaranteed and what is not. Update it in the same change as the behaviour.
  Template: `docs/templates/CONTRACT.md`.
- **Data Tables** are created from `*-table-spec.json` with
  `scripts/create_data_table.py`. Tables that hold configuration keep their rows
  in a repo file pushed with `scripts/sync_table_rows.py`. Never list a column
  the workflow itself writes in such a file.
- **Hand-offs.** When a change here needs a change in another codebase, write a
  note for that codebase's maintainer from `docs/templates/HANDOFF.md`: what
  changed, where the data lives, what is verified. State facts and ask; do not
  design their side for them.
- **Tests** for a workflow's Code nodes live in `workflows/<slug>/tests/` and
  run the sidecar files through `scripts/run_node.js`.

## Publishing

This repo may be public. Before any commit that adds or changes a workflow, run
`python3 scripts/check_leaks.py`. It flags instance ids, credential bindings,
private addresses, email addresses and anything in `.leak-denylist`. In a
private working copy where ids belong in the tree, use `--allow-ids`.

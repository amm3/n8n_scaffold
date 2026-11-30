# Demo Triage

A small workflow that exists to show how this repo's tools fit together. It
takes a support ticket over a webhook, has a model sort it into a category and
judge its urgency, stores the result in a Data Table, and answers the caller.

```
Webhook ─ Validate Request ─ Valid? ─┬─ Get Categories ─ Build Prompt ─ Classify Ticket ─ Normalise Result ─ Save Ticket ─ Respond OK
                                     └─ Respond Invalid          (Classifier Model and Classification Parser attach to Classify Ticket)
```

Setting it up on your own instance is in the repo [README](../../README.md#quick-start).

## What each part is here to show

| In the workflow | In the repo | The point |
|---|---|---|
| Validate Request, Build Prompt, Normalise Result | `nodes/*.parameters.jsCode.js` | Code nodes are real `.js` files, tested offline by [`tests/test_nodes.js`](tests/test_nodes.js) |
| Classify Ticket's prompt | `nodes/classify-ticket__*.parameters.text.md` | A prompt is a Markdown file with a readable diff |
| Classification Parser's schema | `nodes/classification-parser__*.parameters.inputSchema.txt` | So is a JSON schema |
| Valid? with two branches | `connections.json` | An If node's outputs are `outputIndex` 0 and 1 on plain edges |
| Classifier Model, Classification Parser | `connections.json` | Sub-nodes connect with `ai_languageModel` and `ai_outputParser` edges |
| Get Categories | `categories.json`, `categories-table-spec.json` | Configuration lives in the repo and is synced into a Data Table |
| Save Ticket | `tickets-table-spec.json` | A table's shape is a reviewed file, created by script |
| Node notes | `nodes/*.notes.md` and inline `notes` | Why a setting is the way it is, written where the next reader will look |

Three choices in it are deliberate and worth copying:

- **Validate Request never throws.** It always emits one item, `ok: true` or
  `ok: false` with a message, so the caller always gets an answer from a Respond
  node.
- **Both Data Table nodes find their table by name,** so the workflow holds no
  id from any one instance.
- **Normalise Result checks the model's answer against the categories that were
  actually offered.** The output parser guarantees shape, not content.

## Contract

**Request.** `POST /webhook/demo-triage`, JSON body, no authentication (add
Header Auth on the Webhook node before exposing it).

| Field | Type | Rules |
|---|---|---|
| `subject` | string | required, 1–200 characters after trimming |
| `body` | string | required, 1–5,000 characters after trimming |
| `ticket_id` | string | optional, 1–64 of `A-Z a-z 0-9 _ -`; defaults to `exec-<execution id>` |

**Responses.**

- `200` `{"ok": true, "ticket_id", "category", "urgency", "reason"}`: the ticket
  was classified and stored.
- `400` `{"ok": false, "error"}`: the request broke a rule above; nothing was
  stored and no model was called.
- `500` from n8n: the model call or a table operation failed. Nothing is
  retried, and a row may or may not have been written.

**Tables.**

*Demo Triage Categories* is configuration, owned by
[`categories.json`](categories.json). `category` is the key, `definition` is
shown to the model, and `active: false` hides a row without deleting it.
`other` is always offered, whether or not the table lists it.

*Demo Triage Tickets* gets one row per classified ticket, written only by this
workflow:

| Column | Type | Meaning |
|---|---|---|
| `ticket_id` | string | the caller's id, or `exec-<execution id>` |
| `subject` | string | as sent, trimmed |
| `category` | string | one of the categories offered on that run, or `other` |
| `urgency` | number | 1, 2 or 3 |
| `reason` | string | the model's one-sentence reason, at most 300 characters |
| `note` | string | empty, or why `category` was forced to `other` |
| `word_count` | number | words in the body |
| `execution_id` | string | the n8n execution that wrote the row |
| `created` | date | when the row was written |

**Not guaranteed.** `ticket_id` is not unique: sending the same id twice writes
two rows. The ticket body is not stored. A category retired from the table
stays on old rows.

## A first change to make with Claude

Ask for one of these and watch the loop: an edit to one or two files, the
offline tests, a dry-run diff, a push.

- "Refuse a ticket whose `ticket_id` already has a row, with a 409."
- "Add a `language` field to the answer and store it." (A schema change, a
  prompt change, a table column, the contract above, and a test.)
- "Add a category for security reports." (A one-row change to
  `categories.json` and a sync. No workflow change at all.)

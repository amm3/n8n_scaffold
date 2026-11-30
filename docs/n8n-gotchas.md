# n8n behaviours that fail quietly

Each entry here cost a broken run, a wasted model bill or a wrong conclusion
before it was written down. What they have in common is that n8n reported
success, or reported nothing, while doing the wrong thing.

**Read this as a list of leads, not as documentation.** Everything was observed
on self-hosted n8n 2.x between August and November 2026, some of it by reading
n8n's source at the time. n8n changes quickly. Before you rest a design on an
entry, check it against your own instance: most can be confirmed in a minute
with a throwaway workflow or by reading the node's source.

Contents: [AI Agent node](#ai-agent-node) ·
[LLM chains and output parsers](#llm-chains-and-output-parsers) ·
[Anthropic chat model node](#anthropic-chat-model-node) ·
[Code node](#code-node) · [Expressions](#expressions) ·
[Data Table node](#data-table-node) ·
[Data Tables over the REST API](#data-tables-over-the-rest-api) ·
[Empty outputs](#empty-outputs) · [Public REST API](#public-rest-api) ·
[This repo's format](#this-repos-format)

---

## AI Agent node

### Never feed an agent more than one item

The Tools Agent (V3) runs all input items in lockstep and shares one round
counter between them. Whenever *any* item still wants a tool call, the results
of items that already finished are discarded and those items are re-run. The
node produces output only if every item happens to finish on the same round;
otherwise it loops until the shared cap kills them all at once.

What it looks like: total model calls equal to items × max iterations, every
item failing together with "Max iterations reached", prompt tokens growing
every round, and, with `onError: continueRegularOutput`, a green execution that
produced nothing.

Put a Loop Over Items (`splitInBatches`, batch size 1) in front of the agent and
take the **done** output onward. The agent's own "Batch Processing" option does
not fix this.

This applies to the agent node only. A Basic LLM Chain handles many items
correctly and needs no loop.

### A cap-out keeps nothing

When an agent reaches Max Iterations it emits `{ error }` and nothing else.
There is no final "write up what you have" round, and intermediate steps do not
survive. Anything the workflow needs after a cap-out must have been built
*before* the agent ran, so give the agent node an error branch that writes from
upstream data.

The rounds are still in the execution record for a human to read: fetch
`/executions/{id}?includeData=true` and look under the agent node's
`metadata.subNodeExecutionData`. A Code node cannot reach that.

Two details: the cap counts model *replies*, not tool calls (a reply with three
parallel calls is one iteration, so do not tell the model "one tool call is one
turn"), and Max Iterations accepts an expression, resolved against the first
item.

### Tell a dead tool from a tool that said no

With intermediate steps returned, each step's `observation` is a JSON string.
For a tool backed by a sub-workflow that always returns `{ result }`:

- `[{"result": ...}]` means the sub-workflow ran and answered, including "zero
  rows" and "I reject this query".
- `[{"error": ...}]` means the tool *node* failed before the sub-workflow ran: a
  bad expression, a missing sub-workflow, a timeout. No rewrite by the model
  will help.

One `error` is the model's own doing: "Received tool input did not match
expected schema" means it sent empty arguments. The tool is healthy and the
model usually recovers next round.

A model cannot be relied on to notice or mention a dead tool. Classify the
observations in a Code node after the agent, and report a tool as dead when
every one of its calls failed, not when one did.

### A tool that validates should answer, not throw

Have a guard sub-workflow return a rejection as an ordinary result with a reason
("REJECTED: field X is not populated; use Y"). The model reads it and rewrites.
A thrown error gives it nothing to act on. Reject anything that would otherwise
come back as a plausible empty result, so that an accepted query returning zero
rows really means zero.

---

## LLM chains and output parsers

### `autoFix` needs its own model wire

Setting `autoFix: true` on a Structured Output Parser adds a required **Model**
input to the parser node itself. Wire a chat model into the parser as well as
into the chain; one model node can feed both.

### `autoFix` does not repair anything when the repair model thinks

When the repair reply has more than one content block (a thinking block plus
text), it reaches the parser as the literal string
`"[object Object],[object Object]"`. With thinking on, autoFix therefore never
succeeds, even for a reply whose only fault is one stray brace. If repair has to
work, give the parser a separate model node with thinking off. Otherwise rely on
the chain's retry.

It also cannot repair a *truncated* reply. Its real prerequisite is a token cap
nothing runs into.

### On a chain, error handling and retry are either/or

A Basic LLM Chain with `onError: continueRegularOutput` catches item errors
itself and never throws. n8n's `retryOnFail` only engages on a node that throws.
So setting the first silently disables the second. Retry settings on the model
sub-node do not help either. Choose per node:

- **Retry** recovers from a transient provider error, but re-runs every item and
  still fails the run if every try fails.
- **Fail-open** always finishes, but the failed item is gone.

If you need both, make the second attempt its own node on the error branch.

### Fail-open keeps item position

With `onError: continueRegularOutput`, a failed item comes out as
`{ error }` at its own index. A downstream Code node pairing
`$('Upstream').all()[i]` with `$input.all()[i]` stays aligned: detect the
missing `output` and skip. Count what was dropped and surface the count, or a
lost batch is invisible.

### A chain without a parser emits `{ text }`, not `{ output }`

`output` appears only when an output parser is attached.

### Do not repair inside a request someone is waiting on

A repair round trip is a second model call. On a path that ends in Respond to
Webhook, that is time the caller spends waiting. Leave autoFix off there and
fail fast.

---

## Anthropic chat model node

### `typeVersion` decides which thinking options exist

A node keeps the `typeVersion` it was created with. At 1.4 and below the options
are "Enable Thinking" and a token budget, which newer Claude models reject with
a 400. At 1.5 they are "Thinking Mode" (`adaptive`) and "Effort". n8n does not
warn about the mismatch. Check which options the node shows in the UI, or read
the node source, before changing a model. What is committed in a repo tells you
what the node was created with, not what your instance supports.

### "Disabled" thinking means "do not ask", not "off"

With thinking disabled the node sends no thinking parameter at all, so the
model's own default applies. To bound thinking, set mode `adaptive` and **pin
an effort**. An unset effort let one call spend a whole 16,000-token budget on
thinking and emit no text.

### Thinking counts toward Max Tokens, and the default is 4,096

Max Tokens covers thinking and the answer together. Left unset, the request
falls back to 4,096. The symptom of running out is `completionTokens` exactly
equal to the cap, with JSON cut off mid-word. Raising the cap on a node with no
effort set mostly buys more thinking; effort is the dial, the cap is the
backstop.

`scripts/check_token_headroom.py` finds calls that hit their cap.

### Keep Max Tokens at or below about 20,000

The node sends non-streaming requests, and Anthropic's SDK refuses a
non-streaming request whose `max_tokens` implies more than ten minutes. The
failure reads "Streaming is required for operations that may take longer than
10 minutes" and starts a little above 21,000.

### Prompt caching helps agents and costs chains

The node's Prompt Caching option places one automatic cache breakpoint at the
end of the request. An agent re-sends its growing conversation every round, so
each round reads the previous one from cache: a large saving. A chain sends one
message ending in per-request content, so every call writes a cache entry
nobody reads: a flat surcharge with no benefit. Turn it on for agent loops only.

n8n reports one `promptTokens` figure that hides the cache split, so you cannot
verify caching from execution data. Use the provider's usage page.

### A sub-node's expressions are evaluated once, against the first item

An expression in a model node's Model, Effort or Max Tokens field works, but it
is resolved for item 0 and applied to every item. Two items asking for
different models both run on the first one's. Decide once per execution, or put
an If in front of two chains.

### OpenAI token counts in n8n are estimates

Anthropic nodes report `tokenUsage`. OpenAI nodes report `tokenUsageEstimate`,
which ran about a third low against identical prompts. Do not compare costs
across providers using n8n's numbers.

---

## Code node

### No `URL`, no `URLSearchParams`

In the Code sandbox both are `undefined`, and `require('url')` is refused.
Because URL parsing usually sits in a `try`/`catch`, the catch returns the
fallback and the feature quietly does nothing: a "canonical URL" helper that
returns its input unchanged, a tracking-parameter stripper that strips nothing.
Parse with a regular expression and build query strings with
`encodeURIComponent`. `scripts/run_node.js` hides both globals so a local test
fails the same way.

### `this.helpers.httpRequest` works; give it a timeout

It is available under the task runner (`httpRequestWithAuthentication` and
`fetch` are not). Its default timeout is five minutes, so always pass one.
`encoding: 'text'` keeps a non-JSON body away from a JSON parse;
`returnFullResponse: true` with `ignoreHttpStatusErrors: true` returns a 429 as
data. A Code node also has an overall task timeout that throws outside your own
`try`/`catch`, so a node doing network work needs a wall-clock budget well
inside it.

### A Code node cannot see what a model sub-node did

`$('Model Node')` reads a node's `main` output, and a model node emits only
under `ai_languageModel`. Token usage and the raw reply are invisible from
inside the workflow. "Have the workflow notice its own call was truncated" is
not possible; read the execution from outside
(`/executions/{id}?includeData=true`).

### `onError: continueRegularOutput` replaces the item

On error the item becomes `{ error }`. Do not set it on a Code node that must
hand its input on.

### In a webhook workflow, validate without throwing

When the Webhook responds through a Respond to Webhook node, an error before
that node means the caller gets a generic 500 or waits for a timeout. Have the
validation node always emit one item, `ok: true` or `ok: false` with a message,
and branch on it.

---

## Expressions

### An expression ends at the first `}}`

n8n closes a `{{ }}` block at the first `}}` it meets, even inside a quoted
string. A JSON example in a `$fromAI` description, or any nested object literal
ending in two braces, cuts the expression off mid-string, and the node throws
"invalid syntax" for every item before it resolves anything. A tool node that
fails this way never starts its sub-workflow, and the agent just sees
`{"error": "invalid syntax"}` and stops using the tool.

`push_workflow.py` refuses to push a workflow with this problem
(`scripts/n8n_repo/lint.py`). Keep examples with braces in a literal field such
as the tool's description.

### A field named `caller` cannot be read

`{{ $json.caller }}` throws "Cannot access \"caller\" due to security
concerns", and the same goes for `arguments` and `callee`. Code nodes are
unaffected. Name the field something else if an expression will read it. On a
node with `onError: continueRegularOutput` this fails silently on every item.

### `$('Node').params` returns the raw stored value

Including the leading `=` of an expression. Strip it, and reuse it only if the
text has no `{{ }}` of its own.

---

## Data Table node

### A "get" returns 50 rows and runs once per input item

Two defaults that compound. Without **Return All**, a get returns the first 50
rows with no warning. Without **Execute Once**, it runs once per incoming item
and concatenates the results. A lookup table quietly stops working when it
passes 50 rows, and thirty input items produce thirty copies of the first page.

Any read meant as "the whole table" needs `returnAll: true`, plus
`executeOnce: true` if anything upstream can emit more than one item. Check the
row count the node emitted, not that it emitted something.

### Two conditions are OR by default

The node's `matchType` defaults to **any condition**. A filter meant as "this
row AND still open" becomes "this row, or every open row", and on an update or
delete that is silent mass damage. Set `matchType: allConditions` on every node
with more than one condition.

Related: update and delete require at least one condition; an update that
matches nothing returns zero items, not an error.

### An update filtered on the value you read is an atomic compare-and-swap

Filter the update on the value you saw (`lock = free`, or
`holder = <the id you read>`) and exactly one of many simultaneous writers gets
a row back; the rest match nothing. That makes a Data Table usable as a lock.
Read-then-upsert is **not** atomic: three webhooks arriving together all read
"free" and all proceed. A person clicking is serial; an agent sends tool calls
in parallel.

Confirm who won by reading the row back, not from the update's output. A
compare-and-swap needs an existing row with a real value to swap on, so seed it
(`holder: "none"`); an empty cell does not match `equals`. To guard on an empty
cell, the node offers an "is empty" condition.

### Point at a table by name to stay portable

Choosing a table from the list stores its id and a project path in the node.
"By Name" mode stores only the name, so the workflow carries nothing specific to
one instance.

### All tables share one size cap

`N8N_DATA_TABLES_MAX_SIZE_BYTES` caps every Data Table on the instance together.
When it is exceeded, inserts and updates into *any* table fail. `GET
/data-tables` reports each table's `sizeBytes`. Give any table that grows a
prune step.

---

## Data Tables over the REST API

- **Page with `nextCursor` only.** `skip` and `offset` are accepted and ignored,
  so a loop built on them re-reads page one forever, or returns the first page
  and looks complete. Never end a loop on "fewer rows than the page size": at an
  exact multiple it never fires. `limit` above 250 is refused. A cursor carries
  its page size but not `filter` or `sortBy`; send those with every page.
- **Encode `filter` with `%20`, not `+`.** Python's `urlencode` defaults render
  a space as `+`, which the rows endpoints reject ("must be url encoded").
  `scripts/n8n_repo/api.py` already encodes this way.
- **Routes are verbs under `/rows`.** `POST /rows/upsert`, `PATCH /rows/update`,
  `DELETE /rows/delete`. `PATCH /rows`, `PUT /rows` and `POST /rows/update`
  answer 405.
- **Upsert inserts when the filter matches nothing**, so it is the wrong tool
  for a guarded write. Use `PATCH /rows/update`, which is the same atomic
  compare-and-swap as the node's update.
- **`filter.type` defaults to `and` here**, the opposite of the node's default.
- **A new column is `null` on existing rows, not `""`.** A guard of
  `eq ""` matches nothing, and the write still reports success. Match with
  `{"condition": "eq", "value": null}`; `isEmpty` is refused by the API.
- **`dryRun: true` with `returnData: true` returns before and after for each
  matched row**, so two entries are one row previewed. A stale filter returns
  `[]`.
- **Read back after any write whose filter you have not proven matches.**
- **`returnData` is the string `"true"` in a query string.** A bare `true` in
  the response means the flag was ignored and the count is unknown.

---

## Empty outputs

### A node with no input items does not run, and the run still succeeds

n8n never executes a node that receives zero items. Anything after a Filter, an
If branch that can be empty, or a sub-workflow that can end with nothing is
silently skipped on the quiet path, including the terminal write or the lock
release, and the execution is green.

### Execute Sub-workflow returns the sub-workflow's last output

In "each" mode it does not emit one item per input. If the sub-workflow ends on
a branch that produced nothing, it emits zero items. Set **Always Output Data**
on any node whose successors must run, and test the quiet path first: it is
usually the common one.

---

## Public REST API

- **Nothing starts a run.** There is no run or execute endpoint. A workflow
  that a script must trigger needs a Webhook trigger and to be published.
- **Running executions are hidden by default.** `GET /executions` omits them;
  ask for `status=running`. A poll that waits for a new id cannot otherwise
  tell "in flight" from "never started".
- **A run can be stopped.** `POST /executions/{id}/stop` works. For an expensive
  workflow whose interesting decision happens in the first second, submit, read
  the response, and stop it: the test costs nothing. A cancelled run saves no
  run data, so observe the decision through the HTTP response or a table row.
- **`PUT /workflows/{id}` stores nodes as given, ids included.** The UI's
  "Import from File" regenerates every node id. This is why `push_workflow.py`
  exists.
- **Read-only fields are rejected, not ignored.** `id`, `active`, `versionId`,
  `meta` and `tags` in a workflow write get a 400. Build the body from a
  whitelist.
- **403 is a missing scope; 400 is the request's shape; 404 is usually the wrong
  path.** A 400 means the endpoint exists and the key may use it. Do not
  generalise one endpoint's 403 to the whole key, and re-probe before trusting
  an old one: scopes change.
- **A webhook 404s for a moment after its workflow is published.** Probe it
  before the first real request.
- **`DELETE` on a published workflow answers 409.** Archive it first.
- **Deleting a workflow deletes its executions.** Read what you need first.
- **The instance's own `/api/v1/openapi.yml` is the authority** on which routes
  exist. Read it before concluding one is missing.

---

## This repo's format

- **Sidecar files are named `<stem>.<field path>.<ext>`**, for example
  `plan__1a2b3c4d.parameters.jsCode.js`. A hand-made
  `plan__1a2b3c4d.jsCode.js` still works, because a `$ref` is resolved by
  literal filename, but the next `disassemble.py` writes the correct name beside
  it and leaves an orphan. The test suite checks for orphans.
- **A node file's name must contain exactly one dot.** That is how a node file
  is told from a sidecar.
- **Two nodes can share one sidecar** by pointing their `$ref` at the same file,
  which keeps a long prompt in one place. A later `disassemble.py` splits it
  back into two copies; it shows up as a new file in `git diff`.
- **Renaming a node by hand does not rewrite expressions.** The n8n UI updates
  `$('Old Name')` references when you rename there; editing `name` in a node
  file does not. Search the workflow's `nodes/` directory for the old name.
- **A connections diff that is only about order is not drift.**
  `disassemble.py` sorts edges; n8n keeps the order they were drawn. A push dry
  run can therefore show `connections` changes when nothing real differs. Check
  that both sides have the same set of targets before calling it order-only.
- **`versionId` changes on every save.** Expect that one-line diff after each
  push.

# <Workflow name> — integration contract

*What other systems may rely on. If the workflow and this file disagree, that is
a bug in one of them: fix it in the same change. Prefer this file to anything
inferred from the n8n canvas.*

## What it does

Two or three sentences: what goes in, what comes out, how long it takes, what it
costs per run if it calls a model.

## Shape of the interaction

Synchronous (the caller waits for the answer) or asynchronous (the caller gets
an acknowledgement and reads the result from a table later), and why.

## 1. Calling it

- Method, path and authentication.
- Every request field: type, limits, default, and what happens when it is wrong.
- Every response: status code, body, and when each occurs.

```json
{"example": "request"}
```

## 2. The tables

For each Data Table the workflow reads or writes:

| Column | Type | Written by | Meaning |
|---|---|---|---|
| `id_column` | string | workflow | ... |

State who may write each column. A column another system writes is that
system's; say what this workflow assumes about it.

## 3. Guarantees

What a reader can count on, stated so it can be tested. For example: exactly
one row per accepted request; a row is never updated after `status` leaves
`running`; `created` is UTC ISO 8601.

## 4. Not guaranteed

What a reader must not assume: ordering, uniqueness, that a field is non-empty,
that a model-written value is one of a fixed set.

## 5. Failure modes

What the caller sees when the model call fails, when a table is unavailable,
when a run is cut off part-way, and how to tell each from success.

## 6. Cost and timing

Measured figures with the date and how they were measured.

## Change log

- YYYY-MM-DD: what changed in the contract, and whether existing callers are
  affected.

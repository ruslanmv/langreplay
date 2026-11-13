# Case files

A case is one production failure on its way to a guarded fix, or one behaviour to protect. It is a small file in
your agent's repository, reviewed in a pull request like code.

```yaml
id: ebook-return-wrong-format
role: fix                          # fix | guard
title: Printed-book return steps for an e-book
source: {trace: 7f3a9c0e41b2..., store: langfuse}
evidence_hash: sha256:9b1c...      # the evidence the criteria were written against
cause:
  statement: The shop's policies were searched before the order was read.
  anchors: ["step:tool/get_order#absent", "step:retrieval/search_policies#1"]
criteria:
  - {id: c1, check: tool_called, tool: get_order, before: search_policies, approved_by: jordan, on: 2026-01-15}
  - {id: c2, check: retrieved_contains, tool: search_policies, value: "E-books", approved_by: jordan, on: 2026-01-15}
  - {id: c3, check: outcome_is, value: replied}            # proposed: counts for nothing yet
```

## Roles

| Role | The original | The candidate | A failure means |
|---|---|---|---|
| `fix` | fails the criteria (that is the failure) | must pass them | the fix did not work |
| `guard` | passes the criteria | must still pass them | a regression |

`langreplay case new <trace> --role guard` proposes criteria from what the original did: how it ended, the tools
it called, no errors. `--role fix` proposes none: what "correct" means for a failure is a person's statement.

## Approval

A criterion counts once it has `approved_by`. Add it by hand in a pull request, or:

```bash
langreplay case approve ebook-return-wrong-format c1 c2 --by jordan
```

Without criterion ids, every proposed criterion of the case is approved. `case approve` rewrites the file, so
YAML comments in it are lost; approve by hand if you keep comments.

## Checks

Tool names accept `*` and `?`.

| Check | Fields | Passes when |
|---|---|---|
| `outcome_is` | `value`, `reason?` | The run ended that way (`replied`, `handed_off`, `failed`). |
| `tool_called` | `tool`, `before?`, `after?`, `args?` | The tool was called; before or after another tool; with those argument values. |
| `tool_not_called` | `tool` | The tool was never called. |
| `max_tool_calls` | `max`, `tool?` | At most that many calls, of that tool or in total. |
| `no_error` | | No step ended in error and the run did not fail. |
| `contains` | `value`, `ignore_case?` | The answer text contains the value. |
| `not_contains` | `value` | The answer text does not contain it. |
| `regex` | `pattern` | The answer text matches. |
| `retrieved_contains` | `value`, `tool?` | A retrieval step (or the named tool) returned the value. |
| `judge` | `command`, `criterion?` | An external judge said so. See below. |

Every check answers `pass`, `fail` or `not_evaluated`. A check that reads steps is `not_evaluated` on a run whose
steps were not recorded.

### `judge`

Some criteria cannot be written as a rule. `judge` runs a command you provide; it receives
`{"input", "output", "criterion"}` as JSON on stdin and prints `{"pass": true, "reason": "..."}`. Use it to call
an LLM judge or any other evaluator.

A judged result is a judgement, not a measurement. It is shown apart, it is not counted in passed or failed, and
it can never raise a case to Fixed.

## Anchors

The cause of a fix case can point into the original evidence. `verify` looks each anchor up with code, no model:

| Anchor | Holds when |
|---|---|
| `step:<id>` | A step with that id exists. |
| `step:<kind>/<name>` | At least one such step ran. |
| `step:<kind>/<name>#<n>` | The n-th such step exists. |
| `step:<kind>/<name>#absent` | No such step ran. |
| `trace:<path>` | The field exists, e.g. `trace:input.customer.plan`. |
| `trace:<path>~<text>` | The field exists and contains the text. |

When every anchor holds, the cause is **Cited**. A broken anchor is named in the report.

## Evidence

`source.trace` points at the original in `.langreplay/traces/`; the customer's text never enters the case file.
`evidence_hash` is a hash of what the run did (input, output, each step's kind, name, input, output, status).
If the stored evidence no longer matches, `verify` says so: the criteria were written against something else.

## Proofs

`langreplay verify --record` appends one entry per measured case to `cases/<id>/proofs.yaml`:

```yaml
- kind: verification
  ran: 2026-01-15T10:15:00Z
  run: 20260115-101500
  build: git:4c1e9a2f0b7d model=my-model
  environment: develop
  criteria: {c1: pass, c2: pass}
  level: guarded
  guards: 41/41
```

Proofs are written by the tool and are the history of what was measured, on which build. Do not edit them.

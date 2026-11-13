# Concepts

## The model

Everything above the adapters reads one shape:

```text
Trace   id, input, output, error, scores, metadata, steps
Step    id, kind, name, parent_id, input, output, status, error, duration_s,
        tool_call_id (tool steps), requests + text (model turns)
```

| Kind | What it is |
|---|---|
| `llm` | A model turn: what it said and the tools it asked for. |
| `tool` | A tool call. |
| `retrieval` | A search that returned documents. |
| `route` | A decision that sends the run somewhere. |
| `stage` | A named part of the agent's pipeline. |
| `other` | Recorded, never compared. |

A source adapter maps a store's own shape onto this. `steps:` in `langreplay.yaml` corrects kinds by name and
drops framework plumbing (see [adapters](adapters.md)).

## System replay

"Replay" means several things in agent tooling: playing recorded bytes back, re-issuing one model call, or
simulating a user. LangReplay does none of these. It sends the **original input** to a **running build of the
whole agent** and records what that build did.

That makes it the right tool for one question: does this build handle the real case that failed? It also means a
replay is not deterministic. The model may answer differently, and the data behind a tool may have changed since
the original ran. LangReplay reports that instead of hiding it (see *tool data that differed* below).

## Outcomes

A run ended in one of three ways, never merged into one number:

| Outcome | Meaning |
|---|---|
| `replied` | The agent answered. |
| `handed_off` | The agent decided to pass the case on. This can be the correct behaviour. |
| `failed` | The run broke: an error, a timeout, no output. Not a decision of the agent. |

Which is which depends on your agent, so it is configuration (`outcomes:` in `langreplay.yaml`).

## Alignment

Two runs of the same input are aligned by structure, never by position alone:

| Confidence | Rule |
|---|---|
| `exact` | Same tool, same arguments, k-th with k-th. |
| `arguments-changed` | Same tool, exactly one call left on each side. |
| `uncertain` | Same tool, as many calls left on each side, paired in order. Counted apart; never the first divergence. |
| `by-position` | The last model turns that asked for nothing. |
| `unmatched` | Only one side has the step: added or removed. |

Model turns are paired through the calls they asked for. A tool call that contains model turns is a delegation
to a sub-agent: its steps are aligned against the counterpart delegation's. Anything else under a tool call
happened inside the tool and is left out, because one side often records it and the other does not.

Arguments are normalised for matching only (keys sorted, strings trimmed, host names lower-cased, your replay
substitutions undone). What is shown stays as recorded.

## Behaviour, reliability, quality

`verify` reports three things and keeps them apart:

- **Behaviour**: did the routing, the answer text or the flow change. Marked, not judged.
- **Reliability**: did the candidate run to an end.
- **Quality**: only approved criteria decide it.

**Tool data that differed** counts calls made with the same arguments on both sides that answered differently
without failing. When it is not zero, a change may come from the data and not from the build. Volatile fields
(timestamps, request ids) can be excluded with `diff.ignore_keys`.

## The claim ladder

| Level | Reached when |
|---|---|
| `suggested` | The case has a written cause. |
| `cited` | Every anchor of the cause resolves in the original evidence. |
| `reproduced` | A `baseline` run (the unfixed build) fails at least one approved criterion. |
| `isolated` | The case's proofs hold an isolation experiment whose result flipped. |
| `fixed` | At least one approved criterion fails on the original, and all pass on the candidate. |
| `guarded` | Fixed, and every evaluated guard case passes in the same verification. |

A case shows the highest level reached and a note for each gap ("not reproduced: no baseline run"). Levels are
computed on every `verify`; nobody types them in.

### Isolation and probes

`isolated` is the level for causes shown by experiment: rerun one thing alone and see whether the result flips.
The planned first probe retests a failed tool call by itself, read-only, with the original arguments. If the tool
answers, the tool was not the cause; if it fails the same way, it was.

No probe ships yet. `langreplay/probes.py` defines the port and the proof entry, and `verify` already honours it.
A probe must run only against a non-production target, only tools on an explicit read-only allow-list, and only
after a person approved the plan.

## Where things live

```text
langreplay.yaml            the project file (targets, outcome rules, masking)      in git
cases/<id>/case.yaml       what failed and what correct means; written by people   in git
cases/<id>/proofs.yaml     what was measured, on which build; written by verify    in git
.langreplay/traces/        the original evidence                                   local, ignores itself
.langreplay/runs/<run>/    each run's manifest and candidates                      local, ignores itself
```

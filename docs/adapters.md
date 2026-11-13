# Adapters

LangReplay has four ports. Each is small on purpose; an adapter that needs hundreds of lines is a sign the port
is the wrong shape, and worth an issue.

| Port | Question it answers | Shipped |
|---|---|---|
| Source | Given a trace id, what did the run do? | Langfuse; files (LangReplay, Langfuse, OTLP JSON) |
| Target | Given the original input, what does this build do? | `http`, `command`, `python` |
| Check | Does this run meet this criterion? | Ten checks (see [case files](case-file.md)) |
| Probe | Does the result flip when one thing changes? | The port only (see [concepts](concepts.md)) |

## Mapping your agent without writing code

Most agents need configuration, not an adapter.

**Step kinds.** Frameworks record tool calls and retrievals as plain spans, and add plumbing spans of their own.
Correct them by name:

```yaml
steps:
  tool: ["^lookup_"]
  retrieval: ["^search_policies$"]
  route: ["^router$"]
  ignore: ["^Runnable", "^ChannelWrite"]     # dropped; their children move up to the nearest kept step
```

**Outcomes.** Say how to read the way a run ended:

```yaml
outcomes:
  - when: {path: output.outcome, equals: escalated}
    outcome: handed_off
    reason: {path: output.reason}
  - when: {step: escalate}
    outcome: handed_off
```

A condition takes `path` with `equals`, `in`, `contains`, `matches` or `exists`; `step`; `step_error`; or
`error: true`. A list under `when` means all of them. The first matching rule decides.

**Replay substitutions.** If a replay swaps a production identifier for a test one, say so, and the alignment
treats the two as the same argument:

```yaml
replay:
  substitutions: {"TEST-ACCOUNT-7": "REAL-ACCOUNT-7"}     # candidate value: original value
```

**Volatile fields.** Keys to ignore when comparing tool answers:

```yaml
diff:
  ignore_keys: [timestamp, request_id]
```

## Targets

A target must declare its `environment`. One declared as production (`prod`, `production`, `live`) is refused.

The answer of a target may carry:

| Field | Then |
|---|---|
| `trace` | The candidate's own trace, in any format `import file` reads. Best: nothing else is needed. |
| `trace_id` | The candidate's steps are read from the source, waiting up to `trace.wait_s` for the store to have them. |
| only `output` | The answer is compared and checked. Step criteria are "not evaluated". |

`response:` maps your agent's field names (`{output: reply, trace_id: meta.trace}`), and `body:` builds the
request from the original input (`"$input"`, `"$input.question"`, `"${input.customer.id}"` inside a string,
`"$trace_id"`, `"$run_id"`).

## Writing a source

A source is a class with `kind` and `fetch(trace_id) -> Trace`. Build `Step` objects in execution order and let
`requests_of` read a model turn's tool requests; it understands the OpenAI, LangChain and Anthropic shapes:

```python
from langreplay.model import Step, Trace
from langreplay.sources.common import requests_of, said

class MyStoreSource:
    kind = "mystore"

    def fetch(self, trace_id: str) -> Trace:
        raw = my_client.get(trace_id)
        steps = [Step(id=s["id"], kind="llm", name=s["name"], parent_id=s.get("parent"),
                      requests=requests_of(s["output"]), text=said(s["output"])) for s in raw["spans"]]
        return Trace(id=trace_id, input=raw["input"], output=raw["output"], source=self.kind, steps=steps)
```

Raise `LookupError` when the trace does not exist. `sources/langfuse.py` is the reference: about a hundred lines.
Registering a new kind in `make_source` is a one-line change today; a plugin entry point is on the roadmap.

## Secrets

Configuration names environment variables (`${env:NAME}`, `${env:NAME:-default}`); values are read when used.
LangReplay does not load `.env` files. Export the variables in your shell or your CI.

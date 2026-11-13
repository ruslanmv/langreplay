# LangReplay

**From production failure to verified fix.**

Replay a real AI agent failure against a new build, compare the two runs step by step, and learn whether the fix
actually worked, without breaking what already did.

LangReplay sits on top of the trace store you already have. It does not collect traces and it is not another
dashboard. It answers three questions:

1. What did the agent do differently this time?
2. Do the criteria a person approved for this failure pass now?
3. Do the cases that worked before still work?

It never says more than was measured. A different answer is not a better answer, and "not evaluated" is a result.

> Status: alpha (0.1.0). The command line and the file formats may still change.

## Try it in a minute

No keys, no network, no containers:

```bash
pip install -e .
```

```bash
langreplay demo
```

The demo is a small scripted shop assistant for an invented bookshop, with a real bug: it searches the shop's
policies without reading the order, so a customer who bought an e-book gets the return steps for a printed book.
Three invented customer messages were answered by the buggy version; a reviewer flagged one. The
demo replays them against the buggy build and the fixed build, then verifies:

```text
LangReplay — run 20260115-101500 on v2 (local) · agent=v2

Ran                3 traces    replied 2 · handed off 1 · failed to run 0
Behaviour          2 changed   routing 0 · answer 1 · flow 2 · unchanged 1
Approved criteria              passed 10 · failed 0 · not evaluated 0
Guards                         2 of 2 still pass

Cases
  Guard holds          damaged-book-goes-to-claims — A damaged book is handed to the claims team
  Guard holds          delivery-time-answer — A delivery question is answered from the policy
  Fixed · Guarded      ebook-return-wrong-format — Printed-book return steps for an e-book
      c1   tool_called         pass           (original: fail) — get_order called 1 time
      c2   retrieved_contains  pass           (original: fail) — found in 1 of 1 retrievals
      c3   contains            pass           (original: fail) — the answer contains the text
      c4   outcome_is          pass           (original: pass) — ended: replied

Result: 1 fix verified.
```

Two conversations changed. One of them is a guard whose flow changed (the fixed assistant makes one more call) and which
still holds. That is the point: changed is reported, and judged only against approved criteria.

## How it works

```text
 trace store ──import──▶ original ──replay──▶ target (a build of your agent)
 (Langfuse, files)          │                      │
                            └────── compare ◀──────┘ candidate
                                       │
              case files ──────────▶ verify ──▶ report (text · Markdown · JSON) ──▶ CI gate
```

| Step | Command | What happens |
|---|---|---|
| Import | `langreplay import langfuse --trace <id>` or `import file traces.json` | The original run is saved locally as evidence. |
| Replay | `langreplay replay --target local` | The original input is sent to a running build of your agent. The whole agent runs again, tools included. |
| Compare | `langreplay diff <case or trace>` | The two runs are aligned by structure (tool and arguments, never position alone) and the first divergence is marked. |
| State the fix | `langreplay case new <trace>` then edit and `case approve` | A small file says what a correct run must do. A person approves each criterion. |
| Verify | `langreplay verify` | Criteria are evaluated on the original, the baseline and the candidate. Exit code 1 fails the build. |

## Use it on your agent

```bash
langreplay init
```

Edit `langreplay.yaml`: point a target at your agent and, if you use Langfuse, export `LANGFUSE_HOST`,
`LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`.

```yaml
targets:
  local:
    kind: http
    environment: local                       # required; production is refused
    url: http://127.0.0.1:8000/chat
    body: {message: "$input.message"}
    response: {output: reply, trace_id: trace_id}
    trace: {from: source, wait_s: 30}        # read the candidate's steps from the trace store
```

```bash
langreplay import langfuse --trace 7f3a9c0e
```

```bash
langreplay case new 7f3a9c0e --id wrong-format --title "Printed-book return steps for an e-book"
```

Write what a correct run must do in `cases/wrong-format/case.yaml`:

```yaml
id: wrong-format
role: fix
source: {trace: 7f3a9c0e..., store: langfuse}
evidence_hash: sha256:...
cause:
  statement: The shop's policies were searched before the order was read.
  anchors: ["step:tool/get_order#absent", "step:retrieval/search_policies#1"]
criteria:
  - {id: c1, check: tool_called, tool: get_order, before: search_policies}
  - {id: c2, check: retrieved_contains, tool: search_policies, value: "E-books"}
```

```bash
langreplay case approve wrong-format --by jordan
```

```bash
langreplay replay --target local --role baseline
```

Make your fix, restart the agent, then:

```bash
langreplay replay --target local --repo ../my-agent --label model=my-model
```

```bash
langreplay verify --record
```

The case file holds a pointer to the evidence and a hash of it, never the customer's words. It lives in your
repository and is reviewed like code. Evidence stays in `.langreplay/`, which ignores itself in git.

## The claim ladder

Every fix case carries the highest level that was measured, and says what is missing for the next one.

| Level | It means |
|---|---|
| Suggested | Someone wrote a cause. Nothing checked it. |
| Cited | Every anchor of the cause exists in the original evidence. Checked by code, not by a model. |
| Reproduced | A replay of the unfixed build (`--role baseline`) failed the same approved criteria. |
| Isolated | A rerun that changed one thing flipped the result. The port exists; no probe ships yet. |
| Fixed | The approved criteria fail on the original and all pass on the candidate. |
| Guarded | Fixed, and every guard case in the same verification still passes. |

Rules the tool keeps:

- Criteria that already pass on the original do not describe the failure, so passing them proves no fix.
- A proposed criterion is evaluated and shown, and counts for nothing until a person approves it.
- A `judge` criterion (an external or LLM judge) is shown apart and can never make a case Fixed.
- A criterion that needs the steps is **not evaluated** when the candidate's steps were not recorded.

## What it reads and what it runs against

| | Supported | Notes |
|---|---|---|
| Sources | Langfuse (REST API), JSON and JSONL files in LangReplay, Langfuse or OTLP format | OTLP reading is experimental. |
| Targets | `http`, `command` (stdin/stdout), `python` (`module:function`) | A target must declare its environment. |
| Checks | `outcome_is`, `tool_called`, `tool_not_called`, `max_tool_calls`, `no_error`, `contains`, `not_contains`, `regex`, `retrieved_contains`, `judge` | See [docs/case-file.md](docs/case-file.md). |
| Reports | text, Markdown, JSON | Masked by default; `--reveal` shows values on your machine. |

## In CI

```bash
langreplay verify --fail-on any --format md --out langreplay-report.md
```

Exit code 1 means an approved criterion failed on a fix case or a guard regressed; `--fail-on criteria`,
`regression` or `none` narrows it. Templates for GitHub Actions and GitLab CI are in [examples/ci](examples/ci);
they are starting points and have not been run in a real pipeline yet.

## In a browser

```bash
langreplay ui --open
```

starts the local web app at `http://127.0.0.1:7340`: cases with their claim ladder and the step-by-step
comparison, runs with their report, builds measured, a trace's steps, and the documentation of the installed
version. It is read-only in this release, answers only requests addressed to this machine, and shows every value
masked. Nothing to install beyond LangReplay itself: no Node, no build step.

### Flow Studio: see your agent's workflow and ask about it

**Flow Studio** in the web app connects an agent's repository (a folder on this machine), reads its LangGraph
workflow from the source without running it, and draws it as an interactive graph. Click a step to see what it
does and where it is implemented, and ask the AI Architect about it; every statement shows its evidence and
whether it was read from the source, deduced, or is not known. Five example agents, one per common architecture,
are built in.

```bash
langreplay flow discover ~/work/my-agent
```

```bash
langreplay flow ask "Which paths reach the end without a check?"
```

With traces imported from Langfuse or from files, **Observed** lays recorded executions over the graph: the path
taken, time per step, errors, and what could not be matched.

Discovery, the graph, step details, the answers and the observed mode are built. Experiments and their replay
from Flow Studio are planned: [docs/flow-studio.md](docs/flow-studio.md) says exactly what exists.

### In a container, with make

On Linux, macOS or WSL, with Docker and Compose v2:

```bash
make install
```

```bash
make start
```

`make install` creates `.venv` (with uv when it is installed) and builds the image. `make start` builds the image if
needed, creates the demo project in `.run/demo` on the first run, starts the container, waits until
`/api/health` answers, and prints the address. On WSL the same address opens in the Windows browser.

**Ports.** The app tries 7340 first. A port is skipped when something listens on it on this machine, when a Docker
container publishes it, or, on WSL, when a Windows program holds it; the next free one is used and `make start`
says which. The choice is kept in `.run/langreplay.env`, so the address stays the same across restarts while the
port is free. `make port` shows what it would pick and why.

| Command | What it does |
|---|---|
| `make start PROJECT=~/work/my-agent` | Serve another LangReplay project (a folder with `langreplay.yaml`) |
| `make start PORT=7400` | Try 7400 first, instead of the remembered port |
| `make status` · `make logs` | The container, its address and health · its log |
| `make stop` · `make restart` | Stop and remove the container (files stay) · stop, then start on the same port |
| `make ui` | The same app without a container, on a free port |
| `make help` | Every target |

The container listens on 127.0.0.1 only, runs as your user so files it writes in the project stay yours, has a
read-only root file system and no Linux capabilities, and is removed by `make stop`.

## Repair with SelfRepair and GitPilot

A fix case can be repaired from its page: **Propose a fix** sends sanitized evidence to SelfRepair for a
read-only plan by GitPilot, a person approves the plan and its file scope, the patch is made in a disposable
workspace, and LangReplay replays the case and its guards on it before a draft pull request can be opened.
LangReplay never edits code, and "verified" comes only from its own replay. See [docs/repair.md](docs/repair.md)
for the contract, the setup and the safety rules. SelfRepair implements its side as `/v1/agent-repairs`.

## From a coding agent (MCP)

```bash
langreplay -C path/to/your/project mcp
```

serves the project to any MCP client over stdio: cases and their claims, comparisons with the first divergence,
run reports, builds and failures, all masked. Tools that write (propose a case, start a replay, record proofs)
are off until `langreplay.yaml` enables them, and none of them approves a criterion. See
[docs/mcp.md](docs/mcp.md).

## Limits you should know

- **A replay is not a recording.** The agent runs again with live tools, so a difference can come from data that
  changed since the original ran. When the same call with the same arguments answers differently, the report
  counts it as *tool data that differed* instead of blaming the build.
- **Replays can have side effects.** If your agent's tools write, replay only against an environment where that
  is safe. LangReplay refuses a target declared as production; it cannot know what the tools behind your other environments do.
- **The steps come from your traces.** If the target returns only an answer, the answer is compared and checked,
  and step criteria say "not evaluated".
- **The web UI only reads.** Importing, replaying, writing cases and approving happen on the command line for
  now.

## Documentation

- [Concepts](docs/concepts.md): the model, system replay, alignment, the ladder.
- [Case files](docs/case-file.md): the format, every check, anchors, proofs.
- [Adapters](docs/adapters.md): writing a source or a target, mapping your agent's steps and outcomes.
- [MCP server](docs/mcp.md): the tools, the resources, and what the server never does.
- [Repair](docs/repair.md): LangReplay × SelfRepair × GitPilot, the contract and the safety rules.
- [Flow Studio](docs/flow-studio.md): workflow discovery, the graph, the AI Architect, status and next steps.
- [Roadmap](docs/roadmap.md).

## Development

```bash
make install
```

```bash
make check
```

`make check` runs ruff, then the tests. Without make: `pip install -e ".[dev]"`, then `ruff check src tests scripts`
and `pytest`. The kernel is standard-library Python plus PyYAML. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

Apache-2.0. See [LICENSE](LICENSE).

# MCP server

LangReplay speaks the [Model Context Protocol](https://modelcontextprotocol.io), so a coding agent in your editor,
or any MCP client, can work from the same facts the command line shows: which cases are fixed, where a candidate
first diverged from the original, what a run measured, which builds were measured, which traces failed to run.

```bash
langreplay -C path/to/your/project mcp
```

It serves the project over stdio: one JSON-RPC message per line on stdin and stdout. Logs go to stderr.

## Connect a client

Most MCP clients take a server entry of this shape in their configuration:

```json
{
  "mcpServers": {
    "langreplay": {
      "command": "langreplay",
      "args": ["-C", "/path/to/your/project", "mcp"]
    }
  }
}
```

The project folder is the one that holds `langreplay.yaml`. The server reads the project again on every call, so
new cases, runs and configuration are picked up without a restart.

## Tools

Read tools are always on. Every answer is masked with the project's masking rules, and long values are cut with a
note saying how long they were.

| Tool | What it answers |
|---|---|
| `list_traces` | The imported traces: how each ended, its steps, reviews and cases. |
| `get_trace` | One trace as steps: model turns with the tools they asked for, tool calls with arguments and results. |
| `list_cases` | Every case with its approved and proposed criteria and the claim measured on the latest candidate run. |
| `get_case` | A case's definition, its proofs, and what was measured: the level, each criterion on the original, baseline and candidate, and what is missing for the next level. |
| `list_runs` | Replay runs, newest first, with target, environment, role and build. |
| `get_run_report` | A run measured against the cases: the same content as `langreplay verify --format json`. |
| `get_comparison` | An original against its candidate, aligned step by step, with the first divergence. Changed rows only unless `all_rows` is true. |
| `get_builds` | Runs grouped by the build they measured, with the latest candidate run's results per build. |
| `list_failures` | The traces of a run that failed to run, with the error and the failing step, and tool errors the agent got past. |
| `get_check_reference` | The checks a criterion can use and the anchor forms a cause can cite. |
| `get_repair_evidence` | The sanitized, immutable evidence package of a repair attempt, for a coding worker ([repair.md](repair.md)). |
| `get_repair_attempt` | Where a repair attempt stands: state, approvals and scope, changed files, checks, LangReplay's verification. |
| `list_repair_attempts` | The repair attempts of a fix case, newest first. |

Write tools are off until the project names them:

```yaml
mcp:
  write_tools: [propose_case]          # also: start_replay, record_proofs
```

| Tool | What it does |
|---|---|
| `propose_case` | Writes a new case file for an imported trace. Its criteria are written as proposed: none is approved. Returns each criterion's result on the original and warns when a fix criterion already passes there. |
| `start_replay` | Replays originals against a configured target and waits for the run to finish. |
| `record_proofs` | Measures a run and appends the result to each case's `proofs.yaml`. |

Tools carry the protocol's hints: read tools are marked read-only; `start_replay` is marked as possibly
destructive and open-world, because the agent runs again with its real tools. MCP clients usually ask the person
before a tool that is not read-only runs; that prompt is the approval.

## Resources

| URI | Content |
|---|---|
| `langreplay://case/<id>` | The same answer as `get_case`. |
| `langreplay://run/<id>/report` | The same answer as `get_run_report` for that run. |
| `langreplay://trace/<id>` | The same answer as `get_trace`. |

`resources/list` lists the cases and the latest candidate runs.

## What it never does

- **Reveal a value.** There is no reveal through MCP; masking always applies.
- **Approve a criterion.** `propose_case` drops any `approved_by` it is given. People approve with
  `langreplay case approve` or in a pull request.
- **Run a command from a request.** `propose_case` refuses `judge` criteria, because a judge runs a command. Add
  one to a case file by hand, where it is reviewed.
- **Replay against production.** `start_replay` uses only targets from `langreplay.yaml`, and the kernel refuses a
  target declared as production. One call replays at most 100 traces.
- **Corrupt the protocol stream.** Anything a target prints during a replay is sent to stderr.

## Protocol

Protocol revisions 2025-11-25, 2025-06-18, 2025-03-26 and 2024-11-05 are accepted; the server answers with the
revision the client asks for, or the newest one. Tool results carry the JSON as text and, from 2025-06-18, as
`structuredContent` too. An unknown tool is a protocol error; invalid arguments and failures inside a tool come
back as a tool result with `isError`, so the model can correct itself.

The test suite drives the server through the official MCP Python client over real stdio, when that package is
installed.

## Not yet

- **HTTP.** Only stdio for now. The local web app (`langreplay ui`, not built yet) is planned to serve the same
  tools at `/mcp`, behind its local token.
- **Progress.** `start_replay` answers when the run has finished; it sends no progress notifications.
- **Troubleshooting records and docs search.** `list_failures` returns recorded facts only; the rules that name
  where a run broke are on the roadmap, and so is searching the docs.

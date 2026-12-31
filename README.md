<div align="center">

<img src="src/langreplay/ui/static/favicon.svg" width="72" height="72" alt="LangReplay logo">

# LangReplay

### From production failure to verified fix.

**The open-source replay and regression workbench for AI agents.**

Replay real failures. Understand what changed. Verify the fix against approved criteria.<br>
Ship improvements without losing the behavior that already works.

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-6e69f5.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg)](pyproject.toml)
[![Version 0.1.0](https://img.shields.io/badge/version-0.1.0-6e69f5.svg)](pyproject.toml)
[![Status: Alpha](https://img.shields.io/badge/status-alpha-d97706.svg)](docs/roadmap.md)

[Quickstart](#quickstart) · [Flow Studio](#flow-studio) · [Langfuse integration](#connect-your-agent) · [CI/CD](#continuous-integration) · [MCP](#mcp-for-coding-agents) · [Documentation](#documentation)

</div>

---

## Why LangReplay?

AI agents can fail in ways conventional tests struggle to explain. A tool is called in the wrong order. A retrieval step returns the wrong policy. A prompt change fixes one conversation but breaks another. A new model produces a different answer — but is it actually better?

Observability tells you what happened. **LangReplay turns recorded executions into reproducible engineering cases.**

Bring a trace from Langfuse or a file, run the same input against a development build, inspect the first divergence, and verify the outcome using criteria approved by a person. Keep successful cases as regression guards.

No replacement for your trace store. No mandatory hosted service. No LLM judge deciding on its own whether your fix worked.

| | What you can do |
| :--- | :--- |
| **Replay real failures** | Run the agent again with its model and tools in a non-production environment. |
| **Compare behavior structurally** | Align model turns, tool calls and retrievals by their structure and identify the first divergence. |
| **Verify with evidence** | Evaluate approved criteria against the original, baseline and candidate runs. |
| **Protect working behavior** | Keep guard cases and measure regressions before release. |
| **Understand the architecture** | Discover Python LangGraph workflows with Flow Studio; inspect source and recorded execution paths. |
| **Work where you build** | Use the CLI, local web app, CI reports or Model Context Protocol (MCP). |

> **Release status:** Alpha 0.1.0. LangReplay is Apache-2.0 licensed and intended for developers experimenting with evidence-driven agent testing. CLI and file formats may change. Planned capabilities are identified explicitly in the [roadmap](docs/roadmap.md).

## Quickstart

**Try a complete failure-to-fix workflow with invented data and no API keys.**

Requirements: Python 3.10+ and Git. A virtual environment is recommended.

```bash
git clone https://github.com/ruslanmv/langreplay.git
cd langreplay

python -m venv .venv
source .venv/bin/activate              # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .

langreplay demo
```

After dependencies are installed, the demo runs offline, without an LLM API, trace server or containers.

### Install from PyPI (after the first official release)

Once an official release is published at [pypi.org/project/langreplay](https://pypi.org/project/langreplay/), install it in a virtual environment:

```bash
python -m pip install langreplay
langreplay demo
```

For an isolated CLI installation, use `pipx install langreplay`. Until publication is confirmed, use the source installation above. Maintainers: see the [release runbook](docs/releasing.md).

The demo follows an invented bookshop assistant that gives printed-book return instructions to an e-book customer because it searches the policy before reading the order. The built-in example runs the original, buggy and fixed builds and checks both the fix and unaffected behavior.

**Illustrative demo report** (the run ID and timing vary):

```text
LangReplay — run 20260115-101500 on v2 (local) · agent=v2

Ran                3 traces    replied 2 · handed off 1 · failed to run 0
Behaviour          2 changed   routing 0 · answer 1 · flow 2 · unchanged 1
Approved criteria              passed 10 · failed 0 · not evaluated 0
Guards                         2 of 2 still pass

Cases
  Guard holds          damaged-book-goes-to-claims
  Guard holds          delivery-time-answer
  Fixed · Guarded      ebook-return-wrong-format
      c1   tool_called         pass           (original: fail)
      c2   retrieved_contains  pass           (original: fail)
      c3   contains            pass           (original: fail)
      c4   outcome_is          pass           (original: pass)

Result: 1 fix verified.
```

Two conversations changed, but both existing guards still pass. **Changed is not the same as improved.** The verdict follows the approved evidence, not the number of differences.

The demo prints its generated project directory. Open that project in the browser:

```bash
langreplay -C /path/to/printed-demo-project ui --open
```

## How it works

```mermaid
flowchart LR
    S["Langfuse / trace files"] --> I["Import original"]
    I --> B["Replay baseline"]
    I --> C["Replay candidate"]
    B --> V["Align and compare"]
    C --> V
    K["Human-approved case criteria"] --> Q["Verify"]
    V --> Q
    Q --> R["Reports and CI gates"]
    Q --> G["Optional repair workflow"]
```

LangReplay stays outside your application's live request path. It reads traces after the fact, executes explicitly configured test targets, and produces local evidence and reviewable reports.

| Stage | Command | Result |
| :--- | :--- | :--- |
| Import | `langreplay import langfuse --trace <id>` | Original evidence saved locally |
| Reproduce | `langreplay replay --target local --role baseline` | Measure the unfixed build |
| Replay | `langreplay replay --target local` | Measure the candidate build |
| Compare | `langreplay diff <case-or-trace>` | Aligned steps and first divergence |
| Define | `langreplay case new <trace>` | A versionable failure or guard case |
| Approve | `langreplay case approve <case> --by <reviewer>` | Human-approved criteria |
| Verify | `langreplay verify --record` | Evidence-backed verdict and proof record |

### The claim ladder: proof, not promises

Each fix case reports the strongest claim supported by its evidence and what is missing for the next claim.

| Claim | What it establishes |
| :--- | :--- |
| **Suggested** | A cause has been proposed, but not checked. |
| **Cited** | The cause's anchors exist in the original evidence. |
| **Reproduced** | The unfixed build fails the same approved criteria. |
| **Isolated** | A controlled change flips the result. The probe interface exists; an implementation is planned. |
| **Fixed** | Approved deterministic criteria demonstrate that the original failure is corrected on the candidate. |
| **Guarded** | The fix is verified and all guards in the verification still pass. |

An LLM or external judge may provide an additional assessment, but cannot independently establish a Fixed claim. Proposed criteria do not count until approved. Criteria that need missing execution steps report **not evaluated**, not pass. A condition already satisfied in the original does not demonstrate that a failure was fixed.

See [concepts](docs/concepts.md) and [case files](docs/case-file.md) for precise claim semantics.

## Local workbench

```bash
langreplay ui --open
```

Open an existing LangReplay project in a browser at `http://127.0.0.1:7340`. The built-in UI requires no Node.js frontend build.

| Workspace | What it provides |
| :--- | :--- |
| **Cases** | Approved criteria, claim status, evidence and step-by-step comparisons |
| **Runs** | Replay results, verification reports and execution outcomes |
| **Builds** | The builds measured and their recorded results |
| **Traces** | Recorded steps, inputs, outputs and errors with display masking |
| **Flow Studio** | Workflow graph, source evidence and observed execution paths |
| **Documentation** | Documentation for the installed version |

Choose **Account and appearance → Appearance** to switch between Classic and the optional Premium layout. Both support narrow mobile-sized viewports and preserve the same evidence, workflows and controls. The theme preference is independent. See [responsive appearance design](docs/ui/RESPONSIVE_PREMIUM.md).

Core case authoring, import and replay remain CLI-driven in this release. The optional configured repair workflow adds its own approval-controlled actions. The app binds to loopback; it is not an authenticated public multi-tenant web service.

## Flow Studio

**See the architecture behind an agent's behavior.**

Connect a local checkout, discover its Python LangGraph workflow without executing its source, inspect individual steps, and explore how recorded executions traverse the graph.

```bash
langreplay flow discover ~/work/my-agent
langreplay flow ask "Which paths reach the end without a check?"
langreplay flow observe
```

Flow Studio separates source-verified facts, deductions, unresolved behavior and observed execution evidence. Each answer from the AI Architect is grounded in the workflow context and its evidence. The architect can use built-in rules or a configured model.

- **Discover:** read LangGraph nodes, edges, routers, tool nodes and source references.
- **Explore:** pan, zoom and inspect steps, prompts, tools and implementation locations.
- **Ask:** investigate the workflow with evidence-linked answers.
- **Observe:** overlay imported traces, visited steps, timing, errors and unmatched observations.

Explore five built-in architecture examples:

```bash
langreplay flow examples
langreplay flow discover --example research_assistant
```

The current discovery adapter targets Python LangGraph; other frameworks are detected rather than automatically reconstructed. Visual workflow experiments and replay directly from Flow Studio are planned.

[Explore Flow Studio →](docs/flow-studio.md)

## Connect your agent

LangReplay works with an existing observability system and development target. The following example assumes a local agent exposes a JSON HTTP chat endpoint that returns a reply and a candidate trace ID.

### 1. Initialize a project

```bash
langreplay init
```

Edit the generated `langreplay.yaml`:

```yaml
source:
  kind: langfuse
  host: ${env:LANGFUSE_HOST}

targets:
  local:
    kind: http
    environment: local
    url: http://127.0.0.1:8000/chat
    body:
      message: "$input.message"
    response:
      output: reply
      trace_id: trace_id
    trace:
      from: source
      wait_s: 30
```

Adapt the input and response mapping to your agent. LangReplay also supports command-line and in-process Python targets; a target can return a complete trace directly instead of a trace ID.

### 2. Import original evidence

Connect to Langfuse Cloud or a compatible self-hosted Langfuse instance using project credentials:

```bash
export LANGFUSE_HOST=https://cloud.langfuse.com
# Set LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY securely in your environment.

langreplay import langfuse --trace YOUR_TRACE_ID
```

Or import traces from a file:

```bash
langreplay import file traces.json
```

The Langfuse adapter uses the public REST API to read traces, observations and scores. It does not collect production telemetry or modify the trace store. Verify API compatibility and project permissions for your deployment.

### 3. Define what correct means

```bash
langreplay case new YOUR_TRACE_ID --id wrong-format \
  --title "Printed-book return steps for an e-book"
```

Edit `cases/wrong-format/case.yaml`, keeping its generated identity, source and evidence hash. For example, add these illustrative cause anchors and criteria:

```yaml
cause:
  statement: The shop's policies were searched before the order was read.
  anchors:
    - "step:tool/get_order#absent"
    - "step:retrieval/search_policies#1"

criteria:
  - id: c1
    check: tool_called
    tool: get_order
    before: search_policies
  - id: c2
    check: retrieved_contains
    tool: search_policies
    value: E-books
```

Review the evidence and criteria, then approve them as a person:

```bash
langreplay case approve wrong-format --by jordan
```

A case stores its evidence reference and hash. Do not copy personal data or secrets into case criteria, titles or causes; these files may be reviewed in Git.

### 4. Replay and verify

Run the unfixed development build first:

```bash
langreplay replay --target local --role baseline
```

Make your change, restart your development agent, then run:

```bash
langreplay replay --target local --repo ../my-agent --label model=my-model
langreplay diff wrong-format
langreplay verify --record
```

Now you have a comparison, a verdict and a proof record for the case. Add guard cases representing existing behavior before relying on the result for a release.

[Adapter configuration →](docs/adapters.md) · [Case format and checks →](docs/case-file.md)

## Integrations

| Integration | Current support |
| :--- | :--- |
| **Langfuse** | Read-only REST trace import; cloud or compatible self-hosted host |
| **JSON / JSONL** | LangReplay and Langfuse trace formats |
| **OpenTelemetry (OTLP)** | Experimental file import |
| **HTTP agents** | JSON request/response mappings and candidate trace retrieval |
| **Command-line agents** | JSON over stdin/stdout |
| **Python agents** | Callable target using `module:function` |
| **LangGraph** | Static discovery and runtime overlays in Flow Studio |
| **MCP clients** | Local stdio server with masked read tools and opt-in writes |
| **GitHub Actions / GitLab CI** | Example workflow templates |
| **SelfRepair / GitPilot** | Optional human-approved repair integration |

**Built-in checks:** `outcome_is`, `tool_called`, `tool_not_called`, `max_tool_calls`, `no_error`, `contains`, `not_contains`, `regex`, `retrieved_contains` and `judge`. Reports support text, Markdown and JSON.

## Continuous integration

Make verification part of your development workflow:

```bash
langreplay verify --fail-on any --format md --out langreplay-report.md
```

The command returns exit code 1 for the selected criterion failures or guard regressions. Use `--fail-on criteria`, `regression` or `none` to narrow policy. Inspect missing evidence and not-evaluated checks separately; an exit code of zero is not proof of complete coverage.

Starter templates: [GitHub Actions](examples/ci/github-actions.yml) · [GitLab CI](examples/ci/gitlab-ci.yml).

These templates require adaptation and have not been validated in a real external pipeline. Install from an authorized checkout until distribution is confirmed. Use approved sanitized fixtures, restricted credentials and an isolated target; never expose production trace credentials to untrusted pull request jobs.

## AI-assisted repair

**Evidence first. Human approval before a patch. Verification before a draft PR.**

LangReplay integrates with configured SelfRepair and GitPilot services to support a controlled repair lifecycle:

```mermaid
flowchart TD
    F["Approved failing case"] --> P["SelfRepair / GitPilot: read-only plan"]
    P --> H{"Human approves plan and scope?"}
    H -->|No| N["Stop"]
    H -->|Yes| W["Patch in disposable workspace"]
    W --> V["LangReplay replays fix and guards"]
    V -->|Verified| D["Draft PR eligible for review"]
    V -->|Not verified| E["Report evidence and limitations"]
```

LangReplay owns evidence and verification; the external repair service owns orchestration, patch creation and PR submission. The repair integration does not make LangReplay an autonomous code-editing agent. A model's assertion that it fixed something is never sufficient.

[Repair contract and configuration →](docs/repair.md) · [Offline repair verdict](docs/lm-replay.md)

## MCP for coding agents

Expose a project's evidence to an MCP-compatible coding assistant over stdio:

```json
{
  "mcpServers": {
    "langreplay": {
      "command": "langreplay",
      "args": ["-C", "/path/to/project", "mcp"]
    }
  }
}
```

Ask a connected assistant which cases failed, where the candidate first diverged, what a run actually measured, or which guards regressed.

Read operations are masked by default. Write tools are explicitly enabled per project and cannot approve criteria. Remote HTTP transport is planned, not shipped.

[Full MCP reference →](docs/mcp.md)

## Run with Docker

On Linux, macOS or WSL with Docker and Compose v2:

```bash
make install
make start
```

This builds the image, prepares a demo project if needed, waits for health, and prints the local browser URL. The service tries port 7340 first and selects another free port when necessary.

| Command | Purpose |
| :--- | :--- |
| `make start PROJECT=~/work/my-agent` | Serve an existing LangReplay project |
| `make start PORT=7400` | Try a preferred port |
| `make status` / `make logs` | Inspect service and logs |
| `make stop` / `make restart` | Manage the container |
| `make ui` | Run the local UI without Docker |
| `make port` / `make help` | Inspect port selection and commands |

The container is designed to bind locally, run as your user, use a read-only root filesystem and drop Linux capabilities. Project files persist after the container stops.

## Trust, safety and limitations

LangReplay is designed to make uncertainty visible.

- **Replay is re-execution, not video playback.** Live tools, model variability and changed data can alter results. A different tool response is reported separately from a changed call.
- **Use isolated non-production targets.** Targets declared as production are refused, but that is not a security sandbox. Review tool permissions and prevent real-world side effects.
- **Evidence remains sensitive.** Imported originals and candidates live in git-ignored `.langreplay/` JSON files. Report masking is not encryption or storage redaction. Restrict access, sanitize approved inputs, and apply appropriate retention and deletion policies.
- **Missing evidence is not success.** Answer-only targets cannot establish criteria that depend on recorded steps. A single replay is not a statistical guarantee.
- **Human approval matters.** Proposed criteria and judge outputs are reported separately from approved deterministic verification.
- **Keep credentials local.** Use environment variables and project-specific masking. Do not publish real trace values, credentials or sensitive report artifacts.

Read the [security policy](SECURITY.md) before connecting sensitive environments.

## Roadmap

The current release focuses on replay, structural comparisons, verification, local UI, Flow Studio discovery and observed execution, stdio MCP and optional repair orchestration.

Planned directions include controlled tool probes, deeper troubleshooting evidence, Flow Studio experiments, richer build history, additional UI workflows, HTTP MCP transport and source adapters. These are plans, not availability commitments.

[Full roadmap →](docs/roadmap.md)

## Documentation

| Guide | Start here for |
| :--- | :--- |
| [Concepts](docs/concepts.md) | System replay, structural alignment and evidence claims |
| [Case files](docs/case-file.md) | Criteria, anchors, approvals and proofs |
| [Adapters](docs/adapters.md) | Trace sources, target mappings and extensions |
| [Flow Studio](docs/flow-studio.md) | Architecture discovery, AI Architect and runtime overlays |
| [MCP](docs/mcp.md) | Coding-agent integration and permissions |
| [Repair](docs/repair.md) | SelfRepair and GitPilot workflow |
| [Roadmap](docs/roadmap.md) | Current limitations and planned development |
| [Contributing](CONTRIBUTING.md) | Development setup and contribution guidelines |
| [Security](SECURITY.md) | Responsible reporting and security considerations |

## Contributing

LangReplay is built around a small Python kernel and PyYAML. Contributions to replay adapters, deterministic checks, workflow discovery, privacy safeguards, documentation and tests are welcome.

```bash
python -m pip install -e ".[dev]"
ruff check src tests scripts
pytest
```

Alternatively, use `make install` and `make check`. Before proposing changes, read [CONTRIBUTING.md](CONTRIBUTING.md) and the [roadmap](docs/roadmap.md). Include a reproducible test or synthetic trace where possible; never attach private production conversations.

## Releases

See the [PyPI release runbook](docs/releasing.md) for release tags, automatic version stamping, TestPyPI and Trusted Publishing.

## License

LangReplay is licensed under the [Apache License 2.0](LICENSE).

---

<div align="center">

**Build AI agents you can understand, improve and verify.**

[Get started](#quickstart) · [Read the docs](#documentation) · [Explore the roadmap](docs/roadmap.md)

</div>

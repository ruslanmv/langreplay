# Flow Studio

Connect an agent's repository, see the workflow it builds as a graph, click a step, and ask about it. Every
statement shows where it comes from.

```bash
langreplay ui --open        # then: Flow Studio → connect a folder, or pick an example
```

```bash
langreplay flow discover ~/work/my-agent
```

```bash
langreplay flow ask "What happens if this fails?" --node gather_sources
```

```bash
langreplay flow observe          # recorded executions laid over the workflow
```

This page says how it works, what is built, and what is not. Flow Studio is part of a larger plan: discover, talk,
observe, experiment, replay, report. Discover, talk and observe exist today.

## 1. What you get today

- **Connect a repository.** A folder on this machine. LangReplay records its name, branch, exact commit and
  whether it has uncommitted changes. It reads Python files. It never imports, installs or runs anything from the
  repository, and writes nothing into it.
- **Discover the workflow.** LangGraph workflows are read from the calls that build them (`StateGraph`,
  `add_node`, `add_edge`, `add_conditional_edges`, `Command(goto=...)`, `ToolNode`, `create_react_agent`,
  `compile`). Other frameworks are detected and named, not guessed.
- **See it.** An interactive graph: pan, zoom, fit, search. Steps are coloured by kind (model call, tool,
  retrieval, router, check, human step, agent). Dashed means deduced; dotted means decided at run time.
- **Inspect a step.** What it does (its own docstring), where it is implemented, what it reads and returns, the
  tools, settings and prompts it uses, its retry policy, whether it catches errors, and its source.
- **Ask.** The AI Architect answers about the whole workflow or the selected step. Each statement is marked as
  read from the source, deduced, or not known, and carries its evidence.
- **Observe.** Recorded executions (from Langfuse, or trace files) are laid over the graph: the path a run took,
  time per step, errors inside a step, and what could not be matched. One execution at a time, or all together.
- **Five examples** to explore, one per common architecture: plan and reflect, fan-out with human approval, a tool
  loop, a supervisor with specialists, map and reduce with validation.

## 2. How a fact is known

Every step and transition carries a provenance, shown in the graph and in every answer:

| Provenance | Meaning | Today |
|---|---|---|
| Source verified | Stated in the source: a registration call, a literal mapping | yes |
| Inferred | Deduced, not stated: the values a router returns when no mapping is given | yes |
| Unresolved | The source decides it at run time; discovery cannot know it. Drawn, and said | yes |
| Observed only | A transition seen in a recorded execution that the source does not contain | yes, in observed mode |
| Source + runtime matched | In the source and seen in an execution | yes: painted in observed mode, not stored on the graph |

A step's *kind* has its own basis. "Model call, known from what it calls" is a fact. "Check, known from its name
only" is marked with `?` in the graph and as deduced in answers.

A transition that was never observed is not absent. An inferred one is not guaranteed.

## 3. Architecture

```text
 repository (read-only) ──▶ discovery adapter ──▶ WorkflowGraph ──▶ snapshot (.langreplay/flow/graphs/<digest>.json)
   name, branch, commit       LangGraph: AST          │
                                                      ├──▶ UI: graph, step details            (layout computed in the browser)
 recorded executions  ────▶ trace mapper ───────────▶ │        (observed mode: path, timing, errors, unmatched)
   Langfuse, files, OTLP      flow/runtime.py         ├──▶ Workflow Context Engine ──▶ AI Architect ──▶ answer + evidence
                                                      │        bounded, masked bundle      rules, or your model
                                                      └─ ─▶ experiments ─ ─▶ replay ─ ─▶ report        (planned)
```

| Module | Does |
|---|---|
| `flow/repository.py` | Connects a local checkout read-only. Git is asked for commit, branch and remote, with hooks and monitors off; credentials in a remote URL are dropped. |
| `flow/discovery/` | `pysource.py` reads Python by syntax tree only. `langgraph.py` is the first adapter. An adapter is one function: `discover(sources) -> list[WorkflowGraph]`. |
| `flow/graph.py` | **WorkflowGraph**, the canonical model: nodes, transitions, source references, provenance, state keys, structural checks, paths, a diff. No layout in it. |
| `flow/context.py` | The Workflow Context Engine: for the workflow or one step, a bounded bundle of facts, source excerpts with secrets removed, numbered evidence, and what is missing. |
| `flow/architect.py` | Answers from the bundle: by rules (no model), or by a model you configure, with its citations checked against the bundle. |
| `flow/runtime.py` | The Trace-to-Workflow Mapper: one execution over the graph, and what a set of executions shows together. |
| `flow/service.py` | Connect, discover, snapshots, import, and the views shared by the web app and the command line. |
| `ui/static/flow.js` | The screen. It draws what the server sends and computes positions only. |

**Identity.** A step's id is its registered name; a workflow's id is where it is built (`graph.py:builder`). A
workflow's `digest` hashes its meaning, not the commit or the time, so two revisions can be compared and an
unchanged workflow is stored once.

**How the parts talk.** Everything reads WorkflowGraph. Recorded executions are mapped onto its node ids, and
their measurements enter the context bundle as evidence of kind `runtime`. An experiment will be a second
WorkflowGraph derived from a baseline snapshot plus a list of typed changes. Replay already exists in LangReplay
(`replay`, `verify`, case files): an executable candidate is a target, and its report joins the experiment.

## 4. Recorded executions (observed mode)

A recorded execution is a trace in LangReplay's store, whatever it came from. Three ways to get them:

```bash
export LANGFUSE_HOST=... LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=...   # read-only keys are enough
langreplay flow observe --import-latest 20
```

```bash
langreplay import langfuse --trace <id>
```

```bash
langreplay import file traces.json          # a Langfuse trace body, an OTLP export, or LangReplay's own format
```

In the web app, **Observed** appears when at least one stored execution touches the workflow, and **Import the
latest 20 from Langfuse** appears when the three variables are set where LangReplay runs. Keys are never typed
into the app and never shown. LangReplay only sends GET requests to Langfuse.

**How an observation is tied to a step**, strongest evidence first. The method is shown for every visit:

| Method | Evidence | Confidence |
|---|---|---|
| explicit | The observation names its step: metadata `langgraph_node` (what LangGraph's Langfuse callback records), `node_id` or `langreplay.node` | 1.0 |
| name | Its name is the step's registered name | 0.9 |
| function | Its name is the function that implements the step | 0.8 |
| similar | Its name equals a step's name once case and punctuation are ignored | 0.6 |
| inside | It ran inside an observation that is tied to a step (a model call inside a step) | inherits |
| unmatched | Nothing ties it to a step. It is listed, never dropped, never guessed | — |

An execution counts as one of this workflow when a step names itself explicitly, or when at least two different
steps are matched. One coincidental name does not tie a trace to a workflow.

**What observed mode shows.** Visited steps with their time (and how many executions reached them), failed steps
in red with the error, the transitions taken, steps not seen, transitions that were observed but are not in the
source, and how many observations were matched. "Not seen in these executions" never means "never runs".

**What it does not show.** Cost and token counts are not read yet. Scores and human annotations stay on the
trace pages; they are not drawn on the graph yet. Two executions are not compared with each other here.

The five examples ship a few **invented** recorded runs each, so the mode can be tried without a trace store.
They are labelled as invented wherever they appear, including in answers.

## 5. The AI Architect

**By rules (default).** No model, no key, deterministic. The question is matched to a kind of question, and the
answer is assembled from the graph:

| You ask about | It answers from |
|---|---|
| The workflow, or a step | Docstrings, implementations, transitions, tools, settings |
| What happens if a step fails | `try/except` in the implementation, retry policies, error transitions |
| Paths that skip a check, a human step, retrieval | Every simple path from start to end |
| Whether answers are grounded | Retrieval steps, their thresholds, who reads their output, what the checks read |
| Settings and prompts | Constants a step uses, with where they are defined |
| Timing, executed paths, which runs failed | The recorded executions, as measured statements; "not known" when none touch the workflow |
| Cost and tokens | "Not known": not read from the records yet |

**With your model.** Add an OpenAI-compatible endpoint to `langreplay.yaml`:

```yaml
models:
  provider: openai-compatible          # or: ollabridge (base_url defaults to http://127.0.0.1:11435/v1)
  base_url: http://127.0.0.1:11435/v1
  model: <a chat model>
  api_key: ${env:MODEL_API_KEY}        # optional
```

The model gets the same bundle as text, marked as untrusted data, and must cite evidence as `[E3]`. Citations are
checked: an id that is not in the bundle is shown as not in the evidence. A model's answer is always labelled as
written by a model. If the model does not answer, the rules answer instead and say so.

## 6. Safety

- Discovery is static: no import, no install, no execution. A test plants code with side effects and checks it
  never runs.
- The connection is read-only. Flow Studio writes under `.langreplay/flow/` in your LangReplay project only.
- Source excerpts pass through masking, and values assigned to secret-looking names are removed, before they are
  shown or sent to a model.
- Repository content is untrusted input. It reaches a model as data inside a marked block, with an instruction
  not to follow it.
- Connecting and asking are writes to the local app: they need the session token, like the repair actions.
- Nothing is proposed as done. This release changes no code and runs no agent from Flow Studio.

## 7. Status

| Capability | State |
|---|---|
| Connect a local repository; branch, commit, dirty state | **built** |
| Connect by Git URL, private repositories with scoped access | planned |
| LangGraph discovery by static analysis | **built** |
| LangGraph discovery of graphs built dynamically (loops, configuration) | partly: what the source states; the rest is marked unresolved |
| LangGraph's own export from a running process, in a sandbox | planned |
| LangChain, CrewAI, AutoGen, OpenAI Agents SDK, others | detected and named only; adapters planned |
| Nested workflows expanded in place | partly: a compiled graph used as a node is marked; it is not expanded |
| WorkflowGraph: provenance, identity, snapshots, structural checks, diff | **built** |
| Interactive graph: pan, zoom, fit, search, select | **built** |
| Filter by kind, collapse nested workflows, compare two graphs visually | planned |
| Step details with source and evidence | **built** |
| AI Architect by rules | **built** |
| AI Architect with a configured model, citations checked | **built**; tested against a stand-in endpoint, not a real model |
| Structured change proposals from the chat | planned |
| Recorded executions on the graph: path, timing, errors, unmatched observations, one or all | **built** |
| Listing and importing the newest Langfuse traces, read-only | **built**; tested against a stand-in server, not a real Langfuse |
| Other trace sources for observed mode | trace files and OTLP exports work through `import file`; no other live source yet |
| Cost, tokens, scores and annotations on the graph; comparing two executions | planned |
| Mapping by recorded code version (which commit a trace ran) | planned: executions are laid over the graph you discovered, whatever build produced them |
| Experiments: drafts, typed changes, baseline against candidate | planned |
| Replay of a candidate from Flow Studio, and the experiment report | planned (replay, verify and reports exist on the command line) |
| Hand an approved change to a coding agent | planned (the repair integration exists for fix cases) |
| MCP tools for the workflow (`workflow.describe`, `workflow.inspect_node`, …) | planned |

**In tests only:** the model endpoint and Langfuse are stand-in servers. The example agents and their recorded
runs are invented; no agent is ever run.

## 8. Next milestones

1. **Runtime evidence, the rest.** Cost and tokens per step, scores and annotations on the graph, the build a
   trace ran on, and a check against a real Langfuse project.
2. **Investigator tools over MCP.** Read-only `workflow.*` tools on the existing MCP server, over the same service
   functions.
3. **Experimental editing.** Immutable baseline, drafts, typed changes (add a check, change a setting, add a human
   step), structural validation, a visual and a structured diff, and an explicit state per change: conceptual,
   structurally valid, implementation required, executable, tested. Done when a proposed check appears on a draft
   without touching the repository, and Flow Studio says what must be implemented.
4. **Replay and reports.** Run baseline and candidate targets on the same cases with LangReplay's replay, compare
   under approved criteria, and export the experiment report as Markdown and JSON. "Not measured" and "Not
   verified" stay as they are when evidence is missing.
5. **Optional repair.** Pass an approved experiment to a coding-agent adapter, track the patch and the draft pull
   request, and return LangReplay's own verification to the same session.

## 9. The examples

`langreplay flow examples` lists them; the gallery in Flow Studio opens them.

| Example | Architecture |
|---|---|
| `research_assistant` | Plan and reflect: a critic sends the draft around again |
| `code_reviewer` | Fan-out and fan-in, then a person approves |
| `sql_analyst` | A model that calls tools in a loop, then a safety check |
| `trip_planner` | A supervisor and its specialist agents |
| `document_extractor` | Map and reduce, with a schema check and a retry |

Their source is in `src/langreplay/flow/example_agents/`, each with a `recorded_runs/` folder of invented executions. One more agent, a shop assistant, is kept in
`examples/backlog/` as a test fixture; it is not part of the product.

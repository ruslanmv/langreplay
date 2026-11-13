"""The command line. Every command works on the project folder that holds `langreplay.yaml` (or `-C <folder>`).

Exit codes: 0 done; 1 `verify` found what `--fail-on` asked about; 2 the command could not run as written.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

from . import __version__
from .cases import approve, load_cases, propose, save_case
from .compare import compare
from .config import FILENAME, Config, ConfigError
from .fingerprint import build_of, describe
from .masking import Masker, clip
from .model import Trace
from .outcomes import outcome_of
from .replay import replay
from .report import render_diff, render_json, render_markdown, render_text
from .sources import StepRules, make_source, read_file
from .store import Store, safe_name
from .targets import Target
from .verify import _settings, exit_code, record, verify

TEMPLATE = """\
# LangReplay project file. Secrets stay in the environment: write ${env:NAME}, never the value.

# Where original traces come from. Files need no entry: `langreplay import file <path>`.
# source:
#   kind: langfuse            # reads LANGFUSE_HOST, LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY

# Builds of your agent to replay against. `environment` is required; production is refused.
targets:
  local:
    kind: http
    environment: local
    url: http://127.0.0.1:8000/chat
    # headers: {Authorization: "Bearer ${env:AGENT_TOKEN}"}
    # body: {message: "$input.message"}          # default: the original input as it was
    # response: {output: reply, trace_id: trace_id}
    # trace: {from: source, wait_s: 30}           # read the candidate's steps from the source by trace_id

# How a run ended. Without rules: an error or an empty output is `failed`, anything else `replied`.
# outcomes:
#   - when: {path: output.outcome, equals: escalated}
#     outcome: handed_off
#     reason: {path: output.reason}

# Correct step kinds by name, or drop framework plumbing.
# steps:
#   retrieval: ["^search_policies$"]
#   ignore: ["^Runnable"]

# Reports are masked by default. Add what identifies your customers.
# masking:
#   keys: [order_id]
#   domains: true

# diff:
#   ignore_keys: [timestamp, request_id]          # volatile fields in tool answers
"""


def _project(args: argparse.Namespace) -> tuple[Config, Store]:
    config = Config.find(Path(args.dir) if args.dir else None)
    return config, Store(config.store_dir)


def _masker(config: Config, args: argparse.Namespace) -> Masker:
    return Masker(config.section("masking"), enabled=not getattr(args, "reveal", False))


def _write(text: str, out: str | None) -> None:
    if out:
        Path(out).write_text(text, encoding="utf-8")
        print(f"written: {out}")
    else:
        sys.stdout.write(text)


# -- commands ------------------------------------------------------------------------------------------------------

def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.dir or ".").resolve()
    path = root / FILENAME
    if path.exists():
        raise ConfigError(f"{path} already exists")
    root.mkdir(parents=True, exist_ok=True)
    path.write_text(TEMPLATE, encoding="utf-8")
    Store(root / ".langreplay").ensure()
    print(f"written: {path}\nnext: import a trace (`langreplay import file <path>` or `langreplay import langfuse --trace <id>`)")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    config, store = _project(args)
    rules = StepRules(config.section("steps"))
    traces: list[Trace] = []
    if args.kind == "file":
        for name in args.paths:
            traces += read_file(Path(name))
    else:
        source = make_source({**config.section("source"), "kind": "langfuse"})
        traces = [source.fetch(trace_id) for trace_id in args.trace]
    outcome_rules = config.data.get("outcomes")
    for trace in traces:
        rules.apply(trace)
        store.save_trace(trace)
        print(f"imported {trace.id}: {len(trace.steps)} steps, {outcome_of(trace, outcome_rules).label()}")
    if not traces:
        print("nothing to import")
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    config, store = _project(args)
    m, rules = _masker(config, args), config.data.get("outcomes")
    by_trace = {c.trace: c for c in load_cases(config.cases_dir)}
    ids = store.trace_ids()
    for trace_id in ids:
        t = store.load_trace(trace_id)
        case = by_trace.get(trace_id)
        tag = f"{case.role}:{case.id}" if case else "no case"
        review = f" · {len(t.scores)} review{'s' if len(t.scores) != 1 else ''}" if t.scores else ""
        print(f"{trace_id:<36} {outcome_of(t, rules).label():<26} {len(t.steps):>3} steps{review} · {tag} · {clip(m.text(m.value(t.input)), 60)}")
    print(f"{len(ids)} trace{'s' if len(ids) != 1 else ''}; runs: {', '.join(store.run_ids()[-5:]) or 'none'}")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    config, store = _project(args)
    m = _masker(config, args)
    t = store.load_trace(args.trace)
    print(f"{t.id} · {outcome_of(t, config.data.get('outcomes')).label()} · source {t.source or 'unknown'}")
    print(f"input:  {clip(m.text(m.value(t.input)), 200)}")
    print(f"output: {clip(m.text(m.value(t.output)), 200)}")
    depth: dict[str, int] = {}
    for s in t.steps:
        depth[s.id] = depth.get(s.parent_id or "", -1) + 1
        mark = {"ok": " ", "error": "!", "open": "?"}[s.status]
        detail = ""
        if s.kind == "llm":
            detail = "asks " + ", ".join(r.tool for r in s.requests) if s.requests else clip(m.text(s.text or ""), 80)
        elif s.kind in ("tool", "retrieval"):
            detail = clip(m.text(m.value(s.input)), 60) + " -> " + clip(m.text(m.value(s.output)), 80)
        if s.error:
            detail += f"  [{clip(m.text(s.error), 80)}]"
        dur = f" {s.duration_s:g}s" if s.duration_s is not None else ""
        print(f" {mark} {'  ' * depth[s.id]}{s.kind:<9} {s.name}{dur}  {detail}".rstrip())
    for score in t.scores:
        print(f" review: {score.get('name')}={score.get('value')} {clip(m.text(score.get('comment') or ''), 120)}")
    return 0


def _selection(args: argparse.Namespace, config: Config, store: Store) -> list[Trace]:
    cases = load_cases(config.cases_dir)
    if args.trace:
        ids = [store.resolve(t) for t in args.trace]
    elif args.case:
        by_id = {c.id: c for c in cases}
        missing = [c for c in args.case if c not in by_id]
        if missing:
            raise ConfigError(f"no case {', '.join(missing)}")
        ids = [by_id[c].trace for c in args.case]
    elif args.all or not cases:
        ids = store.trace_ids()
    else:
        known = set(store.trace_ids())
        ids = [c.trace for c in cases if c.trace in known]
        skipped = [c.id for c in cases if c.trace not in known]
        if skipped:
            print(f"skipped (evidence not imported): {', '.join(skipped)}", file=sys.stderr)
    if not ids:
        raise ConfigError("nothing to replay: import a trace first")
    return [store.load_trace(i) for i in dict.fromkeys(ids)]


def cmd_replay(args: argparse.Namespace) -> int:
    config, store = _project(args)
    target = Target(config.target(args.target))
    labels = dict(item.split("=", 1) for item in args.label or [] if "=" in item)
    build = build_of(Path(args.repo) if args.repo else None, labels)
    source = None
    if (target.config.get("trace") or {}).get("from") == "source" or config.data.get("source"):
        try:
            source = make_source(config.section("source"))
        except ConfigError as exc:
            print(f"note: no trace source ({exc}); candidates will hold what the target returns", file=sys.stderr)
    originals = _selection(args, config, store)
    rules = config.data.get("outcomes")

    def done(original: Trace, candidate: Trace) -> None:
        print(f"  {original.id}: {outcome_of(original, rules).label()} -> {outcome_of(candidate, rules).label()}", flush=True)

    print(f"replaying {len(originals)} trace{'s' if len(originals) != 1 else ''} on {target.name} ({target.environment}) as {args.role} · {describe(build)}")
    run_id = replay(originals, target, store, role=args.role, build=build, rules=StepRules(config.section("steps")),
                    source=source, parallel=args.parallel, on_done=done)
    print(f"run {run_id} done. next: `langreplay verify`" + ("" if args.role == "candidate" else " after a candidate run"))
    return 0


def _trace_of(ref: str, config: Config, store: Store) -> str:
    case = next((c for c in load_cases(config.cases_dir) if c.id == ref), None)
    return case.trace if case else store.resolve(ref)


def cmd_diff(args: argparse.Namespace) -> int:
    config, store = _project(args)
    trace_id = _trace_of(args.ref, config, store)
    run_id = args.run or store.latest_run("candidate") or store.latest_run()
    if run_id is None:
        raise ConfigError("there is no run yet: `langreplay replay --target <name>`")
    candidate = store.load_candidate(run_id, trace_id)
    if candidate is None:
        raise ConfigError(f"run {run_id} did not replay {trace_id}")
    comp = compare(store.load_trace(trace_id), candidate, **_settings(config))
    if args.json:
        print(json.dumps(comp, ensure_ascii=False, indent=1, default=str))
    else:
        sys.stdout.write(render_diff(comp, _masker(config, args), all_rows=args.all))
    return 0


def cmd_case(args: argparse.Namespace) -> int:
    config, store = _project(args)
    if args.action == "list":
        for c in load_cases(config.cases_dir):
            print(f"{c.id:<36} {c.role:<6} {len(c.approved)} approved · {len(c.proposed)} proposed · trace {c.trace}")
        return 0
    if args.action == "new":
        trace = store.load_trace(args.trace)
        case_id = args.id or safe_name(trace.id)
        if any(c.id == case_id for c in load_cases(config.cases_dir)):
            raise ConfigError(f"case {case_id} already exists")
        case = propose(trace, outcome_of(trace, config.data.get("outcomes")), case_id=case_id, role=args.role, title=args.title or "")
        path = save_case(case, config.cases_dir)
        print(f"written: {path}")
        if args.role == "fix":
            print("a fix case starts without criteria: write what a correct run must do (see docs/case-file.md), then approve them")
        else:
            print(f"{len(case.criteria)} criteria proposed from what the original did; none is approved yet: "
                  f"`langreplay case approve {case_id} --by <name>`")
        return 0
    case = next((c for c in load_cases(config.cases_dir) if c.id == args.case_id), None)
    if case is None:
        raise ConfigError(f"no case {args.case_id}")
    done = approve(case, by=args.by, on=date.today().isoformat(), ids=args.criteria or None)
    save_case(case, config.cases_dir)
    print(f"approved by {args.by}: {', '.join(done) or 'nothing new'}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    config, store = _project(args)
    result = verify(config, store, run_id=args.run, baseline_run=args.baseline, case_ids=args.case or None)
    m = _masker(config, args)
    text = {"text": lambda: render_text(result, m), "md": lambda: render_markdown(result, m), "json": lambda: render_json(result)}[args.format]()
    _write(text, args.out)
    if args.record:
        for path in record(result):
            print(f"recorded: {path}", file=sys.stderr)
    return exit_code(result, args.fail_on)


def cmd_demo(args: argparse.Namespace) -> int:
    from . import demo

    folder = Path(args.dir) if args.dir else Path(tempfile.mkdtemp(prefix="langreplay-demo-"))
    config = demo.build(folder)
    store = Store(config.store_dir)
    originals = [store.load_trace(i) for i in store.trace_ids()]
    rules = StepRules(config.section("steps"))
    print(f"demo project: {folder}\nthree invented customer messages were answered by assistant v1 in \"production\"; a reviewer flagged one.\n")
    replay(originals, Target(config.target("v1")), store, role="baseline", build=build_of(None, {"agent": "v1"}), rules=rules)
    replay(originals, Target(config.target("v2")), store, role="candidate", build=build_of(None, {"agent": "v2"}), rules=rules)
    result = verify(config, store)
    m = Masker(config.section("masking"))
    sys.stdout.write(render_text(result, m))
    print("\nWhat changed on the failing conversation (`langreplay diff ebook-return-wrong-format`):\n")
    comp = compare(store.load_trace("demo-ebook-return"), store.load_candidate(result["run"]["id"], "demo-ebook-return"), **_settings(config))  # type: ignore[arg-type]
    sys.stdout.write(render_diff(comp, m))
    print(f"\nexplore it: langreplay -C \"{folder}\" list | show demo-ebook-return | diff delivery-time-answer | verify --format md")
    return exit_code(result)


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import main as serve

    return serve(Path(args.dir) if args.dir else None)


def cmd_flow(args: argparse.Namespace) -> int:
    from .flow import service as flow
    from .queries import Project

    project = Project.find(Path(args.dir) if args.dir else None)
    if args.action == "examples":
        for e in flow.EXAMPLES:
            print(f"{e['id']:<20} {e['pattern']:<34} {e['summary']}")
        print("\nlangreplay flow discover --example <id>")
        return 0
    if args.action == "observe":
        if args.import_latest:
            got = flow.import_recent(project, args.import_latest)
            print(f"imported {len(got['imported'])} traces from Langfuse" + (f"; {len(got['failed'])} failed" if got["failed"] else ""))
        if args.trace:
            m = flow.trace_view(project, args.workflow, args.trace)
            print(f"{m['trace']['id']} ({m['trace']['origin']}) · {m['coverage']['steps']} step visits · "
                  f"{m['coverage']['unmatched']} observations not matched")
            for v in m["visits"]:
                took = f"{v['duration_s']:.2f} s" if v["duration_s"] is not None else "no timing"
                problem = f"   {(v['inner_errors'] or [v['error']])[0]}" if v["status"] != "ok" else ""
                print(f"  {v['node']:<24} {took:>10}  matched by {v['method']}{problem}")
            for t in m["observed_only"]:
                print(f"  observed, not in the source: {t['source']} -> {t['target']}")
            for u in m["unmatched"]:
                print(f"  not matched: {u['name']} ({u['kind']})")
            return 0
        view = flow.runtime_view(project, args.workflow)
        if args.json:
            print(json.dumps(view, ensure_ascii=False, indent=1, default=str))
            return 0
        agg = view["aggregate"]
        print(f"{agg['executions']} recorded executions touch this workflow" + (f" ({view['note']})" if view["note"] else ""))
        for node_id, a in agg["nodes"].items():
            mean = f"{a['mean_s']:.2f} s" if a["mean_s"] is not None else "no timing"
            print(f"  {node_id:<24} in {a['executions']} executions · {a['visits']} visits · mean {mean}" + (f" · {a['errors']} with an error" if a["errors"] else ""))
        if agg["not_seen"]:
            print(f"  not seen in these executions: {', '.join(agg['not_seen'])}")
        for row in view["executions"]:
            print(f"  {row['id']:<20} {' > '.join(row['path'])[:90]}")
        if not agg["executions"]:
            print(view["source"]["note"])
        return 0
    if args.action == "discover":
        state = flow.connect(project, args.path, example=args.example) if (args.path or args.example) else flow.rediscover(project)
        if args.json:
            print(json.dumps(state, ensure_ascii=False, indent=1, default=str))
            return 0
        repo = state["repository"]
        print(f"repository: {repo['name']} · {repo['revision']}")
        for fw in state["frameworks"]:
            print(f"framework:  {fw['name']} ({fw['files']} files) · {'supported' if fw['supported'] else 'no adapter yet'}")
        for note in state["notes"]:
            print(f"note:       {note}")
        for graph in state["graphs"]:
            print(f"\nworkflow {graph['name']}  ({graph['id']})")
            names = {n["id"]: n["name"] for n in graph["nodes"]}
            for n in graph["nodes"]:
                if n["kind"] not in ("start", "end"):
                    where = f"{n['source']['path']}:{n['source']['line']}" if n.get("source") else "implementation not found"
                    print(f"  {n['name']:<24} {n['kind']:<10} {n['provenance']:<16} {where}")
            for e in graph["edges"]:
                label = f" [{e['label']}]" if e["label"] else ""
                mark = "" if e["provenance"] == "source_verified" else f"   ({e['provenance']})"
                print(f"  {names[e['source']]} -> {names[e['target']]}{label}{mark}")
        return 0
    answer = flow.ask(project, args.question, args.workflow, args.node, use_model=not args.rules)
    if args.json:
        print(json.dumps(answer, ensure_ascii=False, indent=1, default=str))
        return 0
    how = f"a model wrote this: {answer['model']}" if answer["mode"] == "model" else "assembled by rules, no model"
    print(f"About {answer['topic']} ({how})\n")
    if answer.get("note"):
        print(f"note: {answer['note']}\n")
    if answer.get("text"):
        print(answer["text"] + "\n")
    marks = {"fact": " ", "inference": "~", "not_known": "?", "measured": "="}
    for s in answer["statements"]:
        print(f" {marks.get(s['kind'], ' ')} {s['text']}" + (f"  [{', '.join(s['evidence'])}]" if s["evidence"] else ""))
    if answer["evidence"]:
        print("\nEvidence")
        for e in answer["evidence"]:
            print(f"  {e['id']}  {e['what']}" + (f"  — {e['ref']}" if e["ref"] else ""))
    if answer["mode"] == "model" and answer["citations"]["unverified"]:
        print(f"\nunverified citations: {', '.join(answer['citations']['unverified'])}")
    print("\n  (blank) read from the source   ~ deduced   = measured in recorded executions   ? not known")
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    from .ui.server import main as serve_ui

    return serve_ui(Path(args.dir) if args.dir else None, port=args.port, open_browser=args.open, verbose=args.verbose,
                    host=args.host, public_port=args.public_port)


# -- parser --------------------------------------------------------------------------------------------------------

def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="langreplay", description="Replay a real agent failure and see whether your fix actually worked.")
    p.add_argument("--version", action="version", version=f"langreplay {__version__}")
    p.add_argument("-C", dest="dir", metavar="DIR", help="the project folder (default: the nearest folder with langreplay.yaml)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="write a langreplay.yaml to start from").set_defaults(fn=cmd_init)

    imp = sub.add_parser("import", help="bring original traces into the local store")
    kinds = imp.add_subparsers(dest="kind", required=True)
    f = kinds.add_parser("file", help="a LangReplay, Langfuse or OTLP JSON file (.json or .jsonl)")
    f.add_argument("paths", nargs="+")
    lf = kinds.add_parser("langfuse", help="traces by id from Langfuse")
    lf.add_argument("--trace", nargs="+", required=True, metavar="ID")
    imp.set_defaults(fn=cmd_import)

    ls = sub.add_parser("list", help="the imported traces and how each ended")
    ls.add_argument("--reveal", action="store_true", help="show values unmasked")
    ls.set_defaults(fn=cmd_list)

    sh = sub.add_parser("show", help="one trace as steps")
    sh.add_argument("trace")
    sh.add_argument("--reveal", action="store_true")
    sh.set_defaults(fn=cmd_show)

    rp = sub.add_parser("replay", help="run originals against a target")
    rp.add_argument("--target", required=True)
    rp.add_argument("--trace", nargs="+", metavar="ID")
    rp.add_argument("--case", nargs="+", metavar="ID")
    rp.add_argument("--all", action="store_true", help="every imported trace (default: the traces that have a case)")
    rp.add_argument("--role", choices=["candidate", "baseline"], default="candidate",
                    help="baseline: the unfixed build, to show the failure reproduces")
    rp.add_argument("--repo", metavar="PATH", help="the agent's checkout, to record its commit")
    rp.add_argument("--label", action="append", metavar="KEY=VALUE", help="recorded with the build, e.g. model=...")
    rp.add_argument("--parallel", type=int, default=1)
    rp.set_defaults(fn=cmd_replay)

    df = sub.add_parser("diff", help="an original against its candidate, step by step")
    df.add_argument("ref", help="a case id or a trace id")
    df.add_argument("--run")
    df.add_argument("--all", action="store_true", help="also the steps that did not change")
    df.add_argument("--json", action="store_true")
    df.add_argument("--reveal", action="store_true")
    df.set_defaults(fn=cmd_diff)

    cs = sub.add_parser("case", help="case files: the criteria a fix must meet and the behaviour to protect")
    acts = cs.add_subparsers(dest="action", required=True)
    new = acts.add_parser("new", help="write a case for a trace")
    new.add_argument("trace")
    new.add_argument("--id")
    new.add_argument("--role", choices=["fix", "guard"], default="fix")
    new.add_argument("--title")
    ap = acts.add_parser("approve", help="approve criteria as a person")
    ap.add_argument("case_id")
    ap.add_argument("criteria", nargs="*", help="criterion ids (default: every proposed one)")
    ap.add_argument("--by", required=True, help="who approves")
    acts.add_parser("list", help="the cases")
    cs.set_defaults(fn=cmd_case)

    vf = sub.add_parser("verify", help="measure the latest run against the cases")
    vf.add_argument("--run")
    vf.add_argument("--baseline", metavar="RUN")
    vf.add_argument("--case", nargs="+", metavar="ID")
    vf.add_argument("--format", choices=["text", "md", "json"], default="text")
    vf.add_argument("--out", metavar="FILE")
    vf.add_argument("--fail-on", choices=["any", "criteria", "regression", "none"], default="any")
    vf.add_argument("--record", action="store_true", help="append what was measured to each case's proofs.yaml")
    vf.add_argument("--reveal", action="store_true")
    vf.set_defaults(fn=cmd_verify)

    dm = sub.add_parser("demo", help="an offline example: a buggy agent, a fix, a verified result")
    dm.set_defaults(fn=cmd_demo)

    mc = sub.add_parser("mcp", help="serve this project to MCP clients over stdio (read tools; write tools if enabled)")
    mc.set_defaults(fn=cmd_mcp)

    fl = sub.add_parser("flow", help="Flow Studio: discover an agent's workflow from its source and ask about it")
    facts = fl.add_subparsers(dest="action", required=True)
    fd = facts.add_parser("discover", help="connect a repository on this machine (read-only) and list its workflows")
    fd.add_argument("path", nargs="?", help="the repository; omitted: discover the connected one again")
    fd.add_argument("--example", metavar="ID", help="one of the built-in example agents (langreplay flow examples)")
    fd.add_argument("--json", action="store_true")
    fo = facts.add_parser("observe", help="recorded executions laid over the workflow: paths, timing, errors")
    fo.add_argument("--trace", help="one execution in detail")
    fo.add_argument("--workflow")
    fo.add_argument("--import-latest", type=int, metavar="N", help="first import the N newest traces from Langfuse")
    fo.add_argument("--json", action="store_true")
    facts.add_parser("examples", help="the built-in example agents, one per common architecture")
    fa = facts.add_parser("ask", help="a question about the workflow, answered with evidence")
    fa.add_argument("question")
    fa.add_argument("--node", help="ask about one step")
    fa.add_argument("--workflow", help="a workflow id, when the repository has several")
    fa.add_argument("--rules", action="store_true", help="answer by rules even when a model is configured")
    fa.add_argument("--json", action="store_true")
    fl.set_defaults(fn=cmd_flow)

    ui = sub.add_parser("ui", help="the local web app on 127.0.0.1 (read-only in this release)")
    ui.add_argument("--port", type=int, default=7340, help="default 7340; 0 picks a free port")
    ui.add_argument("--open", action="store_true", help="open it in your browser")
    ui.add_argument("--verbose", action="store_true", help="log every request to stderr")
    ui.add_argument("--host", default="127.0.0.1", help="the address to listen on; anything but 127.0.0.1 only inside the container image")
    ui.add_argument("--public-port", type=int, default=None, help="the port the browser uses when it differs (a container's published port)")
    ui.set_defaults(fn=cmd_ui)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except (ConfigError, LookupError) as exc:
        print(f"langreplay: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

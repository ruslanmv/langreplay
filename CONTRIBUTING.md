# Contributing

Thank you for looking. The project is small on purpose; these rules keep it that way.

## Set up

```bash
make install
```

```bash
make check
```

`make help` lists every task. Without make: `pip install -e ".[dev]"`, `ruff check src tests scripts`, `pytest`.

Python 3.10 or newer. The kernel uses the standard library and PyYAML; a new dependency needs a reason in the
pull request.

## What a change needs

- **A test that fails without it.** Tests read as statements about behaviour
  (`test_criteria_that_already_pass_on_the_original_prove_no_fix`).
- **No more than was measured.** A report line, a level or a count must come from something the code evaluated.
  If a value is unknown, say "not evaluated" or "not recorded"; never fill it in.
- **Invented data only.** Tests, examples and docs use made-up conversations, names and ids. Never commit a real
  trace, a real customer's text, a key, or an internal host name.
- **Masked by default.** Anything that prints evidence goes through `Masker`.
- **Safe by default.** Nothing may call a target that has not declared a non-production environment.

## Where things go

| You want to | Look at |
|---|---|
| Read another trace store | `src/langreplay/sources/` and [docs/adapters.md](docs/adapters.md) |
| Run against another kind of target | `src/langreplay/targets.py` |
| Add a check | `src/langreplay/checks.py` (the function, `CHECKS`, `REQUIRED`) and [docs/case-file.md](docs/case-file.md) |
| Change how steps are matched | `src/langreplay/align.py`; every rule has a test in `tests/test_align.py` |
| Change what a level means | `src/langreplay/claims.py`; discuss it in an issue first |
| Change a screen of the UI | the labels and counts in `src/langreplay/ui/views.py` (the browser computes nothing), the layout in `src/langreplay/ui/static/app.js`, a test in `tests/test_ui.py`; no build step, reload the page |
| Change how the container runs | `Makefile` (thin: one line per task), `scripts/container.sh` (start, stop, status), `scripts/free_port.py` (the port choice; tests in `tests/test_free_port.py`), `Dockerfile`, `compose.yaml` |
| Read another agent framework | a new adapter in `src/langreplay/flow/discovery/` (`discover(sources) -> list[WorkflowGraph]`, syntax tree only, never run the code), registered in `discovery/__init__.py`; tests in `tests/test_flow.py` |
| Add an MCP tool | the answer in `src/langreplay/queries.py` (masked), the tool in `src/langreplay/mcp_server.py`, a test in `tests/test_mcp.py`; a tool that writes is off by default |

## Pull requests

Keep them small and say what you checked. If your change alters a report, paste the before and after.

By contributing you agree that your contribution is licensed under the Apache License 2.0.

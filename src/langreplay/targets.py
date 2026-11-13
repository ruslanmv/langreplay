"""Targets: a running build of the agent that a case is replayed against.

A target answers one question: given the original input, what does this build do? Three kinds:

    targets:
      local:
        kind: http
        environment: local                      # required; a production target is refused
        url: http://127.0.0.1:8000/chat
        headers: {Authorization: "Bearer ${env:AGENT_TOKEN}"}
        body: {message: "$input.message", user: "$input.user_id"}    # default: "$input" (the whole input)
        response: {output: reply, trace_id: trace_id}                    # paths in the JSON answer
        trace: {from: source, wait_s: 30}       # read the candidate's steps from the trace source by `trace_id`
        timeout_s: 120

      script:
        kind: command
        environment: local
        command: ["python", "agent.py"]         # input as JSON on stdin; a JSON answer on stdout

      inproc:
        kind: python
        environment: local
        call: "my_agent.entry:run"              # run(input) -> output, or a dict with output / trace / trace_id

The answer may carry the candidate's own trace (`trace`, in any format `import file` reads), a `trace_id` to read
from the source, or only an output. With only an output the answer can be compared and checked; the steps cannot.
"""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .config import ConfigError, expand
from .jsonutil import resolve_path

_PRODUCTION = re.compile(r"(?<![a-z])(prod|prd|production|live)(?![a-z])", re.I)


@dataclass
class TargetResult:
    output: Any = None
    trace: Any = None            # the candidate's trace as the target returned it, undecoded
    trace_id: str | None = None
    error: str | None = None
    duration_s: float | None = None


def fill(template: Any, values: dict[str, Any]) -> Any:
    """A request body from a template: a string that is exactly `$name` or `$name.path` becomes that value; inside a
    longer string, `${name}` and `${name.path}` are written in as text."""
    def lookup(expr: str) -> tuple[bool, Any]:
        name, _, path = expr.partition(".")
        if name not in values:
            return False, None
        return resolve_path(values[name], path) if path else (True, values[name])

    if isinstance(template, dict):
        return {k: fill(v, values) for k, v in template.items()}
    if isinstance(template, list):
        return [fill(v, values) for v in template]
    if isinstance(template, str):
        whole = re.fullmatch(r"\$([A-Za-z_][\w.\[\]-]*)", template)
        if whole:
            found, value = lookup(whole.group(1))
            return value if found else None

        def sub(m: re.Match[str]) -> str:
            found, value = lookup(m.group(1))
            if not found or value is None:
                return ""
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

        return re.sub(r"\$\{(?!env:)([A-Za-z_][\w.\[\]-]*)\}", sub, template)
    return template


def _read_answer(body: Any, mapping: dict[str, Any]) -> TargetResult:
    """Pick the output, the trace and the trace id out of a target's JSON answer."""
    def pick(key: str, default_keys: tuple[str, ...]) -> Any:
        if key in mapping:
            found, value = resolve_path(body, str(mapping[key]))
            return value if found else None
        if isinstance(body, dict):
            return next((body[k] for k in default_keys if k in body), None)
        return None

    trace = pick("trace", ("trace",))
    trace_id = pick("trace_id", ("trace_id",))
    output = pick("output", ("output",))
    if output is None and "output" not in mapping and trace is None and trace_id is None:
        output = body  # an agent that answers with the reply itself
    return TargetResult(output=output, trace=trace, trace_id=str(trace_id) if trace_id else None)


class Target:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = expand(config)
        self.name = str(self.config.get("name") or "target")
        self.kind = str(self.config.get("kind") or "")
        self.environment = str(self.config.get("environment") or "")
        self.timeout_s = float(self.config.get("timeout_s") or 120)
        if not self.environment:
            raise ConfigError(f"target `{self.name}`: say which `environment` it is (local, develop, ...). "
                              "LangReplay replays real inputs and never runs them against production.")
        if _PRODUCTION.search(self.environment):
            raise ConfigError(f"target `{self.name}` is declared `{self.environment}`: replay against production is refused")
        if self.kind not in ("http", "command", "python"):
            raise ConfigError(f"target `{self.name}`: kind must be http, command or python")

    def run(self, original_input: Any, context: dict[str, Any] | None = None) -> TargetResult:
        values = {"input": original_input, **(context or {})}
        started = time.monotonic()
        try:
            result = getattr(self, f"_run_{self.kind}")(values)
        except Exception as exc:  # a target that breaks is a result, not a crash of the replay
            result = TargetResult(error=f"{type(exc).__name__}: {exc}")
        result.duration_s = round(time.monotonic() - started, 3)
        return result

    def _run_http(self, values: dict[str, Any]) -> TargetResult:
        body = fill(self.config.get("body", "$input"), values)
        headers = {"Content-Type": "application/json", "Accept": "application/json", **(self.config.get("headers") or {})}
        req = urllib.request.Request(str(self.config["url"]), data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     headers=headers, method=str(self.config.get("method") or "POST"))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310 (the user's own agent)
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            return TargetResult(error=f"HTTP {exc.code} from the target: {exc.read().decode('utf-8', 'replace')[:300]}")
        except urllib.error.URLError as exc:
            return TargetResult(error=f"the target cannot be reached: {exc.reason}")
        except TimeoutError:
            return TargetResult(error=f"the target did not answer within {self.timeout_s:g} s")
        try:
            answer = json.loads(raw)
        except ValueError:
            return TargetResult(output=raw)
        return _read_answer(answer, self.config.get("response") or {})

    def _run_command(self, values: dict[str, Any]) -> TargetResult:
        command = self.config.get("command")
        if not isinstance(command, list) or not command:
            raise ConfigError(f"target `{self.name}`: `command` must be a list, e.g. [\"python\", \"agent.py\"]")
        payload = json.dumps(fill(self.config.get("body", "$input"), values), ensure_ascii=False)
        try:
            proc = subprocess.run([str(c) for c in command], input=payload.encode("utf-8"), capture_output=True,
                                  timeout=self.timeout_s, cwd=self.config.get("cwd"), check=False)
        except subprocess.TimeoutExpired:
            return TargetResult(error=f"the command did not finish within {self.timeout_s:g} s")
        out = proc.stdout.decode("utf-8", "replace").strip()
        if proc.returncode != 0:
            return TargetResult(error=f"the command exited {proc.returncode}: {proc.stderr.decode('utf-8', 'replace').strip()[-300:]}")
        try:
            answer = json.loads(out)
        except ValueError:
            return TargetResult(output=out)
        return _read_answer(answer, self.config.get("response") or {})

    def _run_python(self, values: dict[str, Any]) -> TargetResult:
        module_name, _, attr = str(self.config.get("call") or "").partition(":")
        if not module_name or not attr:
            raise ConfigError(f"target `{self.name}`: `call` must be `module:function`")
        fn: Callable[..., Any] = getattr(importlib.import_module(module_name), attr)
        answer = fn(fill(self.config.get("body", "$input"), values), **(self.config.get("kwargs") or {}))
        if isinstance(answer, dict) and (self.config.get("response") or {"output", "trace", "trace_id"} & set(answer)):
            return _read_answer(answer, self.config.get("response") or {})
        return TargetResult(output=answer)

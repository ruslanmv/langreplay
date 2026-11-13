"""`langreplay ui`: the local web app, read-only in this release.

One process, the standard library only. It binds to 127.0.0.1, answers only requests whose Host is this machine
(a page on another site cannot read it through DNS rebinding), sends no CORS headers, and accepts only GET and HEAD.

Inside the container image (LANGREPLAY_CONTAINER=1) it may bind 0.0.0.0, because the container's port is published
on the host's 127.0.0.1 only; `public_port` is then the port the browser uses, and the Host and Origin checks accept
it. Outside the image, any address other than loopback is refused.
Every answer comes from views.py, which reads the kernel's already-masked answers.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import sys
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlsplit

from .. import __version__
from ..config import ConfigError
from ..flow import service as flow
from ..queries import Project
from ..repair.attempts import AttemptError
from . import repair_api, views

MAX_BODY = 64 * 1024
LOOPBACK = ("127.0.0.1", "localhost", "[::1]")

STATIC = Path(__file__).resolve().parent / "static"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
}
TYPES = {".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8", ".html": "text/html; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}

Route = tuple[re.Pattern[str], Callable[[Project, re.Match[str], dict[str, str]], Any]]
ROUTES: list[Route] = [
    (re.compile(r"/api/project"), lambda p, m, q: views.project_info(p)),
    (re.compile(r"/api/cases"), lambda p, m, q: views.cases_view(p)),
    (re.compile(r"/api/cases/([^/]+)"), lambda p, m, q: views.case_view(p, m.group(1), q.get("run") or None)),
    (re.compile(r"/api/runs"), lambda p, m, q: views.runs_view(p)),
    (re.compile(r"/api/runs/([^/]+)"), lambda p, m, q: views.run_view(p, m.group(1))),
    (re.compile(r"/api/traces/([^/]+)"), lambda p, m, q: views.trace_view(p, m.group(1))),
    (re.compile(r"/api/builds"), lambda p, m, q: views.builds_view(p)),
    (re.compile(r"/api/docs"), lambda p, m, q: views.docs_index()),
    (re.compile(r"/api/docs/search"), lambda p, m, q: views.docs_search(q.get("q", ""))),
    (re.compile(r"/api/docs/([a-z0-9-]+)"), lambda p, m, q: views.docs_page(m.group(1))),
    (re.compile(r"/api/flow"), lambda p, m, q: flow.state(p)),
    (re.compile(r"/api/flow/runtime"), lambda p, m, q: flow.runtime_view(p, q.get("graph"))),
    (re.compile(r"/api/flow/trace"), lambda p, m, q: flow.trace_view(p, q.get("graph"), q.get("trace", ""))),
    (re.compile(r"/api/flow/node"), lambda p, m, q: flow.node_view(p, q.get("graph"), q.get("node", ""))),
    (re.compile(r"/api/repairs"), lambda p, m, q: repair_api.list_for_case(p, q.get("case", ""))),
    (re.compile(r"/api/repairs/([^/]+)"), lambda p, m, q: repair_api.view(p, m.group(1))),
]

# The only writes: the repair actions of one case, and Flow Studio's connection (which writes under .langreplay/flow
# only, never into the connected repository). Each needs the session token (see Handler._write_allowed).
POST_ROUTES: list[tuple[re.Pattern[str], Callable[[Project, re.Match[str], dict[str, Any], str], Any]]] = [
    (re.compile(r"/api/flow/connect"), lambda p, m, b, who: flow.connect(p, b.get("path"), b.get("example") or None)),
    (re.compile(r"/api/flow/import"), lambda p, m, b, who: flow.import_recent(p, int(b.get("limit") or 20), b.get("name"))),
    (re.compile(r"/api/flow/rediscover"), lambda p, m, b, who: flow.rediscover(p)),
    (re.compile(r"/api/flow/disconnect"), lambda p, m, b, who: flow.disconnect(p)),
    (re.compile(r"/api/flow/ask"), lambda p, m, b, who: flow.ask(p, str(b.get("question") or ""), b.get("graph"), b.get("node"))),
    (re.compile(r"/api/repairs"), lambda p, m, b, who: repair_api.propose(p, str(b.get("case") or ""), who)),
    (re.compile(r"/api/repairs/([^/]+)/(refresh|approve|reject|verify|draft-pr|cancel|retry)"),
     lambda p, m, b, who: repair_api.act(p, m.group(1), m.group(2), b, who)),
]


class Handler(BaseHTTPRequestHandler):
    server_version = f"LangReplay/{__version__}"
    sys_version = ""
    root: Path | None = None
    port: int = 0
    ports: frozenset[int] = frozenset()      # the ports a browser may address: the bound one, and a published one
    verbose: bool = False
    token: str = ""

    # -- methods ---------------------------------------------------------------------------------------------------
    def do_GET(self) -> None:
        self._serve(head=False)

    def do_HEAD(self) -> None:
        self._serve(head=True)

    def _refuse_method(self) -> None:
        self._send(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "only GET, and POST for repair actions"}, extra={"Allow": "GET, HEAD, POST"})

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = _refuse_method  # type: ignore[assignment]

    def do_POST(self) -> None:
        if not self._host_allowed():
            self._send(HTTPStatus.FORBIDDEN, {"error": "this server answers only requests addressed to 127.0.0.1 or localhost"})
            return
        problem = self._write_allowed()
        if problem:
            self._send(HTTPStatus.FORBIDDEN, {"error": problem})
            return
        path = unquote(urlsplit(self.path).path)
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("the request is too large")
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}") if length else {}
            if not isinstance(body, dict):
                raise ValueError("the body must be a JSON object")
        except ValueError as exc:
            self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return
        for pattern, handler in POST_ROUTES:
            m = pattern.fullmatch(path)
            if not m:
                continue
            try:
                answer = handler(Project.find(self.root), m, body, views.actor(Project.find(self.root)))
            except LookupError as exc:
                self._send(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except (AttemptError, ValueError) as exc:
                self._send(HTTPStatus.CONFLICT, {"error": str(exc)})
            except ConfigError as exc:
                self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:
                traceback.print_exc(file=sys.stderr)
                self._send(HTTPStatus.BAD_GATEWAY, {"error": f"{type(exc).__name__}: {exc}"})
            else:
                self._send(HTTPStatus.OK, answer)
            return
        self._send(HTTPStatus.NOT_FOUND, {"error": f"no such address: {path}"})

    def _write_allowed(self) -> str | None:
        """A write needs the session token in a custom header. A page on another site cannot send that header
        without a CORS preflight, which this server never answers, and cannot read the token from /api/session."""
        origin = self.headers.get("Origin")
        if origin and origin.lower() not in {f"http://{host}" for host in self._addresses()}:
            return f"writes are accepted only from this app, not from {origin}"
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return "a write must be sent as application/json"
        if not secrets.compare_digest(self.headers.get("X-LangReplay-Token") or "", self.token):
            return "a write needs this session's token (the app sends it; reload the page)"
        return None

    def log_message(self, fmt: str, *args: Any) -> None:
        if self.verbose:
            sys.stderr.write("ui: " + (fmt % args) + "\n")

    # -- dispatch ----------------------------------------------------------------------------------------------------
    def _addresses(self) -> set[str]:
        return {f"{name}:{port}" for name in LOOPBACK for port in (self.ports or {self.port})}

    def _host_allowed(self) -> bool:
        return (self.headers.get("Host") or "").lower() in self._addresses()

    def _serve(self, head: bool) -> None:
        if not self._host_allowed():
            self._send(HTTPStatus.FORBIDDEN, {"error": "this server answers only requests addressed to 127.0.0.1 or localhost"}, head=head)
            return
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        if path == "/api/health":                          # for container health checks: no project read
            self._send(HTTPStatus.OK, {"status": "ok", "version": __version__}, head=head)
        elif path == "/api/session":
            self._send(HTTPStatus.OK, {"token": self.token, **repair_api.status(Project.find(self.root))}, head=head)
        elif path.startswith("/api/"):
            self._api(path, {k: v[-1] for k, v in parse_qs(parts.query).items()}, head)
        else:
            self._static(path, head)

    def _api(self, path: str, query: dict[str, str], head: bool) -> None:
        for pattern, handler in ROUTES:
            m = pattern.fullmatch(path)
            if not m:
                continue
            try:
                body = handler(Project.find(self.root), m, query)
            except LookupError as exc:
                self._send(HTTPStatus.NOT_FOUND, {"error": str(exc)}, head=head)
            except ConfigError as exc:
                self._send(HTTPStatus.BAD_REQUEST, {"error": str(exc)}, head=head)
            except Exception as exc:  # one bad request must not stop the server
                traceback.print_exc(file=sys.stderr)
                self._send(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}"}, head=head)
            else:
                self._send(HTTPStatus.OK, body, head=head)
            return
        self._send(HTTPStatus.NOT_FOUND, {"error": f"no such address: {path}"}, head=head)

    def _static(self, path: str, head: bool) -> None:
        name = "index.html" if path in ("/", "/index.html") else path[len("/static/"):] if path.startswith("/static/") else None
        allowed = {f.name for f in STATIC.iterdir() if f.is_file()} if STATIC.is_dir() else set()
        if name is None or name not in allowed:           # a flat whitelist: no path ever reaches the file system
            self._send(HTTPStatus.NOT_FOUND, {"error": f"no such address: {path}"}, head=head)
            return
        data = (STATIC / name).read_bytes()
        ctype = TYPES.get(Path(name).suffix) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        self._raw(HTTPStatus.OK, data, ctype, head=head, cache="no-cache")

    # -- responses -----------------------------------------------------------------------------------------------------
    def _send(self, status: HTTPStatus, body: Any, head: bool = False, extra: dict[str, str] | None = None) -> None:
        data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self._raw(status, data, "application/json; charset=utf-8", head=head, cache="no-store", extra=extra)

    def _raw(self, status: HTTPStatus, data: bytes, ctype: str, head: bool, cache: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        for key, value in {**SECURITY_HEADERS, **(extra or {})}.items():
            self.send_header(key, value)
        self.end_headers()
        if not head:
            self.wfile.write(data)


def make_server(root: Path | None, port: int = 7340, verbose: bool = False, host: str = "127.0.0.1",
                public_port: int | None = None) -> ThreadingHTTPServer:
    if host not in ("127.0.0.1", "localhost") and os.environ.get("LANGREPLAY_CONTAINER") != "1":
        raise ConfigError(f"the UI listens on 127.0.0.1 only; --host {host} is for the container image, "
                          "whose port is published on the host's 127.0.0.1 (see `make start`)")
    handler = type("BoundHandler", (Handler,), {"root": root, "verbose": verbose, "token": secrets.token_urlsafe(24)})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    handler.port = server.server_address[1]
    handler.ports = frozenset({handler.port, *([public_port] if public_port else [])})
    return server


def main(root: Path | None, port: int = 7340, open_browser: bool = False, verbose: bool = False, host: str = "127.0.0.1",
         public_port: int | None = None) -> int:
    try:
        server = make_server(root, port, verbose, host, public_port)
    except OSError as exc:
        raise ConfigError(f"port {port} cannot be used ({exc.strerror or exc}); choose another with --port") from exc
    url = f"http://127.0.0.1:{public_port or server.server_address[1]}/"
    project = Project.find(root)
    where = "" if host in ("127.0.0.1", "localhost") else f"; listening on {host}:{server.server_address[1]} in the container"
    print(f"LangReplay {__version__} · {project.config.root}\nUI: {url}  (read-only{where}; Ctrl+C stops it)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
    finally:
        server.server_close()
    return 0

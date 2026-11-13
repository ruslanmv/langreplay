#!/usr/bin/env bash
# LangReplay's web app in a container on a free port. Called by the Makefile:
#
#   make start      build the image, pick a free port, create the demo project if needed, start, wait until healthy
#   make stop       stop and remove the container (the image and your project files stay)
#   make restart    stop, then start on the same port when it is still free
#   make status     the container, its port and its health
#   make logs       follow the container's log
#
# Settings come from the environment (the Makefile passes them): PORT (the port to try first, default 7340),
# PROJECT (the folder with langreplay.yaml, default .run/demo), COMPOSE (default "docker compose"), PYTHON.
# The chosen values are kept in .run/langreplay.env, which docker compose reads with --env-file. A later start
# reuses them: the same project, and the same port while it is free. PORT_FROM_CLI=1 makes PORT win over the
# remembered port.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
ROOT=$(pwd)
RUN_DIR="$ROOT/.run"
STATE="$RUN_DIR/langreplay.env"
DEMO="$RUN_DIR/demo"
SERVICE=ui
PORT=${PORT:-7340}
PROJECT=${PROJECT:-}
COMPOSE=${COMPOSE:-docker compose}
PYTHON=${PYTHON:-python3}
IMAGE=${IMAGE:-langreplay:dev}
WAIT_S=${WAIT_S:-60}

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }
state_get() { [ -f "$STATE" ] && sed -n "s/^$1=//p" "$STATE" | tail -n 1 || true; }
# --progress quiet: no per-step progress lines; errors and `ps`/`logs` output still show.
compose() { $COMPOSE --progress quiet --project-directory "$ROOT" -f "$ROOT/compose.yaml" --env-file "$STATE" "$@"; }

need_docker() {
  command -v docker >/dev/null 2>&1 || die "docker is not installed (https://docs.docker.com/engine/install/)"
  docker info >/dev/null 2>&1 || die "Docker is not running. Start it (WSL: sudo service docker start) and try again."
  $COMPOSE version >/dev/null 2>&1 || die "'$COMPOSE' does not work: Docker Compose v2 is needed (docker compose version)"
}

git_user() {   # the name approvals are written with: the project's git user, else the global one
  { git -C "$1" config user.name 2>/dev/null || git config user.name 2>/dev/null || true; } | tr -d '"$\\#`'
}

write_state() {   # port project
  mkdir -p "$RUN_DIR"
  cat >"$STATE" <<EOF
# Written by \`make start\`; read by docker compose (--env-file) and by make status | stop | restart.
LANGREPLAY_PORT=$1
LANGREPLAY_PROJECT=$2
LANGREPLAY_PROJECT_NAME=$(basename "$2")
LANGREPLAY_USER=$(git_user "$2")
LANGREPLAY_IMAGE=$IMAGE
LANGREPLAY_UID=$(id -u)
LANGREPLAY_GID=$(id -g)
EOF
}

running_id() { [ -f "$STATE" ] && compose ps -q --status running "$SERVICE" 2>/dev/null || true; }

absolute() {   # a path, made absolute against the repository root
  case "$1" in
    /*) printf '%s' "$1" ;;
    ~*) printf '%s' "${1/#\~/$HOME}" ;;
    *) printf '%s' "$ROOT/$1" ;;
  esac
}

healthy() {   # port
  "$PYTHON" - "$1" <<'EOF'
import sys, urllib.request
try:
    urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/api/health", timeout=3).read()
except Exception:
    sys.exit(1)
EOF
}

url_note() {   # port
  say "LangReplay UI: http://127.0.0.1:$1/"
  if grep -qi microsoft /proc/version 2>/dev/null; then
    say "  (WSL: the same address opens in your Windows browser)"
  fi
}

cmd_start() {
  need_docker
  local project port prefer current
  project=$(absolute "${PROJECT:-$(state_get LANGREPLAY_PROJECT)}")
  [ "$project" = "$ROOT/" ] && project=$DEMO   # neither given nor remembered: the demo
  [ -f "$STATE" ] || write_state "$PORT" "$project"
  if [ -n "$(running_id)" ]; then
    current=$(state_get LANGREPLAY_PROJECT)
    if [ "$current" = "$project" ]; then
      say "already running (project: $project)"
      url_note "$(state_get LANGREPLAY_PORT)"
      return 0
    fi
    say "running on another project ($current): restarting on $project"
    compose down --remove-orphans >/dev/null
  fi

  prefer=$(state_get LANGREPLAY_PORT)          # the last port, so the address stays the same between starts
  [ "${PORT_FROM_CLI:-}" = 1 ] && prefer=$PORT  # an explicit PORT=... on the command line wins
  port=$("$PYTHON" "$ROOT/scripts/free_port.py" --prefer "${prefer:-$PORT}") || die "no free port found; set PORT=..."
  [ "$port" = "${prefer:-$PORT}" ] || say "port ${prefer:-$PORT} is taken: using $port"
  write_state "$port" "$project"

  say "building the image ($IMAGE)…"
  compose build "$SERVICE"

  if [ ! -f "$project/langreplay.yaml" ]; then
    if [ "$project" = "$DEMO" ]; then
      say "creating the demo project in .run/demo…"
      mkdir -p "$project"
      compose run --rm --no-deps -T "$SERVICE" -C /work demo >/dev/null
    else
      die "$project has no langreplay.yaml: run 'langreplay -C $project init', or start without PROJECT= for the demo"
    fi
  fi

  compose up -d --remove-orphans "$SERVICE" >/dev/null
  say "waiting for http://127.0.0.1:$port/api/health …"
  for _ in $(seq 1 "$WAIT_S"); do
    if healthy "$port"; then
      say "started (project: $project)"
      url_note "$port"
      return 0
    fi
    sleep 1
  done
  compose logs --tail=40 "$SERVICE" >&2 || true
  die "the app did not answer on port $port within ${WAIT_S}s (log above); make stop cleans up"
}

cmd_stop() {
  if [ ! -f "$STATE" ]; then say "not started (no .run/langreplay.env)"; return 0; fi
  command -v docker >/dev/null 2>&1 || die "docker is not installed"
  compose down --remove-orphans
  say "stopped"
}

cmd_status() {
  if [ ! -f "$STATE" ]; then say "not started"; return 0; fi
  need_docker
  local port
  port=$(state_get LANGREPLAY_PORT)
  compose ps "$SERVICE"
  if [ -n "$(running_id)" ] && healthy "$port"; then
    say "healthy · project: $(state_get LANGREPLAY_PROJECT)"
    url_note "$port"
  elif [ -n "$(running_id)" ]; then
    say "running, but http://127.0.0.1:$port/api/health does not answer yet (make logs)"
  else
    say "stopped (last port: $port)"
  fi
}

cmd_logs() {
  [ -f "$STATE" ] || die "not started"
  compose logs -f --tail=100 "$SERVICE"
}

case "${1:-}" in
  start) cmd_start ;;
  stop) cmd_stop ;;
  restart) cmd_stop; cmd_start ;;
  status) cmd_status ;;
  logs) cmd_logs ;;
  *) die "usage: $0 start|stop|restart|status|logs" ;;
esac

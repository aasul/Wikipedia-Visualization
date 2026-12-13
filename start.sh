#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

if [[ ! -x backend/.venv/bin/python || ! -x frontend/node_modules/.bin/vite ]]; then
    printf '%s\n' 'Install backend and frontend dependencies as described in README.md.' >&2
    exit 1
fi

backend_pid=
frontend_pid=
cleanup() {
    for pid in "$frontend_pid" "$backend_pid"; do
        if [[ -n "$pid" ]]; then
            kill "$pid" 2>/dev/null || true
        fi
    done
    wait 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

backend/.venv/bin/python -m uvicorn --app-dir backend main:app --host 127.0.0.1 --port 8000 &
backend_pid=$!
(cd frontend && exec ./node_modules/.bin/vite) &
frontend_pid=$!
wait -n "$backend_pid" "$frontend_pid"

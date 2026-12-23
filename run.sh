#!/bin/sh
# Install what is missing, build the frontend, and serve everything on one port.
set -e
cd "$(dirname "$0")"

[ -d .venv ] || uv venv --python 3.12 .venv
uv pip install -q --python .venv/bin/python -r backend/requirements.txt
(cd frontend && { [ -d node_modules ] || npm install; } && npm run build)

echo "Fernlight: http://localhost:${PORT:-8000}"
exec .venv/bin/python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port "${PORT:-8000}"

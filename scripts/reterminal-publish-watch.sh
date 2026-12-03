#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${RETERMINAL_REPO_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"
PYTHON_DIR="$REPO_ROOT/python"
if [[ -z "${UV_BIN:-}" ]]; then
  UV_BIN="$(command -v uv || true)"
  if [[ -z "$UV_BIN" ]]; then
    echo "uv not found. Set UV_BIN or install uv." >&2
    exit 127
  fi
fi
DEFAULT_FEED="$PYTHON_DIR/examples/kitchen-display.json"
if [[ -f "$PYTHON_DIR/examples/kitchen-display.local.json" ]]; then
  DEFAULT_FEED="$PYTHON_DIR/examples/kitchen-display.local.json"
fi
FEED="${RETERMINAL_FEED:-$DEFAULT_FEED}"

cd "$PYTHON_DIR"

# A launchd publisher may need a runtime with macOS LAN permission. Keep its
# environment independent of CLI upgrades; an explicit uv setting takes priority.
if [[ -z "${UV_PROJECT_ENVIRONMENT:-}" && -x "$PYTHON_DIR/.venv-publisher/bin/python" ]]; then
  export UV_PROJECT_ENVIRONMENT="$PYTHON_DIR/.venv-publisher"
fi

exec "$UV_BIN" run reterminal publish \
  --feed "$FEED" \
  --watch \
  --live \
  "$@"

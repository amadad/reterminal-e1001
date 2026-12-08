#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="${RETERMINAL_REPO_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)}"
MADAD_MCP_DIR="${MADAD_MCP_DIR:-$HOME/projects/herald/madad-mcp}"
export RETERMINAL_REPO_ROOT="$REPO_ROOT"
UV_BIN="${UV_BIN:-$(command -v uv)}"

env -u VIRTUAL_ENV "$UV_BIN" --directory "$REPO_ROOT/python" run reterminal calendar-export \
  --destination "${RETERMINAL_CALENDAR_OUTPUT:-$REPO_ROOT/artifacts/local/family-calendar.json}" \
  --config-dir "${RETERMINAL_CALENDAR_CONFIG_DIR:-$HOME/.config/gws}" \
  --calendar "${RETERMINAL_CALENDAR_NAME:-Family}" \
  --timezone "${RETERMINAL_TIMEZONE:-America/New_York}" \
  --gws "${GWS_BIN:-gws}" "$@"

# Once the family opts in by building the Clubhouse, refresh its private projection.
clubhouse="$REPO_ROOT/artifacts/local/clubhouse-web"
if [[ $# -eq 0 && -d "$MADAD_MCP_DIR" && -f "$clubhouse/index.html" ]]; then
  env -u VIRTUAL_ENV "$UV_BIN" --directory "$MADAD_MCP_DIR" run --locked python build_clubhouse.py --ensure-server \
    --output "$clubhouse" --calendar "${RETERMINAL_CALENDAR_OUTPUT:-$REPO_ROOT/artifacts/local/family-calendar.json}" || \
    echo "Clubhouse refresh failed; previous edition retained." >&2
fi

# The calendar is durable before optional discovery runs. Refresh only editions
# whose live manifest consumes the Madad comparison in this output directory.
output="$REPO_ROOT/artifacts/local/madad-mcp"
active="${RETERMINAL_FEED:-$REPO_ROOT/python/examples/kitchen-display.local.json}"
if [[ $# -eq 0 && -d "$MADAD_MCP_DIR" && -f "$active" && -f "$output/feed.json" ]]; then
  env -u VIRTUAL_ENV "$UV_BIN" --directory "$MADAD_MCP_DIR" run --locked python preview.py \
    --if-due "$active" --output "$output" --return-minutes 20 \
    --calendar "${RETERMINAL_CALENDAR_OUTPUT:-$REPO_ROOT/artifacts/local/family-calendar.json}"
fi

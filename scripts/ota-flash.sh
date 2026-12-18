#!/usr/bin/env bash
# One-command Wi-Fi OTA flasher for the reTerminal E1001.
# Uses Apple's /usr/bin/python3 for espota.py to avoid macOS Local Network
# blocks on uv-managed Python runtimes, and auto-discovers the panel's IP
# from the local publisher's /health endpoint when no IP is passed.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
LOCAL_INI="$REPO_ROOT/firmware/platformio.local.ini"
PUBLISHER_URL="${RETERMINAL_PUBLISHER_URL:-http://127.0.0.1:8765}"
ESPOTA="${ESPOTA_PY:-$HOME/.platformio/packages/framework-arduinoespressif32/tools/espota.py}"
PYTHON_BIN="${OTA_PYTHON:-/usr/bin/python3}"

if [[ ! -f "$LOCAL_INI" ]]; then
  echo "Missing $LOCAL_INI. Copy firmware/platformio.local.example.ini first." >&2
  exit 1
fi

AUTH="$(sed -n 's/.*--auth=//p' "$LOCAL_INI" | head -n1 | tr -d '[:space:]')"
if [[ -z "$AUTH" ]]; then
  echo "No --auth= password found under [env:ota] in $LOCAL_INI." >&2
  exit 1
fi

DEVICE_IP="${1:-}"
if [[ -z "$DEVICE_IP" ]]; then
  DEVICE_IP="$(curl -fsS --max-time 3 "$PUBLISHER_URL/health" 2>/dev/null \
    | "$PYTHON_BIN" -c 'import json,sys; d=json.load(sys.stdin); r=d.get("last_receipt") or {}; p=d.get("last_poll") or {}; print(r.get("peer") or p.get("peer") or "")' || true)"
fi
if [[ -z "$DEVICE_IP" ]]; then
  echo "Usage: $0 <device-ip>  (could not infer IP from $PUBLISHER_URL/health)" >&2
  exit 1
fi

echo "Building OTA firmware..."
pio run -d "$REPO_ROOT/firmware" -e ota

# The inferred address can be a stale DHCP lease. Upload only to a host whose
# /status is the reTerminal diagnostic API, not to any host that answers HTTP.
if ! curl -fsS --max-time 3 "http://$DEVICE_IP/status" 2>/dev/null \
    | "$PYTHON_BIN" -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if "firmware_version" in d and "page_slots" in d else 1)' 2>/dev/null; then
  echo "No reTerminal diagnostic API at http://$DEVICE_IP/status." >&2
  echo "Hold the right button on the reTerminal for 3 seconds until it beeps, then re-run:" >&2
  echo "  $0 $DEVICE_IP" >&2
  exit 1
fi

echo "Uploading firmware over Wi-Fi OTA to $DEVICE_IP..."
# No -d: espota's debug output logs every option, including the OTA password.
"$PYTHON_BIN" "$ESPOTA" \
  -i "$DEVICE_IP" -p 3232 \
  -a "$AUTH" \
  -f "$REPO_ROOT/firmware/.pio/build/ota/firmware.bin" \
  -r

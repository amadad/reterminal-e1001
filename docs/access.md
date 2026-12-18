# Accessing the reTerminal from coding agents

Public-safe operational notes for Claude Code, pi, and other headless coding agents working from this repo.

## Mental model

There are two separate access paths:

1. **HTTP over Wi-Fi** — two explicit directions.
   - Normal operation: the sleeping device wakes and pulls bitmaps from the host publisher.
   - Diagnostic window: the host may read `/status`/`/eventlog`/`/snapshot` or use `/imageraw`, `/page`, and `/sleep`.
2. **USB serial** — diagnostics and firmware maintenance.
   - Used for boot logs, bootloader interrogation, serial monitor, and PlatformIO flashing.
   - It is **not** a slot upload/status API. If Wi-Fi discovery fails, USB can prove the device is alive, but slot operations still require HTTP reachability.

## Repository paths

From repo root (`reterminal-e1001/`):

| Area | Path | Tooling |
|---|---|---|
| Python control plane | `python/` | `uv run reterminal ...` |
| Python package import root | `python/reterminal/` | import as `reterminal` when `python/` is the project root |
| Firmware | `firmware/` | `pio run ...` / `pio device monitor ...` |
| Firmware local config | `firmware/platformio.local.ini` | gitignored; may contain local Wi-Fi/OTA values |
| Local feed override | `python/examples/kitchen-display.local.json` | gitignored; keep private content paths here |
| Launchd template | `scripts/sh.reterminal.publish.example.plist` | public template; copy/edit outside git for local use |

Do **not** run `uv run reterminal ...` from repo root without telling `uv` where the Python project lives. Either `cd python` first or use `uv --directory python`.

## Python / uv commands

Preferred from repo root:

```bash
env -u VIRTUAL_ENV uv --directory python run reterminal config --output json
env -u VIRTUAL_ENV uv --directory python run reterminal discover --output json
env -u VIRTUAL_ENV uv --directory python run reterminal doctor --output json
```

Preferred from `python/`:

```bash
env -u VIRTUAL_ENV uv run reterminal config --output json
env -u VIRTUAL_ENV uv run reterminal discover --output json
env -u VIRTUAL_ENV uv run reterminal doctor --output json
```

If you see a warning like:

```text
VIRTUAL_ENV=... does not match the project environment path `.venv` and will be ignored
```

it means the shell inherited an unrelated virtualenv. It is usually harmless, but prefixing commands with `env -u VIRTUAL_ENV` avoids the warning and prevents agents from chasing the wrong Python path.

Discovery JSON is a list of reachable targets. To export the first discovered host:

```bash
export RETERMINAL_HOST=$(
  env -u VIRTUAL_ENV uv --directory python run reterminal discover --output json \
    | jq -r '.[0].target // empty'
)
```

If this is empty, do not guess an old DHCP lease. Use USB serial logs to diagnose Wi-Fi, then rediscover.

## HTTP device access

The firmware is a **deep-sleep HTTP client**, not a server. In normal
operation it has no listening port — `reterminal discover` will return empty
99% of the time. To inspect or flash live, you need to bring up diagnostic
mode first:

**Long-press the right button on the device for 3 seconds.** The firmware
brings up its HTTP server, mDNS, and OTA for 10 minutes, then auto-returns to
deep sleep. During that window:

```bash
env -u VIRTUAL_ENV uv --directory python run reterminal discover
env -u VIRTUAL_ENV uv --directory python run reterminal status --host "$RETERMINAL_HOST" --output json
curl http://$RETERMINAL_HOST/eventlog | jq
curl http://$RETERMINAL_HOST/snapshot?page=0 --output /tmp/slot-0.raw
```

On some macOS networks, Python `requests` reports `No route to host` while
`curl` works against the same device. Prefer the CLI/`curl` path over ad hoc
Python `requests` snippets.

For OTA flashing, plug the device into USB *or* trigger diagnostic mode, then
`pio run -e ota -t upload` or the one-command `scripts/ota-flash.sh [device-ip]`
(it finds the address from the publisher's `/health` and checks `/status`
before it uploads). macOS firewall can block espota's UDP reply
(reports "Host Not Found"); briefly disable it.

### The publisher's content server

The publisher (`reterminal publish --watch --live`) runs an HTTP server on
**port 8765** that the device polls on every wake:

```
GET /content-hash       → JSON {"hashes": {"slot-0": "<sha256>", ...}}
GET /content/slot-N     → 48000-byte raw 1-bit bitmap
GET /health             → source/render state and device delivery receipts
POST /receipt           → firmware-reported persisted hashes and refresh evidence
```

The current Mac runs `/Library/LaunchDaemons/sh.reterminal.publish.plist`
as the operator's user. Inspect it with `launchctl print system/sh.reterminal.publish`;
restart it with `sudo launchctl kickstart -k system/sh.reterminal.publish`.
The calendar exporter is the separate system job `sh.reterminal.family-calendar`,
scheduled every 1200 seconds. Older per-user plists are archived; do not start
a duplicate publisher from them. The device picks up rendered content changes within one
wake cycle (~30 min default). The content protocol is plain unauthenticated
HTTP; run it only on a trusted LAN and enforce isolation with the router/VLAN or
host firewall rather than treating the Python process as a security boundary.

The receipt-capable host must be activated before new firmware; verify the
hash-bound `/content/slot-N?hash=<digest>` route before flashing. Old running
publishers return 404 for `/health`. See [delivery.md](delivery.md) for the
doctor command and evidence limits. The new long-hold firmware pulls fresh
content before opening diagnostics; previous installed builds may only open
the API. Navigation preserves the poll deadline only after the new flash.

Verify the server from both sides of the host network stack:

```bash
curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8765/health
curl --noproxy '*' -fsS --max-time 3 http://<macbook-lan-ip>:8765/health
```

When only loopback answers, check the listener and test the same publisher on
the LAN address using the exact Python executable launchd runs. A TCP connect
can succeed while HTTP times out. The same Mac can allow one Python executable
to receive LAN traffic and deny another even when Application Firewall is off.
Use `/health` for host probes so they do not replace the recorded device poll.
After a Python upgrade, check a real device receipt.

For a dedicated LAN-tested runtime, create a locked virtual environment with
`UV_PROJECT_ENVIRONMENT="$PWD/python/.venv-publisher" uv --directory python sync --locked --python /path/to/python`
from the repository root and restart the publisher. The launch wrapper picks
that environment while CLI tools continue to use the project's normal environment.

If Application Firewall explicitly blocks the listener, allow the exact
`Python.app`, then restart the publisher:

```bash
/usr/libexec/ApplicationFirewall/socketfilterfw --add /path/to/Python.app
/usr/libexec/ApplicationFirewall/socketfilterfw --unblockapp /path/to/Python.app
sudo launchctl kickstart -k system/sh.reterminal.publish
```

On Kunst on 2026-05-21, the blocked runtime was:

```text
/usr/local/Cellar/python@3.13/3.13.13_1/Frameworks/Python.framework/Versions/3.13/Resources/Python.app
```

## USB serial access on macOS

Use callout devices (`/dev/cu.*`) for connecting from tools. The matching `/dev/tty.*` devices may also exist, but `/dev/cu.*` is the normal macOS path for PlatformIO/serial monitor.

Discover current USB serial devices:

```bash
pio device list
ls -l /dev/cu.usb* /dev/tty.usb* 2>/dev/null || true
lsof /dev/cu.usbserial-* /dev/cu.usbmodem* 2>/dev/null || true
```

Common ESP32 USB-serial devices appear as `/dev/cu.usbserial-*` or `/dev/cu.usbmodem*`. The suffix changes with cable, hub, and boot mode. Do not hardcode a serial path in docs or scripts; re-run `pio device list` each session.

This board exposes **two USB-CDC bridges**; only one is wired to firmware serial:

| Path pattern | VID:PID | Chip | Carries `Serial1`? | Use for |
|---|---|---|---|---|
| `/dev/cu.usbserial-*` | `1A86:7523` | CH340 | yes | flashing, `pio device monitor`, debugging |
| `/dev/cu.usbmodem*` | `1A86:55D3` | CH343 | no | nothing useful — different bridge, no firmware output, esptool fails with `No serial data received` because RTS/DTR don't reach EN |

If `pio device list` shows both, always pick the CH340 path. If only the CH343 appears, the data cable likely isn't seated on the right port.

If a port is busy, `lsof` will show the owning process. Stop only monitors/loggers that you started; do not kill unrelated user processes blindly.

## Serial monitor

From `firmware/`:

```bash
pio device monitor -p /dev/cu.usbserial-XXXX -b 115200
```

Replace the port with the current value from `pio device list`. Useful boot-log lines include:

```text
Connecting to WiFi...
Connected! IP: 192.168.x.x
HTTP server started
OTA ready
Full refresh page N (slot-N)
```

If serial logs show page refreshes but `reterminal discover` returns `[]`, the device is alive over USB but not reachable over Wi-Fi/HTTP from the host.

## Firmware build and USB flash

Firmware uses PlatformIO, not `uv`.

```bash
cd firmware
pio run -e reterminal
pio run -e reterminal -t upload --upload-port /dev/cu.usbserial-XXXX
```

If the current uploadable device is a `/dev/cu.usbmodem*` path instead, use that path in `--upload-port`. If upload cannot enter the bootloader, hold BOOT while connecting or hold BOOT and tap RESET, then retry.

After flashing, monitor serial until Wi-Fi starts, then return to the Python control plane:

```bash
cd ..
env -u VIRTUAL_ENV uv --directory python run reterminal discover
env -u VIRTUAL_ENV uv --directory python run reterminal doctor --host <device-ip>
```

## Common agent mistakes

- Treating USB serial as if it exposes the HTTP slot API. It does not.
- Running `uv run` from repo root and then debugging the wrong Python environment. Use `uv --directory python` or `cd python`.
- Setting `PYTHONPATH=python/reterminal`; the package root is the parent directory `python/`, not the package directory itself.
- Using stale DHCP addresses from older notes. Always discover or read the boot log IP.
- Pasting `firmware/platformio.local.ini` output into logs. It can contain local network/OTA configuration.
- Reintroducing old fixed-page `refresh`/`watch` commands. Use `reterminal publish` with provider manifests.

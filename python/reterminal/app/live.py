"""Pull-mode publisher: render scenes to a local cache and serve them.

The reTerminal firmware deep-sleeps most of the time and wakes every
30 min to poll us for content. This module:

- Watches every local source path declared by the provider manifest
- Watches the manifest file itself and rebuilds providers in place when
  it changes, so repointing a path does not require a daemon restart
- Renders changed slots into an in-memory bitmap cache
- Serves `GET /content-hash` and `GET /content/slot-N` so the device
  can fetch only what changed on its next wake.

There is no push to the device from here. The push pipeline that
existed for the old always-on firmware is gone; the device is the
HTTP client now, this module is the HTTP server.
"""

from __future__ import annotations

import hashlib
import html
import io
import json
import os
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, time as dt_time, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from loguru import logger
from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from reterminal.app.publisher import DisplayPublisher
from reterminal.app.delivery import DeliveryState, utc_now
from reterminal.config import SLOT_COUNT
from reterminal.encoding import pil_to_raw, raw_to_pil
from reterminal.family.grades import read_grades
from reterminal.providers import build_providers
from reterminal.providers.manifest import FeedManifest
from reterminal.render import MonoRenderer
from reterminal.render.kitchen import stamp_slot_indicator
from reterminal.scheduler import PriorityScheduler


SANITY_TICK_SECONDS = 300
CONTENT_SERVER_PORT = 8765
CONTENT_SERVER_REQUEST_TIMEOUT = 5.0
MIN_POLL_INTERVAL_S = 60
MAX_POLL_INTERVAL_S = 36000


def _parse_hhmm(value: str, fallback: dt_time) -> dt_time:
    try:
        hour_s, minute_s = value.strip().split(":", 1)
        return dt_time(int(hour_s), int(minute_s))
    except (ValueError, AttributeError):
        return fallback


def compute_next_poll_s(
    now: datetime | None = None,
    *,
    tz_name: str | None = None,
    active_s: int | None = None,
    default_s: int | None = None,
    quiet_start: str | None = None,
    quiet_end: str | None = None,
) -> int:
    """Compute the adaptive deep-sleep interval (seconds) for the next device wake.

    Sleeps straight through overnight quiet hours to save battery and polls more
    frequently during peak morning/after-school kitchen windows.
    """
    default_interval = int(default_s if default_s is not None else os.environ.get("RETERMINAL_DEFAULT_POLL_S", "1800"))
    if os.environ.get("RETERMINAL_ADAPTIVE_POLL", "1").strip().lower() in {"0", "false", "no", "off"}:
        return max(MIN_POLL_INTERVAL_S, min(MAX_POLL_INTERVAL_S, default_interval))

    active_interval = int(active_s if active_s is not None else os.environ.get("RETERMINAL_ACTIVE_POLL_S", "900"))
    zone = ZoneInfo(tz_name or os.environ.get("RETERMINAL_POLL_TZ", "America/New_York"))
    local_now = now.astimezone(zone) if now is not None else datetime.now(zone)
    q_start = _parse_hhmm(quiet_start or os.environ.get("RETERMINAL_QUIET_START", "22:00"), dt_time(22, 0))
    q_end = _parse_hhmm(quiet_end or os.environ.get("RETERMINAL_QUIET_END", "06:30"), dt_time(6, 30))

    t = local_now.time()
    in_quiet = (t >= q_start or t < q_end) if q_start > q_end else (q_start <= t < q_end)
    if in_quiet:
        wake_date = local_now.date() + timedelta(days=1) if t >= q_end else local_now.date()
        wake_dt = datetime.combine(wake_date, q_end, tzinfo=zone)
        seconds = int((wake_dt - local_now).total_seconds())
        return max(MIN_POLL_INTERVAL_S, min(MAX_POLL_INTERVAL_S, seconds))

    if (dt_time(6, 30) <= t < dt_time(9, 30)) or (dt_time(15, 0) <= t < dt_time(19, 30)):
        return max(MIN_POLL_INTERVAL_S, min(MAX_POLL_INTERVAL_S, active_interval))
    return max(MIN_POLL_INTERVAL_S, min(MAX_POLL_INTERVAL_S, default_interval))


def _render_dashboard_html(health: dict[str, object]) -> bytes:
    """Zero-dependency live wall preview + delivery dashboard served at GET /."""
    status = str(health.get("delivery_status") or "unknown")
    receipt = health.get("last_receipt") if isinstance(health.get("last_receipt"), dict) else {}
    active_page = receipt.get("current_page")
    battery = receipt.get("battery_mv")
    rssi = receipt.get("rssi")
    age = health.get("receipt_age_s")
    age_label = f"{int(age // 60)}m {int(age % 60)}s ago" if isinstance(age, (int, float)) else "no receipt yet"
    next_poll = health.get("next_poll_s")
    desired = health.get("desired_hashes") if isinstance(health.get("desired_hashes"), dict) else {}

    cards_html = []
    for slot in range(SLOT_COUNT):
        digest = desired.get(f"slot-{slot}")
        is_active = active_page == slot
        badge = " · ON WALL" if is_active else ""
        cls = "card active" if is_active else "card"
        if digest:
            img = f'<img src="/preview/slot-{slot}.png?h={html.escape(str(digest)[:12])}" alt="Slot {slot}">'
        else:
            img = '<div class="empty">Unassigned slot</div>'
        cards_html.append(
            f'<div class="{cls}"><div class="label">Slot {slot}{badge}</div>{img}</div>'
        )

    errors = [
        str(health[k]) for k in ("render_error", "config_error", "state_error") if health.get(k)
    ]
    sources_rows = []
    for src in health.get("sources") or []:
        if not isinstance(src, dict):
            continue
        p = html.escape(Path(str(src.get("path", ""))).name or str(src.get("path", "")))
        detail = src.get("error") or src.get("checked_at") or src.get("fresh_through") or ("ok" if src.get("exists") else "missing")
        row_cls = "err" if src.get("error") or not src.get("exists") else ""
        sources_rows.append(f'<li class="{row_cls}"><strong>{p}</strong>: {html.escape(str(detail))}</li>')

    err_banner = (
        f'<div class="banner">{" | ".join(html.escape(e) for e in errors)}</div>'
        if errors
        else ""
    )
    meta_parts = [
        f"Status: <strong>{html.escape(status)}</strong>",
        f"Last receipt: {html.escape(age_label)}",
        f"Battery: {battery} mV" if battery is not None else "Battery: —",
        f"RSSI: {rssi} dBm" if rssi is not None else "RSSI: —",
        f"Next wake budget: {int(next_poll) // 60}m" if isinstance(next_poll, int) else "",
    ]
    meta_html = " &middot; ".join(part for part in meta_parts if part)
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="refresh" content="60">
<title>reTerminal Kitchen Display</title>
<style>
  body{{font:15px/1.45 -apple-system,BlinkMacSystemFont,sans-serif;background:#f4f4f1;color:#181818;margin:0;padding:20px}}
  h1{{font-size:20px;margin:0 0 6px}}
  .meta{{color:#555;margin-bottom:16px;font-size:13px}}
  .banner{{background:#111;color:#fff;padding:10px 14px;border-radius:6px;margin-bottom:16px;font-weight:600}}
  .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px}}
  .card{{background:#fff;border:2px solid #d8d8d4;border-radius:8px;padding:10px}}
  .card.active{{border-color:#111;box-shadow:0 2px 10px rgba(0,0,0,.08)}}
  .label{{font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;margin-bottom:8px}}
  .card img{{width:100%;height:auto;display:block;border:1px solid #e5e5e0;image-rendering:pixelated}}
  .empty{{padding:60px 0;text-align:center;color:#888;border:1px dashed #ccc}}
  ul{{padding-left:18px;font-size:13px;color:#444}}
  li.err{{color:#b00020;font-weight:600}}
  a{{color:#111}}
</style>
</head>
<body>
  <h1>reTerminal Kitchen Display</h1>
  <div class="meta">{meta_html} &middot; <a href="/health">/health</a></div>
  {err_banner}
  <div class="grid">{"".join(cards_html)}</div>
  <h3>Sources</h3>
  <ul>{"".join(sources_rows) or "<li>No sources configured</li>"}</ul>
</body>
</html>"""
    return page.encode("utf-8")


@dataclass(frozen=True, slots=True)
class _BitmapEntry:
    digest: str
    raw: bytes


@dataclass(slots=True)
class _BitmapCache:
    """In-memory bitmap + hash per slot. The content-server endpoint reads
    from this; FSEvents writes to it via _render_to_cache.
    """

    _entries: dict[int, _BitmapEntry] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def changed(self, slot: int, digest: str) -> bool:
        with self._lock:
            entry = self._entries.get(slot)
            return entry is None or entry.digest != digest

    def mark_current(self, slot: int, digest: str, raw: bytes) -> None:
        with self._lock:
            self._entries[slot] = _BitmapEntry(digest=digest, raw=raw)

    def entry(self, slot: int) -> _BitmapEntry | None:
        with self._lock:
            return self._entries.get(slot)

    def hashes(self) -> dict[str, str | None]:
        with self._lock:
            return {
                f"slot-{slot}": (
                    self._entries[slot].digest if slot in self._entries else None
                )
                for slot in range(SLOT_COUNT)
            }

    def replace(self, entries: dict[int, _BitmapEntry]) -> int:
        """Install a complete edition; failed renders never partially replace it."""
        with self._lock:
            changed = sum(self._entries.get(slot) != entry for slot, entry in entries.items())
            self._entries = entries
            return changed


def _provider_paths(manifest: FeedManifest) -> list[Path]:
    paths: list[Path] = []
    for entry in manifest.providers:
        for p in entry.source_paths():
            if p not in paths:
                paths.append(p)
    return paths


def _build_publisher(manifest: FeedManifest) -> DisplayPublisher:
    return DisplayPublisher(
        providers=build_providers(manifest),
        renderer=MonoRenderer(),
        scheduler=PriorityScheduler(),
    )


def _make_content_handler(cache: _BitmapCache, delivery: DeliveryState | None = None,
                          sources: Callable[[], list[dict]] | None = None) -> type[BaseHTTPRequestHandler]:
    """Serve /content-hash + /content/slot-N to the deep-sleeping device."""

    delivery = delivery or DeliveryState()

    class _ContentHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            logger.debug("content-server: " + fmt, *args)

        def _send_json(self, code: int, body: dict[str, object]) -> None:
            payload = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True

        def _send_bytes(self, code: int, payload: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True

        def do_GET(self) -> None:  # noqa: N802
            url = urlsplit(self.path)
            if url.path == "/":
                health = delivery.health(cache.hashes())
                health["sources"] = sources() if sources else []
                health["next_poll_s"] = compute_next_poll_s()
                self._send_bytes(200, _render_dashboard_html(health), "text/html; charset=utf-8")
                return
            if url.path == "/health":
                health = delivery.health(cache.hashes())
                health["sources"] = sources() if sources else []
                health["next_poll_s"] = compute_next_poll_s()
                self._send_json(200, health)
                return
            if url.path == "/content-hash":
                delivery.request("poll", self.client_address[0])
                self._send_json(200, {"hashes": cache.hashes(), "next_poll_s": compute_next_poll_s()})
                return
            if url.path.startswith("/preview/slot-") and url.path.endswith(".png"):
                try:
                    slot = int(url.path[len("/preview/slot-"):-len(".png")])
                except ValueError:
                    self._send_json(400, {"error": "bad slot"})
                    return
                entry = cache.entry(slot)
                if entry is None:
                    self._send_json(404, {"error": "no bitmap", "slot": slot})
                    return
                buf = io.BytesIO()
                raw_to_pil(entry.raw).save(buf, format="PNG")
                self._send_bytes(200, buf.getvalue(), "image/png")
                return
            if url.path.startswith("/content/slot-"):
                try:
                    slot = int(url.path.rsplit("-", 1)[-1])
                except ValueError:
                    self._send_json(400, {"error": "bad slot"})
                    return
                entry = cache.entry(slot)
                if entry is None:
                    self._send_json(404, {"error": "no bitmap", "slot": slot})
                    return
                requested_hash = parse_qs(url.query).get("hash", [entry.digest])[0]
                if requested_hash != entry.digest:
                    self._send_json(409, {"error": "edition changed; poll content-hash again"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(entry.raw)))
                self.send_header("X-Slot", str(slot))
                self.send_header("X-Hash", entry.digest)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(entry.raw)
                delivery.request("download", self.client_address[0], slot)
                self.close_connection = True
                return
            self._send_json(404, {"error": "not found", "path": self.path})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/receipt":
                self._send_json(404, {"error": "not found"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 8192:
                    raise ValueError("receipt must be 1..8192 bytes")
                body = json.loads(self.rfile.read(size))
                receipt = delivery.record(body, self.client_address[0], cache.hashes())
            except (ValueError, UnicodeError) as exc:
                self._send_json(400, {"error": str(exc)})
                return
            except OSError:
                logger.exception("live: could not persist device receipt")
                self._send_json(503, {"error": "could not persist receipt"})
                return
            logger.info(f"live: device receipt {receipt['outcome']} page={receipt['current_page']}")
            self._send_json(200, {"received_at": receipt["received_at"]})

    return _ContentHandler


class _ContentServer(ThreadingHTTPServer):
    """Small LAN server hardened for sleepy clients.

    The panel wakes briefly and may disappear mid-request. Bound connection
    lifetime so stale sockets cannot consume the small accept backlog.
    """

    daemon_threads = True
    request_queue_size = 32
    allow_reuse_address = True

    def get_request(self) -> tuple[socket.socket, tuple[str, int]]:
        request, client_address = super().get_request()
        request.settimeout(CONTENT_SERVER_REQUEST_TIMEOUT)
        return request, client_address


def _start_content_server(cache: _BitmapCache, port: int = CONTENT_SERVER_PORT,
                          delivery: DeliveryState | None = None,
                          sources: Callable[[], list[dict]] | None = None) -> ThreadingHTTPServer:
    server = _ContentServer(("0.0.0.0", port), _make_content_handler(cache, delivery, sources))
    threading.Thread(target=server.serve_forever, name="content-server", daemon=True).start()
    logger.info(f"live: content-server listening on 0.0.0.0:{port}")
    return server


class _DebouncedTrigger:
    """Coalesce burst FSEvents into a single tick. Editors that write-then-
    rename fire several events within milliseconds.
    """

    def __init__(self, callback: Callable[[], None], delay: float = 0.5):
        self._callback = callback
        self._delay = delay
        self._lock = threading.Lock()
        self._timer: threading.Timer | None = None

    def fire(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
            self._timer = threading.Timer(self._delay, self._invoke)
            self._timer.daemon = True
            self._timer.start()

    def cancel(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

    def _invoke(self) -> None:
        with self._lock:
            self._timer = None
        try:
            self._callback()
        except Exception:
            logger.exception("live tick failed")


class _PathHandler(FileSystemEventHandler):
    """Fire `trigger` when an event touches a path `matches` accepts.

    `matches` is evaluated per event rather than closing over a fixed set so
    the watched paths can change underneath us (manifest reload repoints them).
    """

    def __init__(self, matches: Callable[[str], bool], trigger: _DebouncedTrigger):
        super().__init__()
        self._matches = matches
        self._trigger = trigger

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type not in {"created", "modified", "moved", "deleted", "closed"}:
            return
        for candidate in (getattr(event, "src_path", None), getattr(event, "dest_path", None)):
            if candidate and self._matches(candidate):
                self._trigger.fire()
                return


class _LiveRuntime:
    """Mutable live state: the active publisher and the content paths to watch.

    Rebuilt in place from the manifest on disk so a repointed path is picked
    up without restarting the daemon — the failure mode that left the display
    rendering "source missing" for days after a content dir moved.
    """

    def __init__(self, manifest_path: Path, cache: _BitmapCache, delivery: DeliveryState | None = None):
        self.manifest_path = manifest_path
        self.cache = cache
        self.delivery = delivery
        self.content_watched: set[str] = set()
        self.content_paths: list[Path] = []
        self.manifest_bytes = manifest_path.read_bytes()
        manifest = FeedManifest.from_dict(json.loads(self.manifest_bytes))
        self.publisher = _build_publisher(manifest)
        self._set_watched(manifest)

    def _set_watched(self, manifest: FeedManifest) -> None:
        paths = _provider_paths(manifest)
        self.content_paths = paths
        self.grade_paths = {entry.path() for root in manifest.providers for entry in root.with_fallbacks()
                           if entry.type == "grades"}
        self.content_watched = {str(p.resolve()) for p in paths}

    def render(self) -> int:
        return _render_to_cache(self.publisher, self.cache)

    def source_status(self) -> list[dict]:
        """Report source timestamps separately from the latest render attempt."""
        paths = list(self.content_paths)
        grade_paths = set(self.grade_paths)
        result = []
        for path in paths:
            entry: dict = {"path": str(path), "exists": path.exists()}
            try:
                stat = path.stat()
                entry["modified_at_epoch"] = stat.st_mtime
                entry["age_s"] = max(0, time.time() - stat.st_mtime)
                if path in grade_paths:
                    report = read_grades(path)
                    entry.update(checked_on=report.checked_on.isoformat(), fresh_through=report.fresh_through.isoformat())
                elif path.suffix == ".json":
                    data = json.loads(path.read_text())
                    if isinstance(data, dict):
                        entry["checked_at"] = data.get("checked_at")
            except (OSError, ValueError) as exc:
                if path in grade_paths:
                    entry["error"] = "Grades source unavailable or invalid"
                elif entry["exists"] and path.suffix == ".json":
                    entry["error"] = f"JSON source unreadable or invalid: {exc}"
            result.append(entry)
        return result

    def reload(self) -> bool:
        """Rebuild publisher + watched paths from the manifest on disk. Returns
        False (keeping the previous config) if the manifest is unreadable, so a
        mid-edit save never takes the display down.
        """
        try:
            raw = self.manifest_path.read_bytes()
            if raw == self.manifest_bytes:
                if self.delivery:
                    self.delivery.config_error = None
                return True
            manifest = FeedManifest.from_dict(json.loads(raw))
            publisher = _build_publisher(manifest)
        except Exception:
            if self.delivery:
                self.delivery.config_error = "Manifest reload failed; keeping previous configuration"
            logger.exception("live: manifest reload failed; keeping previous config")
            return False
        self.manifest_bytes = raw
        self.publisher = publisher
        self._set_watched(manifest)
        if self.delivery:
            self.delivery.config_error = None
        return True


def _render_to_cache(publisher: DisplayPublisher, cache: _BitmapCache) -> int:
    """Render assigned scenes, update the cache. Pure local work — the device
    is asleep and pulls from us when it wakes. Returns count of slots changed.
    """
    scenes = publisher._collect_scenes()
    slot_count = publisher._resolve_slot_count()
    assignments = publisher.scheduler.assign(scenes, slot_count)
    show_dots = os.environ.get("RETERMINAL_SLOT_DOTS", "1").strip().lower() not in {"0", "false", "no", "off"}
    entries = {}
    for slot, assignment in sorted(assignments.items()):
        image = publisher.renderer.render(
            assignment.scene, slot=slot, total_slots=slot_count
        )
        if show_dots:
            image = stamp_slot_indicator(image, slot, slot_count)
        raw = pil_to_raw(image)
        digest = hashlib.sha256(raw).hexdigest()
        entries[slot] = _BitmapEntry(digest, raw)
    return cache.replace(entries)


def run_live(
    manifest_path: Path,
    *,
    sanity_tick_seconds: int = SANITY_TICK_SECONDS,
    on_tick: Callable[[int], None] | None = None,
    receipt_path: Path | None = None,
) -> None:
    """Run the FSEvents renderer and LAN content server until interrupted."""

    manifest_path = manifest_path.resolve()
    cache = _BitmapCache()
    delivery = DeliveryState(receipt_path or manifest_path.with_suffix(".delivery.json"), manifest_path)
    runtime = _LiveRuntime(manifest_path, cache, delivery)
    render_lock = threading.Lock()

    # Initial render — populates the cache before the device's first poll.
    # Keep the health server up even if the first render fails so launchd does
    # not crash-loop and `reterminal doctor` can report the exact render error.
    try:
        initial = runtime.render()
        with delivery.lock:
            delivery.rendered_at = utc_now()
            delivery.render_error = None
        logger.info(f"live: rendered {initial} slot(s) into cache")
    except Exception as exc:
        with delivery.lock:
            delivery.render_error = str(exc)
        logger.exception("live: initial render failed; starting server with empty cache")
    content_server = _start_content_server(cache, delivery=delivery, sources=runtime.source_status)

    observer = Observer()
    seen_dirs: set[str] = set()

    def _schedule_content_dirs(handler: _PathHandler) -> None:
        directories = {p.parent for p in runtime.content_paths} | {p for p in runtime.content_paths if p.is_dir()}
        for directory in directories:
            parent = str(directory.resolve())
            if directory.exists() and parent not in seen_dirs:
                observer.schedule(handler, parent, recursive=False)
                seen_dirs.add(parent)

    def tick() -> None:
        try:
            with render_lock:
                # A lost filesystem event must not leave a retired manifest active indefinitely.
                runtime.reload()
                _schedule_content_dirs(content_handler)
                changed = runtime.render()
                with delivery.lock:
                    delivery.rendered_at = utc_now()
                    delivery.render_error = None
        except Exception as exc:
            with delivery.lock:
                delivery.render_error = str(exc)
            logger.exception("live: render failed; keeping previous edition")
            return
        if changed:
            logger.info(f"live: re-rendered {changed} slot(s)")
        if on_tick is not None:
            on_tick(changed)

    trigger = _DebouncedTrigger(tick, delay=0.5)
    manifest_str = str(manifest_path)
    content_handler = _PathHandler(
        lambda p: p == manifest_str or p in runtime.content_watched or str(Path(p).parent) in runtime.content_watched,
        trigger,
    )
    observer.schedule(content_handler, str(manifest_path.parent), recursive=False)
    seen_dirs.add(str(manifest_path.parent))
    _schedule_content_dirs(content_handler)
    observer.start()
    watched_dirs = len(seen_dirs | {str(manifest_path.parent)})
    logger.info(
        f"live: watching {len(runtime.content_watched)} content path(s) + manifest "
        f"across {watched_dirs} dir(s); sanity tick every {sanity_tick_seconds}s"
    )

    try:
        while True:
            time.sleep(sanity_tick_seconds)
            tick()
    except KeyboardInterrupt:
        logger.info("live: stopped")
    finally:
        trigger.cancel()
        observer.stop()
        observer.join()
        content_server.shutdown()
        content_server.server_close()

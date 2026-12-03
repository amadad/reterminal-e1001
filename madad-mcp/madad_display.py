"""Read-only kitchen display health and delivery status from the local pull publisher."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen

DEFAULT_PUBLISHER_URL = "http://127.0.0.1:8765"
LOW_BATTERY_MV = 3500


def _fetch_health(url: str, timeout: float) -> dict[str, Any]:
    with urlopen(url, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Publisher /health did not return a JSON object")
    return payload


def get_display_status(
    publisher_url: str | None = None,
    timeout: float = 2.0,
) -> dict[str, Any]:
    """Check the kitchen ePaper display's pull publisher health, delivery receipts, and battery.

    Reads the local publisher's ``/health`` endpoint without contacting or waking the
    deep-sleeping device directly.
    """
    base = (publisher_url or os.environ.get("MADAD_PUBLISHER_URL") or DEFAULT_PUBLISHER_URL).rstrip("/")
    health_url = f"{base}/health"
    try:
        raw = _fetch_health(health_url, timeout)
    except (OSError, URLError, ValueError) as exc:
        return {
            "status": "unreachable",
            "publisher_url": base,
            "delivery_status": None,
            "receipt_age_s": None,
            "current_page": None,
            "battery_mv": None,
            "rssi": None,
            "firmware_version": None,
            "build_sha": None,
            "rendered_at": None,
            "errors": [f"Publisher health unreachable: {exc}"],
            "warnings": [],
            "sources": [],
        }

    delivery_status = raw.get("delivery_status")
    receipt = raw.get("last_receipt") if isinstance(raw.get("last_receipt"), dict) else None
    battery_mv = receipt.get("battery_mv") if receipt else None
    rssi = receipt.get("rssi") if receipt else None

    errors: list[str] = []
    warnings: list[str] = []

    if delivery_status in {"stale", "failed"}:
        errors.append(f"Device delivery is {delivery_status}.")
    elif delivery_status != "stored":
        warnings.append(f"Device delivery is {delivery_status or 'unknown'}.")

    for key in ("render_error", "config_error", "state_error"):
        if raw.get(key):
            errors.append(str(raw[key]))

    if isinstance(battery_mv, int) and 0 < battery_mv < LOW_BATTERY_MV:
        warnings.append(f"Display battery is low ({battery_mv} mV).")

    sources: list[dict[str, Any]] = []
    for src in raw.get("sources") or []:
        if not isinstance(src, dict):
            continue
        summary = {
            "path": src.get("path"),
            "exists": bool(src.get("exists")),
            "checked_at": src.get("checked_at"),
            "fresh_through": src.get("fresh_through"),
            "error": src.get("error"),
        }
        if summary["error"]:
            errors.append(str(summary["error"]))
        elif not summary["exists"]:
            warnings.append(f"Source missing: {summary['path']}")
        sources.append(summary)

    status = "error" if errors else ("warning" if warnings else "ok")
    return {
        "status": status,
        "publisher_url": base,
        "delivery_status": delivery_status,
        "receipt_age_s": raw.get("receipt_age_s"),
        "current_page": receipt.get("current_page") if receipt else None,
        "battery_mv": battery_mv,
        "rssi": rssi,
        "firmware_version": receipt.get("firmware_version") if receipt else None,
        "build_sha": receipt.get("build_sha") if receipt else None,
        "rendered_at": raw.get("rendered_at"),
        "errors": errors,
        "warnings": warnings,
        "sources": sources,
    }


def display_health_resource() -> str:
    """Return the current kitchen display health summary as JSON for madad://display/health."""
    return json.dumps(get_display_status(), ensure_ascii=False)

"""State helpers for BROAD AIR coordinator data."""

from __future__ import annotations

from typing import Any

OUTDOOR_STATUS_KEYS = ("OUT_PM2.5", "OUTAREANAME", "OUTPM03L")


def merge_status_snapshot(
    current: dict[str, Any] | None,
    update: dict[str, Any],
) -> dict[str, Any]:
    """Merge a partial realtime status update into the current status snapshot."""

    merged = dict(current or {})
    merged.update(update)
    return merged


def merge_offline_status_snapshot(
    current: dict[str, Any] | None,
    cached: dict[str, Any],
) -> dict[str, Any]:
    """Preserve last live telemetry while refreshing outdoor-only fields offline."""

    if current is None:
        return dict(cached)
    merged = dict(current)
    for key in OUTDOOR_STATUS_KEYS:
        if key in cached:
            merged[key] = cached[key]
    return merged

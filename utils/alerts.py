"""
Delta detection and field-change alerting.

Compares incoming scrape results against the most recently stored
values in DuckDB field_history and emits ChangeEvent objects for
any fields that crossed a configured threshold.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

from utils.logger import logger

# ─── Types ─────────────────────────────────────────────────────────────────────

@dataclass
class AlertConfig:
    """Per-field alert rule attached to a scrape profile or monitor job."""
    field: str
    threshold_pct: float = 0.0       # minimum % change to trigger; 0 = any change
    direction: str = "any"           # "any" | "increase" | "decrease"
    enabled: bool = True


@dataclass
class ChangeEvent:
    """A detected field-value change for a specific URL."""
    url: str
    field: str
    old_value: str
    new_value: str
    old_numeric: Optional[float]
    new_numeric: Optional[float]
    change_pct: Optional[float]
    direction: str  # "increase" | "decrease" | "changed"

    def summary(self) -> str:
        if self.change_pct is not None:
            arrow = "↑" if self.direction == "increase" else "↓"
            return (
                f"{self.field}: {self.old_value} → {self.new_value} "
                f"({arrow}{abs(self.change_pct):.1f}%)"
            )
        return f"{self.field}: {self.old_value} → {self.new_value}"

    def is_price_drop(self) -> bool:
        return self.direction == "decrease" and self.new_numeric is not None

    def badge_color(self) -> str:
        """Return a hex color for UI display."""
        if self.direction == "decrease":
            return "#00d4aa"   # teal  — price drop (good)
        if self.direction == "increase":
            return "#f0a500"   # amber — price rise (warn)
        return "#8899cc"       # blue  — non-numeric change


# ─── Price / numeric extraction ────────────────────────────────────────────────
_PRICE_RE = re.compile(r'[\d,]+\.?\d*')


def _to_numeric(value: str) -> Optional[float]:
    """
    Attempt to extract a numeric float from an arbitrary value string.
    Handles comma-separated thousands and leading currency symbols.
    Returns None if no number is found.
    """
    if not value:
        return None
    # Remove commas used as thousand separators
    cleaned = value.replace(",", "")
    match = _PRICE_RE.search(cleaned)
    if match:
        try:
            return float(match.group())
        except ValueError:
            pass
    return None


# ─── Core detection ────────────────────────────────────────────────────────────
def detect_changes(
    url: str,
    new_results: list[tuple[str, str]],   # [(field, value), ...]
    alert_configs: list[AlertConfig],
) -> list[ChangeEvent]:
    """
    Compare *new_results* against the latest stored values for *url*.

    Returns one ChangeEvent per field that changed AND matched the
    configured threshold / direction filter.
    """
    if not alert_configs:
        return []

    from utils.database import get_latest_values  # avoid circular at module level

    # Index configs by normalised field name
    config_map: dict[str, AlertConfig] = {
        a.field.strip().lower(): a
        for a in alert_configs
        if a.enabled
    }
    if not config_map:
        return []

    events: list[ChangeEvent] = []

    for field, value in new_results:
        key = field.strip().lower()
        if key not in config_map:
            continue

        alert = config_map[key]

        try:
            old_value = get_latest_values(url, field)
        except Exception as exc:
            logger.warning(f"alerts: DB lookup failed for ({url}, {field}): {exc}")
            continue

        if old_value is None:
            # No prior record — nothing to compare against
            continue
        if old_value.strip() == value.strip():
            continue  # no change

        old_num = _to_numeric(old_value)
        new_num = _to_numeric(value)
        change_pct: Optional[float] = None
        direction = "changed"

        if old_num is not None and new_num is not None and old_num != 0:
            change_pct = ((new_num - old_num) / abs(old_num)) * 100
            direction = "increase" if new_num > old_num else "decrease"

        # Apply threshold filter
        if alert.threshold_pct > 0 and change_pct is not None:
            if abs(change_pct) < alert.threshold_pct:
                continue

        # Apply direction filter
        if alert.direction != "any" and direction not in ("changed", alert.direction):
            continue

        events.append(ChangeEvent(
            url=url,
            field=field,
            old_value=old_value,
            new_value=value,
            old_numeric=old_num,
            new_numeric=new_num,
            change_pct=change_pct,
            direction=direction,
        ))

    if events:
        logger.info(f"alerts: {len(events)} change(s) detected for {url}")

    return events


# ─── Convenience: check all watched fields for a full result list ──────────────
def check_all_alerts(
    url: str,
    results: list[list],          # [[field, value, source_url], ...]
    alert_configs: list[AlertConfig],
) -> list[ChangeEvent]:
    """Wrapper that converts the engine's raw result format."""
    _SKIP = {"[confidence]", "[source]", "[selectors]"}
    pairs = [
        (r[0], r[1])
        for r in results
        if len(r) >= 2 and r[0].strip().lower() not in _SKIP
    ]
    return detect_changes(url, pairs, alert_configs)

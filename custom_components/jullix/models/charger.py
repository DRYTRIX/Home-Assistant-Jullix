"""Charger list and per-charger control payloads."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from .util import (
    charger_display_name,
    charger_mac_from_dict,
    unwrap_data,
    unwrap_key,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChargerDevice:
    """One charger from installation list."""

    index: int
    mac: str
    display_name: str
    raw: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Shape expected by legacy code paths (mutable copy)."""
        return dict(self.raw)


def _is_virtual_charger(ch: dict[str, Any]) -> bool:
    """True when the API marks this charger as a virtual / non-physical entry."""
    if str(ch.get("status") or "").lower() == "virtual":
        return True
    connection = ch.get("connection")
    if isinstance(connection, dict):
        if str(connection.get("status") or "").lower() == "virtual":
            return True
    return False


def parse_chargers_list(data: Any) -> tuple[ChargerDevice, ...]:
    """Normalize get_chargers response to ChargerDevice tuple.

    Virtual chargers (connection.status == \"virtual\") are skipped.
    """
    out: list[ChargerDevice] = []
    try:
        payload = unwrap_data(data)
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict) and "chargers" in payload:
            items = payload["chargers"]
            if not isinstance(items, list):
                items = []
        elif isinstance(payload, dict) and any(
            k in payload for k in ("id", "device_id", "mac", "mac_address")
        ):
            items = [payload]
        else:
            items = []
        for i, ch in enumerate(items):
            if not isinstance(ch, dict):
                continue
            if _is_virtual_charger(ch):
                mac = charger_mac_from_dict(ch, i)
                _LOGGER.debug("Skipping virtual charger %s", mac)
                continue
            mac = charger_mac_from_dict(ch, i)
            out.append(
                ChargerDevice(
                    index=i,
                    mac=mac,
                    display_name=charger_display_name(ch, i),
                    raw=dict(ch),
                )
            )
    except (TypeError, ValueError) as e:
        _LOGGER.debug("Chargers list parse failed: %s", e)
    return tuple(out)


def parse_charger_control_payload(raw: Any) -> dict[str, Any]:
    """Inner control dict for one MAC (unwrap data / control envelopes)."""
    data = unwrap_key(raw, "control")
    return dict(data) if isinstance(data, dict) else {}

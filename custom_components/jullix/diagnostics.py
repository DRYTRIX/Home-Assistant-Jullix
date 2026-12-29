"""Download diagnostics for Jullix.

Installation and device names and the local host are left out: they can hold a personal
name or address. The API token is never included.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import CONF_INSTALL_IDS, CONF_LOCAL_HOST, DOMAIN, OPTION_USE_LOCAL


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return the state of all installations of a config entry."""
    result = _entry_summary(entry)
    coordinator = _coordinator(hass, entry)
    if coordinator is None:
        return {**result, "loaded": False}
    return {
        **result,
        "loaded": True,
        "last_update_success": coordinator.last_update_success,
        "installations": {
            install_id: _installation_summary(coordinator, install_id)
            for install_id in entry.data.get(CONF_INSTALL_IDS, [])
        },
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return the state of the installation that a device belongs to."""
    result = _entry_summary(entry)
    coordinator = _coordinator(hass, entry)
    if coordinator is None:
        return {**result, "loaded": False}
    install_id = _install_id_for_device(device, entry.data.get(CONF_INSTALL_IDS, []))
    return {
        **result,
        "loaded": True,
        "last_update_success": coordinator.last_update_success,
        "installation_id": install_id,
        "installation": (
            _installation_summary(coordinator, install_id) if install_id else None
        ),
    }


def _coordinator(hass: HomeAssistant, entry: ConfigEntry) -> Any:
    data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    return data.get("coordinator") if isinstance(data, dict) else None


def _entry_summary(entry: ConfigEntry) -> dict[str, Any]:
    has_local = bool(entry.data.get(CONF_LOCAL_HOST))
    if not has_local:
        mode = "cloud"
    elif entry.options.get(OPTION_USE_LOCAL, False):
        mode = "cloud_with_local_merge"
    else:
        mode = "cloud_local_configured"
    return {"connection_mode": mode, "options": dict(entry.options)}


def _installation_summary(coordinator: Any, install_id: str) -> dict[str, Any]:
    metrics = coordinator.install_metrics.get(install_id)
    error = coordinator.last_installation_errors.get(install_id)
    last_success = metrics.last_success_at if metrics else None
    result: dict[str, Any] = {
        # The type only: the message can contain an address.
        "last_error": type(error).__name__ if error else None,
        "last_success_at": last_success.isoformat() if last_success else None,
        "last_latency_ms": metrics.last_latency_ms if metrics else None,
    }
    snap = (coordinator.data or {}).get(install_id)
    if snap is not None:
        result["chargers"] = len(snap.chargers)
        result["plugs"] = len(snap.plugs)
        result["battery_units"] = len(snap.battery_slots)
        result["energy_totals"] = {
            "grid_import_kwh": snap.energy_totals.grid_import_kwh,
            "grid_export_kwh": snap.energy_totals.grid_export_kwh,
            "solar_production_kwh": snap.energy_totals.solar_production_kwh,
        }
    return result


def _install_id_for_device(device: DeviceEntry, install_ids: list[str]) -> str | None:
    """Resolve the installation from hub or child device identifiers."""
    for ident in device.identifiers:
        if ident[0] != DOMAIN:
            continue
        for install_id in install_ids:
            if ident[1] == install_id or ident[1].startswith(f"{install_id}_"):
                return install_id
    return None

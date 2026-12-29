"""Jullix integration for Home Assistant."""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.service import async_register_admin_service

from .api import JullixApiClient
from .const import (
    CONF_API_TOKEN,
    CONF_INSTALL_IDS,
    CONF_LOCAL_HOST,
    CONF_UPDATE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    OPTION_ENABLE_ADAPTIVE_POLLING,
    OPTION_ENABLE_CENSUS,
    OPTION_ENABLE_CHARGER_CONTROL,
    OPTION_ENABLE_CHARGER_SESSION,
    OPTION_ENABLE_COST,
    OPTION_ENABLE_EVENTS,
    OPTION_ENABLE_INSIGHTS,
    OPTION_ENABLE_SESSION_HISTORY,
    OPTION_ENABLE_STATISTICS,
    OPTION_USE_LOCAL,
)
from .controls import (
    CHARGER_MODE_OFF,
    CHARGER_MODES,
    async_set_charger_mode,
    async_write,
    charger_state,
)
from .models.util import normalize_charger_mac

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


def _configured_installation_ids(hass: HomeAssistant) -> set[str]:
    """All installation IDs across loaded Jullix config entries."""
    ids: set[str] = set()
    dom = hass.data.get(DOMAIN)
    if not isinstance(dom, dict):
        return ids
    for data in dom.values():
        if isinstance(data, dict):
            ids.update(data.get("install_ids") or [])
    return ids


def _validate_installation_id(hass: HomeAssistant, installation_id: str) -> None:
    """Raise ServiceValidationError if installation_id is not configured."""
    if installation_id not in _configured_installation_ids(hass):
        raise ServiceValidationError(
            f"No Jullix configuration includes installation_id {installation_id!r}. "
            "Use an installation ID from your Jullix account (see the integration entry)."
        )

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.NUMBER,
    Platform.SELECT,
]

SERVICE_SET_CHARGER_CONTROL = "set_charger_control"
SERVICE_RUN_ALGORITHM_HOURLY = "run_algorithm_hourly"
SERVICE_ASSIGN_CHARGERSESSION = "assign_chargersession"
SERVICE_UPDATE_TARIFF = "update_tariff"
SERVICE_FORCE_ALGORITHM_COMMAND = "force_algorithm_command"

ALL_SERVICES = (
    SERVICE_SET_CHARGER_CONTROL,
    SERVICE_RUN_ALGORITHM_HOURLY,
    SERVICE_ASSIGN_CHARGERSESSION,
    SERVICE_UPDATE_TARIFF,
    SERVICE_FORCE_ALGORITHM_COMMAND,
)

SCHEMA_SET_CHARGER_CONTROL = vol.Schema(
    {
        vol.Required("installation_id"): cv.string,
        vol.Required("charger_mac"): cv.string,
        vol.Optional("enabled"): cv.boolean,
        vol.Optional("mode"): vol.In(CHARGER_MODES),
        vol.Optional("max_power"): vol.All(vol.Coerce(float), vol.Range(1.4, 22.0)),
        vol.Optional("energy_to_charge"): vol.All(
            vol.Coerce(float), vol.Range(0.1, 500.0)
        ),
        vol.Optional("car_id"): cv.string,
    }
)

SCHEMA_RUN_ALGORITHM_HOURLY = vol.Schema(
    {vol.Required("installation_id"): cv.string}
)

SCHEMA_ASSIGN_CHARGERSESSION = vol.Schema(
    {
        vol.Required("installation_id"): cv.string,
        vol.Required("session_id"): cv.string,
        vol.Required("car_id"): cv.string,
        # Accepted for existing automations; the API derives it from the session.
        vol.Optional("charger_mac"): cv.string,
    }
)

SCHEMA_UPDATE_TARIFF = vol.Schema(
    {
        vol.Required("installation_id"): cv.string,
        vol.Required("tariff"): cv.string,
    }
)

SCHEMA_FORCE_ALGORITHM_COMMAND = vol.Schema(
    {
        vol.Required("installation_id"): cv.string,
        vol.Optional("command"): cv.string,
        vol.Optional("command_value"): cv.string,
        vol.Optional("inverter_power"): vol.Coerce(float),
        vol.Optional("curtail_power"): vol.Coerce(float),
        vol.Optional("charger_current"): vol.Coerce(float),
        vol.Optional("charger_three_phase"): cv.boolean,
    }
)


def _remove_obsolete_entities(hass: HomeAssistant, install_ids: list[str]) -> None:
    """Drop the single/dual tariff select: Jullix has no such setting."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    for install_id in install_ids:
        entity_id = registry.async_get_entity_id(
            "select", DOMAIN, f"{DOMAIN}_{install_id}_tariff_select"
        )
        if entity_id:
            registry.async_remove(entity_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """1.2: usage statistics are opt-in, so the old default of on no longer counts."""
    if entry.version > 1:
        return False
    if entry.minor_version < 2:
        # All entries at once: one that is set up first must not still see another on.
        for other in hass.config_entries.async_entries(DOMAIN):
            if other.minor_version < 2:
                hass.config_entries.async_update_entry(
                    other, options={**other.options, OPTION_ENABLE_CENSUS: False}
                )
        from .census import async_forget_consent

        await async_forget_consent(hass)
        hass.config_entries.async_update_entry(entry, minor_version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Jullix from a config entry."""
    from .charger_prefs_store import ChargerPrefsStore
    from .coordinator import JullixDataUpdateCoordinator
    from .entity_discovery import JullixEntityDiscovery
    from .repairs import JullixRepairsManager
    from .session_history import SessionHistoryRecorder

    hass.data.setdefault(DOMAIN, {})
    meta = hass.data[DOMAIN].setdefault("_meta", {"loaded_entries": 0})

    api_token = entry.data.get(CONF_API_TOKEN)
    install_ids = entry.data.get(CONF_INSTALL_IDS, [])
    if not api_token or not install_ids:
        _LOGGER.error("Missing API token or installation IDs")
        return False

    api_client = JullixApiClient(api_token)
    options = entry.options or {}
    update_interval = options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL)

    session_hist: SessionHistoryRecorder | None = None
    if options.get(OPTION_ENABLE_SESSION_HISTORY, False):
        session_hist = SessionHistoryRecorder(hass, entry.entry_id)
        await session_hist.async_load()

    coordinator = JullixDataUpdateCoordinator(
        hass=hass,
        api_client=api_client,
        install_ids=install_ids,
        update_interval=update_interval,
        local_host=entry.data.get(CONF_LOCAL_HOST),
        use_local=options.get(OPTION_USE_LOCAL, False),
        enable_cost=options.get(OPTION_ENABLE_COST, False),
        enable_statistics=options.get(OPTION_ENABLE_STATISTICS, False),
        enable_insights=options.get(OPTION_ENABLE_INSIGHTS, True),
        enable_events=options.get(OPTION_ENABLE_EVENTS, True),
        enable_adaptive_polling=options.get(OPTION_ENABLE_ADAPTIVE_POLLING, False),
        enable_charger_session=options.get(OPTION_ENABLE_CHARGER_SESSION, True),
        session_history=session_hist,
        on_auth_error=lambda: entry.async_start_reauth(hass),
    )

    coordinator.charger_prefs_store = ChargerPrefsStore(hass, entry.entry_id)
    coordinator.charger_prefs = await coordinator.charger_prefs_store.async_load()

    repairs = JullixRepairsManager(hass, entry.entry_id)
    entity_discovery = JullixEntityDiscovery()
    coordinator.attach_entry_context(entry.entry_id, repairs, entity_discovery)

    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # Home Assistant retries the setup with new clients.
        await coordinator.async_shutdown()
        await api_client.close()
        raise

    hass.data[DOMAIN][entry.entry_id] = {
        "coordinator": coordinator,
        "api_client": api_client,
        "install_ids": install_ids,
        "local_host": entry.data.get(CONF_LOCAL_HOST),
        "repairs": repairs,
        "entity_discovery": entity_discovery,
        "session_history": session_hist,
        "charger_control": options.get(OPTION_ENABLE_CHARGER_CONTROL, True),
    }

    _remove_obsolete_entities(hass, install_ids)

    # Register hub devices before platforms so child DeviceInfo can use via_device_id.
    from .device_helpers import register_hub_device

    for install_id in install_ids:
        snap = coordinator.data.get(install_id)
        install_name = (
            snap.installation_display_name(install_id) if snap else str(install_id)
        )
        register_hub_device(
            hass,
            config_entry_id=entry.entry_id,
            install_id=str(install_id),
            install_name=install_name,
        )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    for install_id in install_ids:
        snap = coordinator.data.get(install_id)
        if snap:
            entity_discovery.mark_initial(install_id, snap)
    entity_discovery.finalize_initial()

    _register_services(hass)
    meta["loaded_entries"] = int(meta.get("loaded_entries", 0)) + 1

    from .census import async_sync_census

    await async_sync_census(hass)

    return True


def _register_services(hass: HomeAssistant) -> None:
    """Register domain services once."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_CHARGER_CONTROL):
        return

    async def charger_control_handler(call: ServiceCall) -> None:
        await _handle_set_charger_control(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_CHARGER_CONTROL,
        charger_control_handler,
        schema=SCHEMA_SET_CHARGER_CONTROL,
    )

    async def run_algorithm_handler(call: ServiceCall) -> None:
        await _handle_run_algorithm_hourly(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_RUN_ALGORITHM_HOURLY,
        run_algorithm_handler,
        schema=SCHEMA_RUN_ALGORITHM_HOURLY,
    )

    async def assign_session_handler(call: ServiceCall) -> None:
        await _handle_assign_chargersession(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_ASSIGN_CHARGERSESSION,
        assign_session_handler,
        schema=SCHEMA_ASSIGN_CHARGERSESSION,
    )

    async def update_tariff_handler(call: ServiceCall) -> None:
        await _handle_update_tariff(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_TARIFF,
        update_tariff_handler,
        schema=SCHEMA_UPDATE_TARIFF,
    )

    async def force_algorithm_handler(call: ServiceCall) -> None:
        await _handle_force_algorithm_command(hass, call)

    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_FORCE_ALGORITHM_COMMAND,
        force_algorithm_handler,
        schema=SCHEMA_FORCE_ALGORITHM_COMMAND,
    )


def _unregister_services_if_last(hass: HomeAssistant) -> None:
    """Remove domain services when the last config entry unloads."""
    meta = hass.data.get(DOMAIN, {}).get("_meta", {})
    if int(meta.get("loaded_entries", 0)) > 0:
        return
    for service in ALL_SERVICES:
        if hass.services.has_service(DOMAIN, service):
            hass.services.async_remove(DOMAIN, service)


def _entry_data_for_installation(
    hass: HomeAssistant, call: ServiceCall
) -> tuple[str, dict[str, Any]]:
    """Validate the call's installation_id and return it with its entry data."""
    installation_id = call.data["installation_id"]
    _validate_installation_id(hass, installation_id)
    for data in hass.data.get(DOMAIN, {}).values():
        if (
            isinstance(data, dict)
            and installation_id in (data.get("install_ids") or [])
            and data.get("api_client")
        ):
            return installation_id, data
    raise HomeAssistantError(
        f"No Jullix config entry found for installation_id {installation_id}"
    )


async def _async_call_api(data: dict[str, Any], call: Any) -> None:
    """Run an API write and refresh the coordinator."""
    await async_write(call)
    if coordinator := data.get("coordinator"):
        await coordinator.async_request_refresh()


async def _handle_set_charger_control(hass: HomeAssistant, call: ServiceCall) -> None:
    """Handle set_charger_control service call."""
    installation_id, data = _entry_data_for_installation(hass, call)
    if not data.get("charger_control", True):
        raise ServiceValidationError(
            "Charger controls are turned off in the options of the Jullix integration."
        )
    charger_mac = normalize_charger_mac(call.data["charger_mac"])
    enabled = call.data.get("enabled")
    mode = call.data.get("mode")
    overrides = {
        key: call.data[key]
        for key in ("max_power", "energy_to_charge", "car_id")
        if call.data.get(key) is not None
    }
    if enabled is None and mode is None and not overrides:
        raise ServiceValidationError(
            "set_charger_control requires at least one of: enabled, mode, max_power, "
            "energy_to_charge, car_id"
        )

    coordinator = data["coordinator"]
    if enabled is False:
        mode, overrides = CHARGER_MODE_OFF, {}
    elif enabled is None and mode is None:
        state = charger_state(coordinator.data.get(installation_id), charger_mac)
        if state.active_mode is None:
            raise ServiceValidationError(
                "The charger is not charging. Pass a mode, or enabled: true, together "
                "with max_power, energy_to_charge or car_id."
            )
    await async_set_charger_mode(
        coordinator,
        data["api_client"],
        installation_id,
        charger_mac,
        mode,
        **overrides,
    )


async def _handle_run_algorithm_hourly(hass: HomeAssistant, call: ServiceCall) -> None:
    """Handle run_algorithm_hourly service call."""
    installation_id, data = _entry_data_for_installation(hass, call)
    await _async_call_api(
        data, data["api_client"].run_algorithm_hourly(installation_id)
    )


async def _handle_assign_chargersession(hass: HomeAssistant, call: ServiceCall) -> None:
    """Handle assign_chargersession service call: assign a car to a session."""
    _installation_id, data = _entry_data_for_installation(hass, call)
    payload = {
        "session_id": call.data["session_id"],
        "car_id": call.data["car_id"],
    }
    await _async_call_api(data, data["api_client"].assign_chargersession(payload))


async def _handle_update_tariff(hass: HomeAssistant, call: ServiceCall) -> None:
    """Reject update_tariff: the API has no tariff code that can be switched.

    ``PUT /tariff/{install_id}`` rewrites the prices of an existing contract, which
    Jullix advises against because past costs are recalculated from it.
    """
    _validate_installation_id(hass, call.data["installation_id"])
    raise ServiceValidationError(
        "jullix.update_tariff is no longer supported: Jullix has no single/dual tariff "
        "setting. Add a new tariff with its start date in the Jullix portal under "
        "Configuratie > Algemeen > Tarief."
    )


async def _handle_force_algorithm_command(hass: HomeAssistant, call: ServiceCall) -> None:
    """Handle force_algorithm_command service call (administrators only)."""
    installation_id, data = _entry_data_for_installation(hass, call)
    payload = {
        api_key: call.data[key]
        for key, api_key in (
            ("command", "custom_command"),
            ("command_value", "custom_command_value"),
            ("inverter_power", "manual_inverter_power"),
            ("curtail_power", "manual_curtail_power"),
            ("charger_current", "manual_charger_current"),
            ("charger_three_phase", "manual_charger_threePhase"),
        )
        if call.data.get(key) is not None
    }
    if not payload:
        raise ServiceValidationError(
            "force_algorithm_command needs a command or a manual setting"
        )
    if ("custom_command" in payload) != ("custom_command_value" in payload):
        raise ServiceValidationError(
            "command and command_value must be provided together"
        )
    await _async_call_api(
        data, data["api_client"].force_algorithm_command(installation_id, payload)
    )


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for the config entry (no sensitive data)."""
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    options = dict(entry.options) if entry.options else {}
    local_host = entry.data.get(CONF_LOCAL_HOST)
    use_local_opt = bool(options.get(OPTION_USE_LOCAL, False))

    if not isinstance(entry_data, dict):
        return {
            "config_entry_id": entry.entry_id,
            "loaded": False,
            "connection_mode": "unknown",
            "api_status": "unknown",
            "options_effective": {**options, "local_host_configured": bool(local_host)},
        }

    if local_host and use_local_opt:
        connection_mode = "cloud_with_local_merge"
    elif local_host:
        connection_mode = "cloud_local_configured"
    else:
        connection_mode = "cloud"

    coordinator = entry_data.get("coordinator")
    last_errors = (
        dict(getattr(coordinator, "last_installation_errors", {}))
        if coordinator
        else {}
    )
    last_ok = bool(getattr(coordinator, "last_update_success", False))
    api_status = "ok" if last_ok and not last_errors else "degraded" if last_ok else "error"

    result: dict[str, Any] = {
        "config_entry_id": entry.entry_id,
        "installation_ids": list(entry_data.get("install_ids", [])),
        "local_host_configured": bool(entry_data.get("local_host")),
        "connection_mode": connection_mode,
        "api_status": api_status,
        "options": options,
        "options_effective": {**options, "local_host_configured": bool(local_host)},
    }

    if coordinator:
        inst_summary: dict[str, Any] = {}
        installations_resolved: list[dict[str, str]] = []
        data = getattr(coordinator, "data", None) or {}
        for iid, snap in data.items():
            if hasattr(snap, "chargers"):
                inst_summary[iid] = {
                    "chargers": len(snap.chargers),
                    "plugs": len(snap.plugs),
                    "battery_units": len(snap.battery_slots),
                }
            if hasattr(snap, "installation_display_name"):
                installations_resolved.append(
                    {
                        "installation_id": iid,
                        "display_name": snap.installation_display_name(iid),
                    }
                )
        result["coordinator"] = {
            "last_update_success": coordinator.last_update_success,
            "last_update_time": (
                coordinator.last_update_time.isoformat()
                if coordinator.last_update_time
                else None
            ),
            "last_installation_errors": {k: str(v) for k, v in last_errors.items()},
            "installation_snapshot_summary": inst_summary,
        }
        result["installations_resolved"] = installations_resolved

    return result


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry, device: dr.DeviceEntry
) -> dict[str, Any]:
    """Return diagnostics for a Jullix device (no secrets)."""
    entry_data = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    if not isinstance(entry_data, dict):
        return {"loaded": False}

    coordinator = entry_data.get("coordinator")
    if not coordinator:
        return {"loaded": False}

    install_id = _install_id_for_device(device, entry.data.get(CONF_INSTALL_IDS, []))
    if not install_id:
        return {"device": device.name, "installation_id": None}

    snap = coordinator.data.get(install_id) if coordinator.data else None
    result: dict[str, Any] = {
        "installation_id": install_id,
        "device_name": device.name,
        "connection_mode": _connection_mode(entry),
        "last_update_success": coordinator.last_update_success,
        "refresh_sequence": getattr(coordinator, "_refresh_seq", None),
        "extended_poll_interval": 3,
    }
    if install_id in coordinator.last_installation_errors:
        result["last_error"] = str(coordinator.last_installation_errors[install_id])
    if snap:
        result["snapshot_summary"] = {
            "chargers": len(snap.chargers),
            "plugs": len(snap.plugs),
            "battery_units": len(snap.battery_slots),
            "energy_totals": {
                "grid_import_kwh": snap.energy_totals.grid_import_kwh,
                "grid_export_kwh": snap.energy_totals.grid_export_kwh,
                "solar_production_kwh": snap.energy_totals.solar_production_kwh,
            },
        }
    return result


def _install_id_for_device(
    device: dr.DeviceEntry, install_ids: list[str]
) -> str | None:
    """Resolve installation id from hub or child device identifiers."""
    for ident in device.identifiers:
        if ident[0] != DOMAIN:
            continue
        value = ident[1]
        if value in install_ids:
            return value
        for iid in install_ids:
            if value.startswith(f"{iid}_"):
                return iid
    return None


def _connection_mode(entry: ConfigEntry) -> str:
    options = entry.options or {}
    local_host = entry.data.get(CONF_LOCAL_HOST)
    use_local = bool(options.get(OPTION_USE_LOCAL, False))
    if local_host and use_local:
        return "cloud_with_local_merge"
    if local_host:
        return "cloud_local_configured"
    return "cloud"


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the stored charger preferences together with the config entry."""
    from .charger_prefs_store import ChargerPrefsStore

    await ChargerPrefsStore(hass, entry.entry_id).async_remove()

    from .census import async_remove_census_entry

    await async_remove_census_entry(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        entry_data = hass.data[DOMAIN].get(entry.entry_id)
        if isinstance(entry_data, dict):
            coordinator = entry_data.get("coordinator")
            if coordinator and hasattr(coordinator, "async_shutdown"):
                await coordinator.async_shutdown()
            api_client = entry_data.get("api_client")
            if api_client and hasattr(api_client, "close"):
                await api_client.close()
            repairs = entry_data.get("repairs")
            if repairs and hasattr(repairs, "async_clear_all"):
                repairs.async_clear_all()
        hass.data[DOMAIN].pop(entry.entry_id, None)
        meta = hass.data[DOMAIN].get("_meta", {})
        meta["loaded_entries"] = max(0, int(meta.get("loaded_entries", 0)) - 1)
        _unregister_services_if_last(hass)
        from .census import async_unload_census_if_last

        await async_unload_census_if_last(hass)
    return unload_ok

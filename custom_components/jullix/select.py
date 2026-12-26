"""Jullix select platform: charger mode, charger car and smart plug operation."""

from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, OPTION_ENABLE_CHARGER_CONTROL, OPTION_ENABLE_PLUG_CONTROL
from .controls import (
    CHARGER_MODES,
    PLUG_OPERATIONS,
    async_set_charger_mode,
    async_write,
    charger_prefs,
    charger_state,
    plug_operation,
    plug_operation_options,
    plug_sources,
)
from .coordinator import JullixDataUpdateCoordinator
from .device_helpers import device_info_charger, device_info_plug
from .models import JullixInstallationSnapshot
from .sensors.base import get_installation_snapshot


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: Any,
) -> None:
    """Set up Jullix select entities from a config entry."""
    data = hass.data[DOMAIN].get(entry.entry_id)
    if not data:
        return

    coordinator: JullixDataUpdateCoordinator = data["coordinator"]
    api_client = data["api_client"]
    options = entry.options or {}
    enable_charger = options.get(OPTION_ENABLE_CHARGER_CONTROL, True)
    enable_plug = options.get(OPTION_ENABLE_PLUG_CONTROL, True)

    def build(install_id: str, snap: JullixInstallationSnapshot) -> list[SelectEntity]:
        return _select_entities(
            coordinator, api_client, install_id, snap, enable_charger, enable_plug
        )

    entities: list[SelectEntity] = []
    for install_id in data["install_ids"]:
        entities.extend(
            build(install_id, get_installation_snapshot(coordinator, install_id))
        )

    if entity_discovery := data.get("entity_discovery"):
        entity_discovery.register_platform("select", build, async_add_entities)

    async_add_entities(entities)


def _select_entities(
    coordinator: JullixDataUpdateCoordinator,
    api_client: Any,
    install_id: str,
    snap: JullixInstallationSnapshot,
    enable_charger: bool,
    enable_plug: bool,
) -> list[SelectEntity]:
    install_name = snap.installation_display_name(install_id)
    entities: list[SelectEntity] = []
    for ch in snap.chargers if enable_charger else ():
        model = ch.raw.get("model") or ch.raw.get("type")
        device_info = device_info_charger(
            install_id,
            install_name,
            ch.mac,
            ch.display_name,
            model=str(model) if model is not None else None,
            hass=coordinator.hass,
        )
        entities.append(
            JullixChargerModeSelect(
                coordinator=coordinator,
                api_client=api_client,
                install_id=install_id,
                mac=ch.mac,
                unique_id=f"{install_id}_charger_{ch.mac}_mode",
                name="Mode",
                device_info=device_info,
                translation_key="charger_mode",
            )
        )
        if snap.charger_cars_by_mac.get(ch.mac):
            entities.append(
                JullixChargerCarSelect(
                    coordinator=coordinator,
                    api_client=api_client,
                    install_id=install_id,
                    mac=ch.mac,
                    unique_id=f"{install_id}_charger_{ch.mac}_car",
                    name="Car",
                    device_info=device_info,
                    translation_key="charger_car",
                )
            )
    for plug in snap.plugs if enable_plug else ():
        model = plug.raw.get("model") or plug.raw.get("type")
        entities.append(
            JullixPlugOperationSelect(
                coordinator=coordinator,
                api_client=api_client,
                install_id=install_id,
                mac=plug.mac,
                unique_id=f"{install_id}_plug_{plug.mac}_operation",
                name="Operation",
                device_info=device_info_plug(
                    install_id,
                    install_name,
                    plug.mac,
                    plug.display_name,
                    model=str(model) if model is not None else None,
                    hass=coordinator.hass,
                ),
                translation_key="plug_operation",
            )
        )
    return entities


class JullixSelect(CoordinatorEntity[JullixDataUpdateCoordinator], SelectEntity):
    """Base class for selects that belong to one charger or plug."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        api_client: Any,
        install_id: str,
        mac: str,
        unique_id: str,
        name: str,
        *,
        device_info: DeviceInfo,
        translation_key: str,
    ) -> None:
        """Initialize the select."""
        super().__init__(coordinator)
        self._api_client = api_client
        self._install_id = install_id
        self._mac = mac
        self._attr_unique_id = f"{DOMAIN}_{unique_id}"
        self._attr_name = name
        self._attr_translation_key = translation_key
        self._attr_device_info = device_info
        self._update_from_snapshot()

    @property
    def _snap(self) -> JullixInstallationSnapshot:
        return get_installation_snapshot(self.coordinator, self._install_id)

    def _update_from_snapshot(self) -> None:
        """Set _attr_* from the coordinator snapshot."""
        raise NotImplementedError

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_from_snapshot()
        super()._handle_coordinator_update()


class JullixChargerModeSelect(JullixSelect):
    """Charging mode (eco, turbo, max, block).

    While charging is off this shows the mode that switching it on would use.
    """

    _attr_options = CHARGER_MODES

    def _update_from_snapshot(self) -> None:
        state = charger_state(self._snap, self._mac)
        prefs = charger_prefs(self.coordinator, self._mac)
        self._attr_current_option = state.active_mode or prefs.mode or state.default_mode

    async def async_select_option(self, option: str) -> None:
        """Start charging in the selected mode."""
        await async_set_charger_mode(
            self.coordinator, self._api_client, self._install_id, self._mac, option
        )


class JullixChargerCarSelect(JullixSelect):
    """Car that the charging session is assigned to."""

    def _update_from_snapshot(self) -> None:
        self._ids: dict[str, str] = {}
        for car in self._snap.charger_cars_by_mac.get(self._mac, ()):
            car_id = str(car["id"])
            name = str(car.get("name") or car_id)
            self._ids[f"{name} ({car_id})" if name in self._ids else name] = car_id
        self._attr_options = list(self._ids)
        selected = (
            charger_prefs(self.coordinator, self._mac).car_id
            or charger_state(self._snap, self._mac).car_id
        )
        self._attr_current_option = next(
            (label for label, car_id in self._ids.items() if car_id == selected), None
        )

    async def async_select_option(self, option: str) -> None:
        """Use this car; a running session is reassigned immediately."""
        if option not in self._ids:
            raise ServiceValidationError(f"Unknown car: {option}")
        charger_prefs(self.coordinator, self._mac).car_id = self._ids[option]
        if mode := charger_state(self._snap, self._mac).active_mode:
            await async_set_charger_mode(
                self.coordinator, self._api_client, self._install_id, self._mac, mode
            )
            return
        self._update_from_snapshot()
        self.async_write_ha_state()


class JullixPlugOperationSelect(JullixSelect):
    """Smart plug operation: automatic (by its working mode), forced on or forced off."""

    def _update_from_snapshot(self) -> None:
        sources = plug_sources(self._snap, self._mac)
        plug_mode = next((s["mode"] for s in sources if s.get("mode")), None)
        self._attr_options = plug_operation_options(plug_mode)
        operation = plug_operation(*sources)
        self._attr_current_option = operation if operation in self._attr_options else None

    async def async_select_option(self, option: str) -> None:
        """Send the operation to the plug."""
        await async_write(
            self._api_client.set_plug_control(
                self._mac, {"cmd": PLUG_OPERATIONS[option]}
            )
        )
        await self.coordinator.async_request_refresh()

"""Jullix switch platform for charger and plug control."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .controls import (
    CHARGER_MODE_OFF,
    PLUG_OFF,
    PLUG_ON,
    async_set_charger_mode,
    async_write,
    charger_state,
    plug_is_on,
    plug_sources,
)
from .const import DOMAIN, OPTION_ENABLE_CHARGER_CONTROL, OPTION_ENABLE_PLUG_CONTROL
from .device_helpers import device_info_charger, device_info_plug, device_info_hub
from .coordinator import JullixDataUpdateCoordinator
from .sensors.base import get_installation_snapshot
from .models import JullixInstallationSnapshot

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: Any,
) -> None:
    """Set up Jullix switches from a config entry."""
    data = hass.data[DOMAIN].get(entry.entry_id)
    if not data:
        return

    coordinator: JullixDataUpdateCoordinator = data["coordinator"]
    api_client = data["api_client"]
    install_ids: list[str] = data["install_ids"]
    options = entry.options or {}

    enable_charger = options.get(OPTION_ENABLE_CHARGER_CONTROL, True)
    enable_plug = options.get(OPTION_ENABLE_PLUG_CONTROL, True)
    entity_discovery = data.get("entity_discovery")

    entities: list[SwitchEntity] = []
    for install_id in install_ids:
        snap = get_installation_snapshot(coordinator, install_id)
        install_name = snap.installation_display_name(install_id)

        if enable_charger:
            for i, ch in enumerate(snap.chargers):
                model = ch.raw.get("model") or ch.raw.get("type")
                if model is not None:
                    model = str(model)
                ch_dev = device_info_charger(
                    install_id,
                    install_name,
                    ch.mac,
                    ch.display_name,
                    model=model, hass=coordinator.hass)
                entities.append(
                    JullixChargerSwitch(
                        coordinator=coordinator,
                        api_client=api_client,
                        install_id=install_id,
                        install_name=install_name,
                        charger_index=i,
                        charger_mac=ch.mac,
                        unique_id=f"{install_id}_charger_{ch.mac}_switch",
                        name="Charging",
                        device_info=ch_dev,
                        translation_key="charger_charging",
                    )
                )

        if enable_plug:
            for i, plug in enumerate(snap.plugs):
                model = plug.raw.get("model") or plug.raw.get("type")
                if model is not None:
                    model = str(model)
                plug_dev = device_info_plug(
                    install_id,
                    install_name,
                    plug.mac,
                    plug.display_name,
                    model=model, hass=coordinator.hass)
                entities.append(
                    JullixPlugSwitch(
                        coordinator=coordinator,
                        api_client=api_client,
                        install_id=install_id,
                        install_name=install_name,
                        plug_index=i,
                        plug_mac=plug.mac,
                        unique_id=f"{install_id}_plug_{plug.mac}_switch",
                        name="Switch",
                        device_info=plug_dev,
                        translation_key="plug_switch",
                    )
                )

    if entity_discovery:
        entity_discovery.register_platform(
            "switch",
            lambda iid, snap: _discovered_switch_entities(
                coordinator, api_client, iid, snap, enable_charger, enable_plug
            ),
            async_add_entities,
        )

    async_add_entities(entities)


def _discovered_switch_entities(
    coordinator: JullixDataUpdateCoordinator,
    api_client: Any,
    install_id: str,
    snap: JullixInstallationSnapshot,
    enable_charger: bool,
    enable_plug: bool,
) -> list[SwitchEntity]:
    install_name = snap.installation_display_name(install_id)
    entities: list[SwitchEntity] = []
    if enable_charger:
        for i, ch in enumerate(snap.chargers):
            model = ch.raw.get("model") or ch.raw.get("type")
            if model is not None:
                model = str(model)
            ch_dev = device_info_charger(
                install_id,
                install_name,
                ch.mac,
                ch.display_name,
                model=str(model) if model else None,
                hass=coordinator.hass,
            )
            entities.append(
                JullixChargerSwitch(
                    coordinator=coordinator,
                    api_client=api_client,
                    install_id=install_id,
                    install_name=install_name,
                    charger_index=i,
                    charger_mac=ch.mac,
                    unique_id=f"{install_id}_charger_{ch.mac}_switch",
                    name="Charging",
                    device_info=ch_dev,
                    translation_key="charger_charging",
                )
            )
    if enable_plug:
        for i, plug in enumerate(snap.plugs):
            model = plug.raw.get("model") or plug.raw.get("type")
            plug_dev = device_info_plug(
                install_id,
                install_name,
                plug.mac,
                plug.display_name,
                model=str(model) if model else None,
                hass=coordinator.hass,
            )
            entities.append(
                JullixPlugSwitch(
                    coordinator=coordinator,
                    api_client=api_client,
                    install_id=install_id,
                    install_name=install_name,
                    plug_index=i,
                    plug_mac=plug.mac,
                    unique_id=f"{install_id}_plug_{plug.mac}_switch",
                    name="Switch",
                    device_info=plug_dev,
                    translation_key="plug_switch",
                )
            )
    return entities


class JullixSwitch(CoordinatorEntity[JullixDataUpdateCoordinator], SwitchEntity):
    """Base class for Jullix switches."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        api_client: Any,
        install_id: str,
        install_name: str,
        unique_id: str,
        name: str,
        *,
        device_info: DeviceInfo | None = None,
        translation_key: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize the switch."""
        super().__init__(coordinator)
        self._api_client = api_client
        self._install_id = install_id
        self._install_name = install_name
        self._attr_unique_id = f"{DOMAIN}_{unique_id}"
        # A name set here would take precedence over the translated one.
        if translation_key is not None:
            self._attr_translation_key = translation_key
        else:
            self._attr_name = name
        self._attr_device_info = device_info or device_info_hub(
            install_id, install_name, hass=coordinator.hass)


class JullixChargerSwitch(JullixSwitch):
    """Switch for charger enable/disable."""

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        api_client: Any,
        install_id: str,
        install_name: str,
        charger_index: int,
        charger_mac: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        """Initialize the charger switch."""
        super().__init__(
            coordinator=coordinator,
            api_client=api_client,
            install_id=install_id,
            install_name=install_name,
            unique_id=unique_id,
            name=name,
            **kwargs,
        )
        self._charger_index = charger_index
        self._charger_mac = charger_mac

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        state = charger_state(snap, self._charger_mac)
        if state.mode is not None:
            self._attr_is_on = state.active_mode is not None
        else:
            sources = [c.raw for c in snap.chargers if c.mac == self._charger_mac]
            sources.extend(snap.charger_detail_rows[self._charger_index :][:1])
            self._attr_is_on = any(_is_enabled(src) for src in sources)
        super()._handle_coordinator_update()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Resume charging in the last used (or default) mode."""
        await async_set_charger_mode(
            self.coordinator, self._api_client, self._install_id, self._charger_mac, None
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Stop charging."""
        await async_set_charger_mode(
            self.coordinator,
            self._api_client,
            self._install_id,
            self._charger_mac,
            CHARGER_MODE_OFF,
        )


class JullixPlugSwitch(JullixSwitch):
    """Switch for smart plug on/off."""

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        api_client: Any,
        install_id: str,
        install_name: str,
        plug_index: int,
        plug_mac: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        """Initialize the plug switch."""
        super().__init__(
            coordinator=coordinator,
            api_client=api_client,
            install_id=install_id,
            install_name=install_name,
            unique_id=unique_id,
            name=name,
            **kwargs,
        )
        self._plug_index = plug_index
        self._plug_mac = plug_mac

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_is_on = plug_is_on(*plug_sources(snap, self._plug_mac))
        super()._handle_coordinator_update()

    async def _send(self, command: int) -> None:
        await async_write(
            self._api_client.set_plug_control(self._plug_mac, {"cmd": command})
        )
        await self.coordinator.async_request_refresh()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Force the plug on."""
        await self._send(PLUG_ON)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Force the plug off."""
        await self._send(PLUG_OFF)


def _is_enabled(obj: dict[str, Any]) -> bool:
    """Fallback on/off state for chargers that do not report a mode."""
    if obj.get("active") is True:
        return True
    if obj.get("enabled") is True:
        return True
    if obj.get("on") is True:
        return True
    if str(obj.get("state") or "").lower() in ("on", "charging", "enabled"):
        return True
    if str(obj.get("status") or "").lower() in ("on", "charging", "enabled"):
        return True
    if obj.get("plug_state") is True:
        return True
    return False

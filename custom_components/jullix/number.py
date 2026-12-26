"""Jullix number platform: max-mode power and block-mode energy per charger."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, OPTION_ENABLE_CHARGER_CONTROL
from .controls import async_set_charger_mode, charger_prefs, charger_state
from .coordinator import JullixDataUpdateCoordinator
from .device_helpers import device_info_charger
from .models import JullixInstallationSnapshot
from .sensors.base import get_installation_snapshot

CHARGER_MAX_POWER_MIN = 1.4
CHARGER_MAX_POWER_MAX = 22.0
CHARGER_MAX_POWER_STEP = 0.2
CHARGER_ENERGY_MIN = 1
CHARGER_ENERGY_MAX = 150


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: Any,
) -> None:
    """Set up Jullix number entities from a config entry."""
    data = hass.data[DOMAIN].get(entry.entry_id)
    if not data:
        return

    coordinator: JullixDataUpdateCoordinator = data["coordinator"]
    api_client = data["api_client"]
    options = entry.options or {}
    enable_charger = options.get(OPTION_ENABLE_CHARGER_CONTROL, True)

    def build(install_id: str, snap: JullixInstallationSnapshot) -> list[NumberEntity]:
        if not enable_charger:
            return []
        return _number_entities(coordinator, api_client, install_id, snap)

    entities: list[NumberEntity] = []
    for install_id in data["install_ids"]:
        entities.extend(
            build(install_id, get_installation_snapshot(coordinator, install_id))
        )

    if entity_discovery := data.get("entity_discovery"):
        entity_discovery.register_platform("number", build, async_add_entities)

    async_add_entities(entities)


def _number_entities(
    coordinator: JullixDataUpdateCoordinator,
    api_client: Any,
    install_id: str,
    snap: JullixInstallationSnapshot,
) -> list[NumberEntity]:
    install_name = snap.installation_display_name(install_id)
    entities: list[NumberEntity] = []
    for ch in snap.chargers:
        model = ch.raw.get("model") or ch.raw.get("type")
        device_info = device_info_charger(
            install_id,
            install_name,
            ch.mac,
            ch.display_name,
            model=str(model) if model is not None else None,
            hass=coordinator.hass,
        )
        for cls, suffix, name, translation_key in (
            (JullixChargerMaxPowerNumber, "max_power", "Max power", "charger_max_power"),
            (
                JullixChargerEnergyNumber,
                "energy_to_charge",
                "Energy to charge",
                "charger_energy_to_charge",
            ),
        ):
            entities.append(
                cls(
                    coordinator=coordinator,
                    api_client=api_client,
                    install_id=install_id,
                    charger_mac=ch.mac,
                    unique_id=f"{install_id}_charger_{ch.mac}_{suffix}",
                    name=name,
                    device_info=device_info,
                    translation_key=translation_key,
                )
            )
    return entities


class JullixChargerNumber(CoordinatorEntity[JullixDataUpdateCoordinator], NumberEntity):
    """A setting that belongs to one charging mode.

    While that mode is running a change is sent immediately. Otherwise it is kept and
    used when the mode is started, so that moving a slider never starts charging.
    """

    _attr_has_entity_name = True
    _mode: str
    _field: str

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        api_client: Any,
        install_id: str,
        charger_mac: str,
        unique_id: str,
        name: str,
        *,
        device_info: DeviceInfo,
        translation_key: str,
    ) -> None:
        """Initialize the number."""
        super().__init__(coordinator)
        self._api_client = api_client
        self._install_id = install_id
        self._charger_mac = charger_mac
        self._attr_unique_id = f"{DOMAIN}_{unique_id}"
        self._attr_name = name
        self._attr_translation_key = translation_key
        self._attr_device_info = device_info
        self._update_from_snapshot()

    def _default(self, state: Any) -> float | None:
        return None

    def _update_from_snapshot(self) -> None:
        state = charger_state(
            get_installation_snapshot(self.coordinator, self._install_id),
            self._charger_mac,
        )
        running = getattr(state, self._field) if state.active_mode == self._mode else None
        self._attr_native_value = (
            running
            or getattr(charger_prefs(self.coordinator, self._charger_mac), self._field)
            or self._default(state)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_from_snapshot()
        super()._handle_coordinator_update()

    async def async_set_native_value(self, value: float) -> None:
        """Store the value and apply it when its mode is running."""
        setattr(charger_prefs(self.coordinator, self._charger_mac), self._field, value)
        state = charger_state(
            get_installation_snapshot(self.coordinator, self._install_id),
            self._charger_mac,
        )
        if state.active_mode == self._mode:
            await async_set_charger_mode(
                self.coordinator,
                self._api_client,
                self._install_id,
                self._charger_mac,
                self._mode,
                **{self._field: value},
            )
            return
        self._update_from_snapshot()
        self.async_write_ha_state()


class JullixChargerMaxPowerNumber(JullixChargerNumber):
    """Charging power (kW) for max mode."""

    _attr_native_min_value = CHARGER_MAX_POWER_MIN
    _attr_native_max_value = CHARGER_MAX_POWER_MAX
    _attr_native_step = CHARGER_MAX_POWER_STEP
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_mode = NumberMode.SLIDER
    _mode = "max"
    _field = "max_power"

    def _default(self, state: Any) -> float | None:
        return state.default_max_power


class JullixChargerEnergyNumber(JullixChargerNumber):
    """Energy (kWh) to charge in block mode."""

    _attr_native_min_value = CHARGER_ENERGY_MIN
    _attr_native_max_value = CHARGER_ENERGY_MAX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_mode = NumberMode.BOX
    _mode = "block"
    _field = "energy_to_charge"

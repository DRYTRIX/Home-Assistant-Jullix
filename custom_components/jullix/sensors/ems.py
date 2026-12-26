"""EMS mode, optimizer mode, monthly peak, gas / water and plug mode sensors."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import UnitOfPower, UnitOfVolume

from ..controls import plug_sources
from ..coordinator import JullixDataUpdateCoordinator
from ..device_helpers import device_info_grid, device_info_plug, device_info_system
from ..models import JullixInstallationSnapshot
from ..models.util import power_value_to_watts, safe_int
from .base import JullixSensor, get_installation_snapshot

# `mode` in the power summary -> state.
EMS_MODES = {
    "algo": "optimizer",
    "idle": "idle",
    "balancing": "balancing",
    "peakshaving": "peak_shaving",
    "force_charge": "force_charge",
    "ev_charging": "ev_charging",
    "ev_charging_block": "ev_charging_block",
    "algo_dyn_imbalance": "optimizer_imbalance",
}

# https://wiki.jullix.be/doku.php?id=nl:optimizer:monitoring:schedule
OPTIMIZER_MODES = {
    0: "balancing",
    1: "export_only",
    2: "discharge",
    3: "charge",
    4: "curtailment",
    5: "curtailment",
    6: "curtailment",
    7: "peak_shaving",
    10: "no_export",
    11: "charge_no_export",
    12: "import_only",
    13: "no_charge_no_export",
    14: "charge_import_only",
}
# Listed by the algorithm/mode endpoint as the modes that limit PV production.
_CURTAILMENT_MODES = {4, 5, 6, 10, 12, 13, 14}

PLUG_MODES = ["monitoring", "eco", "boiler", "smart", "dynamic"]


def _captar_peak_watts(snap: JullixInstallationSnapshot) -> float | None:
    data = snap.captar_summary
    return power_value_to_watts(data.get("captar_max")) if isinstance(data, dict) else None


def _optimizer_mode_number(snap: JullixInstallationSnapshot) -> int | None:
    data = snap.algorithm_mode
    return safe_int(data.get("mode")) if isinstance(data, dict) else None


def create_ems_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> list[JullixSensor]:
    """Create the installation-level sensors for which there is data."""
    snap = get_installation_snapshot(coordinator, install_id)
    system = device_info_system(install_id, install_name, hass=coordinator.hass)
    grid = device_info_grid(install_id, install_name, hass=coordinator.hass)
    specs: list[tuple[bool, type[JullixSensor], str, str, Any]] = [
        (
            snap.power_summary.extra.get("mode") is not None,
            JullixEmsModeSensor,
            "ems_mode",
            "EMS mode",
            system,
        ),
        (
            _optimizer_mode_number(snap) is not None,
            JullixOptimizerModeSensor,
            "optimizer_mode",
            "Optimizer mode",
            system,
        ),
        (
            _captar_peak_watts(snap) is not None,
            JullixMonthlyPeakSensor,
            "captar_monthly_peak",
            "Monthly peak",
            grid,
        ),
        # Meters without a gas or water connection report 0.
        (bool(snap.grid_detail.total("gas")), JullixGasSensor, "gas", "Gas", grid),
        (bool(snap.grid_detail.total("water")), JullixWaterSensor, "water", "Water", grid),
    ]
    return [
        cls(
            coordinator=coordinator,
            install_id=install_id,
            install_name=install_name,
            unique_id=f"{install_id}_{key}",
            name=name,
            device_info=device,
            translation_key=key,
        )
        for present, cls, key, name, device in specs
        if present
    ]


def create_plug_mode_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
    *,
    snap: JullixInstallationSnapshot | None = None,
) -> list[JullixSensor]:
    """Working mode per smart plug."""
    snap = snap or get_installation_snapshot(coordinator, install_id)
    entities: list[JullixSensor] = []
    for plug in snap.plugs:
        if plug.raw.get("mode") is None:
            continue
        model = plug.raw.get("model") or plug.raw.get("type")
        entities.append(
            JullixPlugModeSensor(
                coordinator=coordinator,
                install_id=install_id,
                install_name=install_name,
                plug_mac=plug.mac,
                unique_id=f"{install_id}_plug_{plug.mac}_mode",
                name="Working mode",
                device_info=device_info_plug(
                    install_id,
                    install_name,
                    plug.mac,
                    plug.display_name,
                    model=str(model) if model is not None else None,
                    hass=coordinator.hass,
                ),
                translation_key="plug_mode",
            )
        )
    return entities


class JullixEmsModeSensor(JullixSensor):
    """What the energy management system is doing right now."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(EMS_MODES.values())

    def _update_from_snapshot(self) -> None:
        extra = get_installation_snapshot(
            self.coordinator, self._install_id
        ).power_summary.extra
        self._attr_native_value = EMS_MODES.get(str(extra.get("mode")))
        status = extra.get("optimizer_status")
        self._attr_extra_state_attributes = (
            {"optimizer_status": status} if status is not None else {}
        )


class JullixOptimizerModeSensor(JullixSensor):
    """Optimizer regulation mode planned for the current hour or quarter."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(dict.fromkeys(OPTIMIZER_MODES.values()))

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        number = _optimizer_mode_number(snap)
        if number is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            return
        self._attr_native_value = OPTIMIZER_MODES.get(number)
        self._attr_extra_state_attributes = {
            "mode_number": number,
            "curtailment": number in _CURTAILMENT_MODES,
            "interval_start": snap.algorithm_mode.get("interval_start"),
            "interval_minutes": snap.algorithm_mode.get("interval_minutes"),
        }


class JullixMonthlyPeakSensor(JullixSensor):
    """Highest quarter-hour import this month: the basis of the capacity tariff."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = _captar_peak_watts(snap)
        data = snap.captar_summary
        self._attr_extra_state_attributes = (
            {"peak_time": data.get("captar_max_time")} if isinstance(data, dict) else {}
        )


class _MeterVolumeSensor(JullixSensor):
    """Cumulative meter reading (m³) from the grid detail endpoint."""

    _attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2
    _key: str

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = snap.grid_detail.total(self._key)


class JullixGasSensor(_MeterVolumeSensor):
    """Gas meter reading."""

    _attr_device_class = SensorDeviceClass.GAS
    _key = "gas"


class JullixWaterSensor(_MeterVolumeSensor):
    """Water meter reading."""

    _attr_device_class = SensorDeviceClass.WATER
    _key = "water"


class JullixPlugModeSensor(JullixSensor):
    """Working mode that is configured for a smart plug."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = PLUG_MODES

    def __init__(self, *, plug_mac: str, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._plug_mac = plug_mac

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        mode = next(
            (s["mode"] for s in plug_sources(snap, self._plug_mac) if s.get("mode")), None
        )
        self._attr_native_value = mode if mode in PLUG_MODES else None

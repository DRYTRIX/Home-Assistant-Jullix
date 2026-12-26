"""Summary power, solar/home detail, metering, plugs, statistics, weather, tariff."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.util import dt as dt_util

from ..coordinator import JullixDataUpdateCoordinator
from ..device_helpers import (
    device_info_home_consumption,
    device_info_plug,
    device_info_power_overview,
    device_info_solar,
    device_info_system,
)
from ..models import JullixInstallationSnapshot
from ..models.util import (
    extract_plug_energy_total_kwh,
    extract_statistics_total_kwh,
    flatten_statistics_period,
    safe_float,
    statistics_periods,
    truncate_state,
)
from .base import JullixSensor, get_installation_snapshot

_SUMMARY_LINES: dict[str, tuple[str, str]] = {
    "grid": ("Grid import", "summary_grid_import"),
    "solar": ("Solar production", "summary_solar_production"),
    "home": ("Home consumption", "summary_home_consumption"),
    "battery": ("Battery power", "summary_battery_power"),
    "car": ("Car charging power", "summary_car_power"),
    "plug": ("Smart plugs power", "summary_plug_power"),
    "heatpump": ("Heat pump power", "summary_heatpump_power"),
}


def _metering_channel_is_energy(channel: dict[str, Any]) -> bool:
    """Infer whether a metering channel is cumulative energy (kWh) vs power (W)."""
    unit = str(channel.get("unit", "")).lower().replace(" ", "")
    if "kwh" in unit or "mwh" in unit:
        return True
    if unit.endswith("wh") and "kw" not in unit:
        return True
    power_v = channel.get("power")
    energy_v = channel.get("energy")
    if energy_v is not None and power_v is None:
        return True
    if "kw" in unit and "h" not in unit:
        return False
    if unit in ("w", "watt", "watts", "kw"):
        return False
    return False


def create_summary_power_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> list[JullixSensor]:
    """Summary line powers (grid/solar/home/battery from summary endpoint)."""
    snap = get_installation_snapshot(coordinator, install_id)
    entities: list[JullixSensor] = []
    power_dev = device_info_power_overview(install_id, install_name, hass=coordinator.hass)
    options = snap.power_summary.extra.get("options")
    options = options if isinstance(options, dict) else {}
    absent = {
        key
        for key, flag in (("car", "no_charger"), ("plug", "no_plug"))
        if options.get(flag) is True
    }
    for key, (label, tkey) in _SUMMARY_LINES.items():
        val = snap.power_summary.power_watts(key)
        if key in absent:
            continue
        if val is not None or key in ("grid", "solar", "home", "battery"):
            entities.append(
                JullixSummaryLinePowerSensor(
                    coordinator=coordinator,
                    install_id=install_id,
                    install_name=install_name,
                    key=key,
                    unique_id=f"{install_id}_summary_{key}",
                    name=label,
                    device_info=power_dev,
                    translation_key=tkey,
                )
            )
    return entities


def create_solar_home_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> list[JullixSensor]:
    snap = get_installation_snapshot(coordinator, install_id)
    entities: list[JullixSensor] = []
    if snap.solar_detail.power_watts() is not None:
        entities.append(
            JullixSolarHomePowerSensor(
                coordinator=coordinator,
                install_id=install_id,
                install_name=install_name,
                source="solar",
                unique_id=f"{install_id}_solar_power",
                name="Solar power",
                device_info=device_info_solar(install_id, install_name, hass=coordinator.hass),
                translation_key="detail_solar_power",
            )
        )
    if snap.energy_totals.solar_production_kwh is not None:
        entities.append(
            JullixSolarProductionEnergySensor(
                coordinator=coordinator,
                install_id=install_id,
                install_name=install_name,
                unique_id=f"{install_id}_solar_energy_production",
                name="Solar production energy",
                device_info=device_info_solar(install_id, install_name, hass=coordinator.hass),
                translation_key="solar_production_energy",
            )
        )
    if snap.home_detail.power_watts() is not None:
        entities.append(
            JullixSolarHomePowerSensor(
                coordinator=coordinator,
                install_id=install_id,
                install_name=install_name,
                source="home",
                unique_id=f"{install_id}_home_power",
                name="Consumption power",
                device_info=device_info_home_consumption(install_id, install_name, hass=coordinator.hass),
                translation_key="detail_home_power",
            )
        )
    return entities


def create_metering_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> list[JullixSensor]:
    snap = get_installation_snapshot(coordinator, install_id)
    entities: list[JullixSensor] = []
    sys_dev = device_info_system(install_id, install_name, hass=coordinator.hass)
    for i, ch in enumerate(snap.metering.channels):
        ch_id = ch.get("id", ch.get("channel_id", str(i)))
        val = ch.get("value", ch.get("power", ch.get("energy")))
        if safe_float(val) is not None:
            entities.append(
                JullixMeteringSensor(
                    coordinator=coordinator,
                    install_id=install_id,
                    install_name=install_name,
                    channel_id=str(ch_id),
                    unique_id=f"{install_id}_metering_{ch_id}",
                    name=f"Meter {ch_id}",
                    device_info=sys_dev,
                    is_energy_channel=_metering_channel_is_energy(ch),
                )
            )
    return entities


def create_plug_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
    *,
    snap: JullixInstallationSnapshot | None = None,
) -> list[JullixSensor]:
    snap = snap or get_installation_snapshot(coordinator, install_id)
    entities: list[JullixSensor] = []
    for plug in snap.plugs:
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
            JullixPlugSensor(
                coordinator=coordinator,
                install_id=install_id,
                install_name=install_name,
                plug_index=plug.index,
                plug_mac=plug.mac,
                unique_id=f"{install_id}_plug_{plug.mac}",
                name="Power",
                device_info=plug_dev,
                translation_key="plug_power",
            )
        )
        plug_kwh = snap.energy_totals.plug_energy_kwh_by_mac.get(plug.mac)
        if plug_kwh is not None:
            entities.append(
                JullixPlugEnergySensor(
                    coordinator=coordinator,
                    install_id=install_id,
                    install_name=install_name,
                    plug_mac=plug.mac,
                    unique_id=f"{install_id}_plug_{plug.mac}_energy",
                    name="Energy",
                    device_info=plug_dev,
                    translation_key="plug_energy",
                )
            )
    return entities


def maybe_plug_energy_today_entity(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> JullixSensor | None:
    snap = get_installation_snapshot(coordinator, install_id)
    if not snap.plugs and snap.plug_energy_today_raw is None:
        return None
    return JullixPlugEnergyTodaySensor(
        coordinator=coordinator,
        install_id=install_id,
        install_name=install_name,
        unique_id=f"{install_id}_plug_energy_today",
        name="Plug energy today",
        device_info=device_info_system(install_id, install_name, hass=coordinator.hass),
        translation_key="plug_energy_today",
    )


def create_statistics_entities(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> list[JullixSensor]:
    snap = get_installation_snapshot(coordinator, install_id)
    entities: list[JullixSensor] = []
    sys_dev = device_info_system(install_id, install_name, hass=coordinator.hass)
    stat_specs = (
        ("statistics_energy_daily", "Energy daily", "statistics_energy_daily"),
        ("statistics_energy_monthly", "Energy monthly", "statistics_energy_monthly"),
        ("statistics_energy_yearly", "Energy yearly", "statistics_energy_yearly"),
    )
    for key, label, tkey in stat_specs:
        raw = getattr(snap, key, None)
        if raw is not None:
            entities.append(
                JullixStatisticsSensor(
                    coordinator=coordinator,
                    install_id=install_id,
                    install_name=install_name,
                    data_key=key,
                    unique_id=f"{install_id}_{key}",
                    name=label,
                    device_info=sys_dev,
                    translation_key=tkey,
                )
            )
    return entities


def maybe_weather_alarm_entity(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> JullixSensor | None:
    snap = get_installation_snapshot(coordinator, install_id)
    if snap.weather_alarm is None:
        return None
    sys_dev = device_info_system(install_id, install_name, hass=coordinator.hass)
    return JullixWeatherAlarmSensor(
        coordinator=coordinator,
        install_id=install_id,
        install_name=install_name,
        unique_id=f"{install_id}_weather_alarm",
        name="Weather alarm",
        device_info=sys_dev,
        translation_key="weather_alarm",
    )


def maybe_tariff_entity(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> JullixSensor | None:
    snap = get_installation_snapshot(coordinator, install_id)
    if snap.tariff is None:
        return None
    sys_dev = device_info_system(install_id, install_name, hass=coordinator.hass)
    return JullixTariffSensor(
        coordinator=coordinator,
        install_id=install_id,
        install_name=install_name,
        unique_id=f"{install_id}_tariff",
        name="Tariff",
        device_info=sys_dev,
        translation_key="tariff",
    )


def maybe_algorithm_entity(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> JullixSensor | None:
    snap = get_installation_snapshot(coordinator, install_id)
    if snap.algorithm_overview is None:
        return None
    sys_dev = device_info_system(install_id, install_name, hass=coordinator.hass)
    return JullixAlgorithmOverviewSensor(
        coordinator=coordinator,
        install_id=install_id,
        install_name=install_name,
        unique_id=f"{install_id}_algorithm_overview",
        name="Optimization",
        device_info=sys_dev,
        translation_key="optimization",
    )


def maybe_weather_forecast_entity(
    coordinator: JullixDataUpdateCoordinator,
    install_id: str,
    install_name: str,
) -> JullixSensor | None:
    snap = get_installation_snapshot(coordinator, install_id)
    if snap.weather_forecast is None:
        return None
    sys_dev = device_info_system(install_id, install_name, hass=coordinator.hass)
    return JullixWeatherForecastSensor(
        coordinator=coordinator,
        install_id=install_id,
        install_name=install_name,
        unique_id=f"{install_id}_weather_forecast",
        name="Weather",
        device_info=sys_dev,
        translation_key="weather_forecast",
    )


class JullixSummaryLinePowerSensor(JullixSensor):
    """One summary powers.* line (W)."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        install_id: str,
        install_name: str,
        key: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            coordinator,
            install_id,
            install_name,
            unique_id,
            name,
            **kwargs,
        )
        self._key = key

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = snap.power_summary.power_watts(self._key)


class JullixSolarHomePowerSensor(JullixSensor):
    """Solar or home detail power (W)."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        install_id: str,
        install_name: str,
        source: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            coordinator,
            install_id,
            install_name,
            unique_id,
            name,
            **kwargs,
        )
        self._source = source

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        if self._source == "solar":
            self._attr_native_value = snap.solar_detail.power_watts()
        else:
            self._attr_native_value = snap.home_detail.power_watts()


class JullixSolarProductionEnergySensor(JullixSensor):
    """Cumulative solar production (kWh)."""

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = snap.energy_totals.solar_production_kwh


class JullixPlugEnergySensor(JullixSensor):
    """Per-plug cumulative energy (kWh)."""

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        install_id: str,
        install_name: str,
        plug_mac: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            coordinator,
            install_id,
            install_name,
            unique_id,
            name,
            **kwargs,
        )
        self._plug_mac = plug_mac

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = snap.energy_totals.plug_energy_kwh_by_mac.get(
            self._plug_mac
        )


class JullixMeteringSensor(JullixSensor):
    """Metering channel."""

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        install_id: str,
        install_name: str,
        channel_id: str,
        unique_id: str,
        name: str,
        *,
        is_energy_channel: bool,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            coordinator,
            install_id,
            install_name,
            unique_id,
            name,
            **kwargs,
        )
        self._channel_id = channel_id
        if is_energy_channel:
            self._attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_state_class = SensorStateClass.TOTAL_INCREASING
            self._attr_suggested_display_precision = 2
        else:
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_state_class = SensorStateClass.MEASUREMENT
            self._attr_suggested_display_precision = 2

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = snap.metering.channel_value_by_id(
            self._channel_id
        )


class JullixPlugSensor(JullixSensor):
    """Smart plug power (W)."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        install_id: str,
        install_name: str,
        plug_index: int,
        plug_mac: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            coordinator,
            install_id,
            install_name,
            unique_id,
            name,
            **kwargs,
        )
        self._plug_index = plug_index
        self._plug_mac = plug_mac

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = snap.plug_power_watts(self._plug_index)


class JullixPlugEnergyTodaySensor(JullixSensor):
    """Installation plug energy today (kWh)."""

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        kwh = snap.plug_energy_today_kwh
        if kwh is None:
            kwh = extract_plug_energy_total_kwh(snap.plug_energy_today_raw)
        self._attr_native_value = kwh


def _unwrap_tariff_payload(tariff: Any) -> Any:
    """Unwrap {status, tariff: {...}} envelopes from the tariff API."""
    if isinstance(tariff, dict) and isinstance(tariff.get("tariff"), dict):
        return tariff["tariff"]
    return tariff


def _tariff_state(tariff: Any) -> str | None:
    """Human-readable tariff state, truncated for HA."""
    tariff = _unwrap_tariff_payload(tariff)
    if isinstance(tariff, dict):
        for key in ("name", "description", "tariff_name", "tariff_type"):
            val = tariff.get(key)
            if val is not None:
                return truncate_state(val)
        return truncate_state(tariff)
    if tariff is not None:
        return truncate_state(tariff)
    return None


def _parse_weather_row_time(value: Any) -> datetime | None:
    """Parse a weather row timestamp to aware datetime."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    if isinstance(value, str):
        parsed = dt_util.parse_datetime(value)
        if parsed is None:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    return None


def _weather_from_hourly_list(rows: list[Any]) -> tuple[Any, dict[str, Any]]:
    """Pick latest hourly weather row with time <= now; return state + attrs."""
    now = dt_util.utcnow()
    best: dict[str, Any] | None = None
    best_ts: datetime | None = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        ts = _parse_weather_row_time(row.get("time"))
        if ts is None or ts > now:
            continue
        if best_ts is None or ts >= best_ts:
            best = row
            best_ts = ts
    if best is None:
        # Fall back to last dict row if none are in the past
        for row in reversed(rows):
            if isinstance(row, dict):
                best = row
                break
    if best is None:
        return None, {}
    data = best.get("data") if isinstance(best.get("data"), dict) else best
    if not isinstance(data, dict):
        return truncate_state(data), {}
    state = data.get("temperature_2m", data.get("temperature"))
    attrs: dict[str, Any] = {}
    for src, dest in (
        ("cloud_cover", "cloud"),
        ("cloud", "cloud"),
        ("precipitation", "precipitation"),
        ("relative_humidity_2m", "humidity"),
        ("humidity", "humidity"),
        ("wind_speed_10m", "wind"),
        ("wind", "wind"),
        ("shortwave_radiation", "radiation"),
        ("radiation", "radiation"),
    ):
        if src in data and dest not in attrs:
            attrs[dest] = data.get(src)
    if best_ts is not None:
        attrs["time"] = best_ts.isoformat()
    return (truncate_state(state) if state is not None else None), attrs


class JullixTariffSensor(JullixSensor):
    """Active tariff name."""

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        self._attr_native_value = _tariff_state(snap.tariff)
        tariff = _unwrap_tariff_payload(snap.tariff)
        self._attr_extra_state_attributes = (
            {k: v for k, v in tariff.items() if v is not None}
            if isinstance(tariff, dict)
            else {}
        )


class JullixAlgorithmOverviewSensor(JullixSensor):
    """Optimization overview state."""

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        overview = snap.algorithm_overview
        if isinstance(overview, dict):
            self._attr_native_value = truncate_state(
                overview.get("status", overview.get("state", overview))
            )
        elif overview is not None:
            self._attr_native_value = truncate_state(overview)
        else:
            self._attr_native_value = None


class JullixWeatherForecastSensor(JullixSensor):
    """Weather forecast summary (current hourly temperature when list-shaped)."""

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        weather = snap.weather_forecast
        # Unwrap common envelopes
        if isinstance(weather, dict):
            for key in ("forecast", "data", "hours", "hourly"):
                inner = weather.get(key)
                if isinstance(inner, list):
                    weather = inner
                    break
        if isinstance(weather, list):
            state, attrs = _weather_from_hourly_list(weather)
            self._attr_native_value = state
            self._attr_extra_state_attributes = attrs
            return
        if isinstance(weather, dict):
            self._attr_native_value = truncate_state(
                weather.get(
                    "condition",
                    weather.get(
                        "description",
                        weather.get(
                            "summary",
                            weather.get("temperature_2m", weather),
                        ),
                    ),
                )
            )
            self._attr_extra_state_attributes = {}
        elif weather is not None:
            self._attr_native_value = truncate_state(weather)
            self._attr_extra_state_attributes = {}
        else:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}


class JullixWeatherAlarmSensor(JullixSensor):
    """Weather alarm on/off + attributes."""

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        alarm = snap.weather_alarm
        if isinstance(alarm, list) and len(alarm) > 0:
            self._attr_native_value = "on"
            self._attr_extra_state_attributes = {"alerts": alarm}
        elif isinstance(alarm, dict) and alarm:
            self._attr_native_value = "on"
            self._attr_extra_state_attributes = alarm
        elif alarm:
            self._attr_native_value = truncate_state(alarm)
            self._attr_extra_state_attributes = {}
        else:
            self._attr_native_value = "off"
            self._attr_extra_state_attributes = {}


class JullixStatisticsSensor(JullixSensor):
    """Energy statistics aggregates."""

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: JullixDataUpdateCoordinator,
        install_id: str,
        install_name: str,
        data_key: str,
        unique_id: str,
        name: str,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            coordinator,
            install_id,
            install_name,
            unique_id,
            name,
            **kwargs,
        )
        self._data_key = data_key

    def _update_from_snapshot(self) -> None:
        snap = get_installation_snapshot(self.coordinator, self._install_id)
        raw = getattr(snap, self._data_key, None)
        self._attr_native_value = extract_statistics_total_kwh(raw)
        period1, period2 = statistics_periods(raw)
        attrs: dict[str, Any] = {}
        if period1 is not None:
            attrs.update(flatten_statistics_period(period1))
        if period2 is not None:
            for key, val in flatten_statistics_period(period2).items():
                attrs[f"previous_{key}"] = val
        self._attr_extra_state_attributes = attrs

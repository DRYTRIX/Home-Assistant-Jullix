"""Per-installation snapshot: aggregate models + local EMS merge."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .battery import (
    BatterySlot,
    backfill_battery_slot_energy,
    parse_battery_detail,
)
from .energy_totals import EnergyTotalsSnapshot, build_energy_totals
from .local_ems import LocalEmsSnapshot, parse_local_ems
from .charger import ChargerDevice, parse_charger_control_payload, parse_chargers_list
from .costs import CostSavingsSnapshot, CostTotalSnapshot
from .util import safe_float, unwrap_key
from .plug import PlugDevice, parse_plug_energy_today, parse_plugs_list
from .summary import (
    GridDetailSnapshot,
    MeteringSnapshot,
    PowerSummarySnapshot,
    SolarHomeSnapshot,
)


@dataclass(frozen=True)
class RawInstallFetches:
    """Raw API fragments before parsing (coordinator fills this)."""

    power_summary: Any = None
    detail_battery: Any = None
    detail_solar: Any = None
    detail_grid: Any = None
    detail_home: Any = None
    detail_plug: Any = None
    detail_charger: Any = None
    detail_metering: Any = None
    chargers_response: Any = None
    charger_control_by_mac: dict[str, Any] | None = None
    plugs_response: Any = None
    plug_energy_today: Any = None
    battery_energy_history: Any = None
    cost_savings: Any = None
    cost_total: Any = None
    weather_alarm: Any = None
    statistics_energy_daily: Any = None
    statistics_energy_monthly: Any = None
    statistics_energy_yearly: Any = None
    algorithm_overview: Any = None
    tariff: Any = None
    weather_forecast: Any = None
    cost_hourly_price: Any = None
    chargersession_raw: Any = None
    installation_meta: Any = None
    charger_status_by_mac: dict[str, Any] | None = None
    charger_events_by_mac: dict[str, Any] | None = None
    charger_energies_by_mac: dict[str, Any] | None = None
    plug_energy_by_mac: dict[str, Any] | None = None
    algorithm_settings: Any = None
    algorithm_results: Any = None
    algorithm_usage: Any = None
    algorithm_pvpredict: Any = None
    algorithm_mode: Any = None
    captar_summary: Any = None
    charger_cars_by_mac: dict[str, Any] | None = None


@dataclass(frozen=True)
class JullixInstallationSnapshot:
    """Normalized state for one installation (entities read this only)."""

    power_summary: PowerSummarySnapshot
    grid_detail: GridDetailSnapshot
    solar_detail: SolarHomeSnapshot
    home_detail: SolarHomeSnapshot
    metering: MeteringSnapshot
    metering_source_dict: dict[str, Any]
    battery_slots: tuple[BatterySlot, ...]
    chargers: tuple[ChargerDevice, ...]
    charger_control: dict[str, dict[str, Any]]
    charger_detail_rows: tuple[dict[str, Any], ...]
    plugs: tuple[PlugDevice, ...]
    plug_detail_rows: tuple[dict[str, Any], ...]
    plug_energy_today_raw: Any
    plug_energy_today_kwh: float | None
    cost_savings: CostSavingsSnapshot
    cost_total: CostTotalSnapshot
    weather_alarm: Any
    statistics_energy_daily: Any
    statistics_energy_monthly: Any
    statistics_energy_yearly: Any
    algorithm_overview: Any
    tariff: Any
    weather_forecast: Any
    cost_hourly_price: Any
    chargersession_raw: Any
    installation_meta: Any
    charger_status_by_mac: dict[str, Any]
    charger_events_by_mac: dict[str, Any]
    charger_energies_by_mac: dict[str, Any]
    algorithm_settings: Any
    algorithm_results: Any
    algorithm_usage: Any
    algorithm_pvpredict: Any
    energy_totals: EnergyTotalsSnapshot
    local_ems: LocalEmsSnapshot
    algorithm_mode: Any = None
    captar_summary: Any = None
    charger_cars_by_mac: dict[str, tuple[dict[str, Any], ...]] = field(default_factory=dict)

    def installation_display_name(self, install_id: str) -> str:
        meta = self.installation_meta
        if isinstance(meta, dict):
            for key in ("name", "title", "label", "display_name"):
                val = meta.get(key)
                if val:
                    return str(val)
        return f"Installation {install_id[:8]}"

    # --- Charger / plug power for sensors (index-based) ---

    def charger_power_watts(self, index: int) -> float | None:
        from .util import power_value_to_watts

        if 0 <= index < len(self.chargers):
            ch = self.chargers[index].raw
            val = ch.get("power", ch.get("current_power"))
            pw = power_value_to_watts(val)
            if pw is not None:
                return pw
            # Known charger with no session / empty power → 0 W
            if "power" in ch or "current_power" in ch or val is None:
                # Prefer summary car line when single charger and available
                if len(self.chargers) == 1:
                    summary = self.power_summary.power_watts("car")
                    if summary is not None:
                        return summary
                return 0.0
        if 0 <= index < len(self.charger_detail_rows):
            ch = self.charger_detail_rows[index]
            val = ch.get("power", ch.get("current_power"))
            pw = power_value_to_watts(val)
            if pw is not None:
                return pw
            return 0.0
        if len(self.chargers) == 1:
            return self.power_summary.power_watts("car")
        return None

    def plug_power_watts(self, index: int) -> float | None:
        from .util import power_value_to_watts

        if 0 <= index < len(self.plugs):
            p = self.plugs[index].raw
            val = p.get("power", p.get("current_power"))
            pw = power_value_to_watts(val)
            if pw is not None:
                return pw
        if 0 <= index < len(self.plug_detail_rows):
            p = self.plug_detail_rows[index]
            val = p.get("power", p.get("current_power"))
            return power_value_to_watts(val)
        return None

    def cost_float(self, key: str) -> float | None:
        return self.cost_savings.float_field(key)

    def chargers_as_dicts(self) -> list[dict[str, Any]]:
        return [c.as_dict() for c in self.chargers]

    def plugs_as_dicts(self) -> list[dict[str, Any]]:
        return [p.as_dict() for p in self.plugs]


def _unwrap(raw: Any) -> Any:
    if isinstance(raw, dict) and "data" in raw:
        return raw.get("data", raw)
    return raw


def _detail_list_to_rows(detail: Any) -> tuple[dict[str, Any], ...]:
    if isinstance(detail, list):
        return tuple(d for d in detail if isinstance(d, dict))
    if isinstance(detail, dict):
        return (detail,)
    return ()


def _with_plug_lifetime_totals(
    totals: EnergyTotalsSnapshot, plugs: tuple[PlugDevice, ...]
) -> EnergyTotalsSnapshot:
    """Prefer the lifetime counter in the plug list over the per-day history sum."""
    by_mac = dict(totals.plug_energy_kwh_by_mac)
    for plug in plugs:
        lifetime = safe_float(plug.raw.get("energy"))
        if lifetime is not None:
            by_mac[plug.mac] = lifetime
    return replace(totals, plug_energy_kwh_by_mac=by_mac)


def build_installation_snapshot(raw: RawInstallFetches) -> JullixInstallationSnapshot:
    """Build snapshot from coordinator raw fetch bundle."""
    ps = PowerSummarySnapshot.from_api(raw.power_summary)

    bat_detail = _unwrap(raw.detail_battery)
    battery_slots = parse_battery_detail(bat_detail)
    battery_slots = backfill_battery_slot_energy(
        battery_slots, raw.battery_energy_history
    )

    solar_unwrapped = _unwrap(raw.detail_solar)
    solar_detail = SolarHomeSnapshot.from_solar_api(solar_unwrapped)

    grid_unwrapped = _unwrap(raw.detail_grid)
    grid_detail = (
        GridDetailSnapshot.from_api(grid_unwrapped)
        if isinstance(grid_unwrapped, dict)
        else GridDetailSnapshot.empty()
    )

    home_unwrapped = _unwrap(raw.detail_home)
    home_detail = SolarHomeSnapshot.from_home_api(home_unwrapped)

    met_unwrapped = _unwrap(raw.detail_metering)
    metering_src: dict[str, Any] = (
        dict(met_unwrapped) if isinstance(met_unwrapped, dict) else {}
    )
    metering = MeteringSnapshot.from_api(metering_src)

    plug_rows_raw = _unwrap(raw.detail_plug)
    plug_detail_rows = _detail_list_to_rows(plug_rows_raw)

    charger_rows_raw = _unwrap(raw.detail_charger)
    charger_detail_rows = _detail_list_to_rows(charger_rows_raw)

    chargers = parse_chargers_list(raw.chargers_response)

    ctrl_in = raw.charger_control_by_mac or {}
    charger_control: dict[str, dict[str, Any]] = {}
    for mac, payload in ctrl_in.items():
        parsed = parse_charger_control_payload(payload)
        if parsed:
            charger_control[str(mac)] = parsed

    plugs = parse_plugs_list(raw.plugs_response)

    plug_raw, plug_kwh = parse_plug_energy_today(raw.plug_energy_today)

    cost_savings = CostSavingsSnapshot.from_api(raw.cost_savings)
    cost_total = CostTotalSnapshot.from_api(raw.cost_total)

    w_alarm = unwrap_key(raw.weather_alarm, "meteo_alerts")
    stats_d = _unwrap(raw.statistics_energy_daily)
    stats_m = _unwrap(raw.statistics_energy_monthly)
    stats_y = _unwrap(raw.statistics_energy_yearly)
    algo = _unwrap(raw.algorithm_overview)
    tariff = _unwrap(raw.tariff)
    weather_f = _unwrap(raw.weather_forecast)
    hourly = _unwrap(raw.cost_hourly_price)
    cs_raw = _unwrap(raw.chargersession_raw)
    inst_meta = unwrap_key(raw.installation_meta, "installation")
    algo_settings = _unwrap(raw.algorithm_settings)
    algo_results = _unwrap(raw.algorithm_results)
    algo_usage = _unwrap(raw.algorithm_usage)
    algo_pvpredict = _unwrap(raw.algorithm_pvpredict)

    energy_totals = build_energy_totals(
        metering_src=metering_src,
        metering_channels=metering.channels,
        statistics_daily=stats_d,
        charger_energies_by_mac=dict(raw.charger_energies_by_mac or {}),
        plug_energy_by_mac=dict(raw.plug_energy_by_mac or {}),
        solar_detail_raw=solar_detail.raw,
        grid_detail_raw=grid_detail.raw,
    )
    energy_totals = _with_plug_lifetime_totals(energy_totals, plugs)

    charger_cars: dict[str, tuple[dict[str, Any], ...]] = {}
    for mac, payload in (raw.charger_cars_by_mac or {}).items():
        cars = unwrap_key(payload, "cars")
        if isinstance(cars, list):
            charger_cars[str(mac)] = tuple(
                c for c in cars if isinstance(c, dict) and c.get("id") is not None
            )

    return JullixInstallationSnapshot(
        power_summary=ps,
        grid_detail=grid_detail,
        solar_detail=solar_detail,
        home_detail=home_detail,
        metering=metering,
        metering_source_dict=metering_src,
        battery_slots=battery_slots,
        chargers=chargers,
        charger_control=charger_control,
        charger_detail_rows=charger_detail_rows,
        plugs=plugs,
        plug_detail_rows=plug_detail_rows,
        plug_energy_today_raw=plug_raw,
        plug_energy_today_kwh=plug_kwh,
        cost_savings=cost_savings,
        cost_total=cost_total,
        weather_alarm=w_alarm,
        statistics_energy_daily=stats_d,
        statistics_energy_monthly=stats_m,
        statistics_energy_yearly=stats_y,
        algorithm_overview=algo,
        tariff=tariff,
        weather_forecast=weather_f,
        cost_hourly_price=hourly,
        chargersession_raw=cs_raw,
        installation_meta=inst_meta,
        charger_status_by_mac=dict(raw.charger_status_by_mac or {}),
        charger_events_by_mac=dict(raw.charger_events_by_mac or {}),
        charger_energies_by_mac=dict(raw.charger_energies_by_mac or {}),
        algorithm_settings=algo_settings,
        algorithm_results=algo_results,
        algorithm_usage=algo_usage,
        algorithm_pvpredict=algo_pvpredict,
        energy_totals=energy_totals,
        algorithm_mode=_unwrap(raw.algorithm_mode),
        captar_summary=_unwrap(raw.captar_summary),
        charger_cars_by_mac=charger_cars,
        local_ems=LocalEmsSnapshot.empty(),
    )


def merge_local_snapshot(
    platform: JullixInstallationSnapshot,
    local_data: dict[str, Any],
) -> JullixInstallationSnapshot:
    """Merge Jullix-Direct local EMS payloads into platform snapshot."""
    if not local_data:
        return platform

    metering_src = dict(platform.metering_source_dict)
    if local_data.get("meter"):
        metering_src.update(local_data["meter"])
    metering = MeteringSnapshot.from_api(metering_src)

    solar = platform.solar_detail
    if local_data.get("solar"):
        solar = SolarHomeSnapshot.from_solar_api(local_data["solar"])

    battery_slots = platform.battery_slots
    if local_data.get("battery"):
        parsed = parse_battery_detail(_unwrap(local_data["battery"]))
        if parsed:
            battery_slots = parsed

    charger_detail_rows = platform.charger_detail_rows
    if local_data.get("charger"):
        loc = local_data["charger"]
        if isinstance(loc, list) and loc:
            charger_detail_rows = tuple(d for d in loc if isinstance(d, dict))
        elif isinstance(loc, dict):
            charger_detail_rows = (loc,)

    plug_detail_rows = platform.plug_detail_rows
    if local_data.get("plug"):
        loc = local_data["plug"]
        if isinstance(loc, list) and loc:
            plug_detail_rows = tuple(d for d in loc if isinstance(d, dict))
        elif isinstance(loc, dict):
            plug_detail_rows = (loc,)

    energy_totals = build_energy_totals(
        metering_src=metering_src,
        metering_channels=metering.channels,
        statistics_daily=platform.statistics_energy_daily,
        charger_energies_by_mac=platform.charger_energies_by_mac,
        plug_energy_by_mac={},
        solar_detail_raw=solar.raw,
        local_meter_solar=local_data,
        grid_detail_raw=platform.grid_detail.raw,
    )
    # The local API has no plug history: keep the totals from the cloud.
    energy_totals = replace(
        energy_totals,
        plug_energy_kwh_by_mac=platform.energy_totals.plug_energy_kwh_by_mac,
    )

    return replace(
        platform,
        metering=metering,
        metering_source_dict=metering_src,
        solar_detail=solar,
        battery_slots=battery_slots,
        charger_detail_rows=charger_detail_rows,
        plug_detail_rows=plug_detail_rows,
        energy_totals=energy_totals,
        local_ems=parse_local_ems(local_data),
    )

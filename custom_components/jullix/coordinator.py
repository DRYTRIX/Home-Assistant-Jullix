"""Data update coordinator for Jullix integration."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Coroutine
from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Callable

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import JullixApiClient, JullixAuthError
from .const import (
    ADAPTIVE_ACTIVE_BATTERY_ABS_W,
    ADAPTIVE_ACTIVE_GRID_ABS_W,
    ADAPTIVE_FAST_POLL_SECONDS,
    CHARGER_ACTIVE_POWER_W,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)
from .events import detect_and_fire_events, edge_state_from_snapshot
from .features import run_extended_this_refresh
from .models import (
    JullixInstallationSnapshot,
    RawInstallFetches,
    build_installation_snapshot,
    merge_local_snapshot,
)
from .models.charger import parse_chargers_list
from .models.energy_totals import EnergyTotalsSnapshot
from .models.plug import parse_plugs_list
from .runtime_state import InstallEdgeState, InstallRuntimeMetrics

_LOGGER = logging.getLogger(__name__)

_DETAIL_TYPES = ("battery", "solar", "grid", "home", "plug", "charger", "metering")
_FETCH_CONCURRENCY = 4
# How long a refresh waits for an endpoint that can stall for a minute.
_SLOW_FETCH_WAIT_S = 10


def _keep_known_totals(
    fresh: EnergyTotalsSnapshot, prev: EnergyTotalsSnapshot
) -> EnergyTotalsSnapshot:
    """Use fresh totals; keep the previous value where only an extended poll has one."""

    def pick(name: str) -> float | None:
        value = getattr(fresh, name)
        return value if value is not None else getattr(prev, name)

    return EnergyTotalsSnapshot(
        grid_import_kwh=pick("grid_import_kwh"),
        grid_export_kwh=pick("grid_export_kwh"),
        solar_production_kwh=pick("solar_production_kwh"),
        charger_energy_kwh_by_mac={
            **prev.charger_energy_kwh_by_mac,
            **fresh.charger_energy_kwh_by_mac,
        },
        plug_energy_kwh_by_mac={
            **prev.plug_energy_kwh_by_mac,
            **fresh.plug_energy_kwh_by_mac,
        },
    )


class JullixDataUpdateCoordinator(DataUpdateCoordinator[dict[str, JullixInstallationSnapshot]]):
    """Coordinator that fetches Jullix data for all configured installations."""

    def __init__(
        self,
        hass: HomeAssistant,
        api_client: JullixApiClient,
        install_ids: list[str],
        update_interval: int = DEFAULT_UPDATE_INTERVAL,
        local_host: str | None = None,
        use_local: bool = False,
        enable_cost: bool = False,
        enable_statistics: bool = False,
        enable_insights: bool = True,
        enable_events: bool = True,
        enable_adaptive_polling: bool = False,
        enable_charger_session: bool = True,
        session_history: Any = None,
        on_auth_error: Callable[[], None] | None = None,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=update_interval),
        )
        self._api_client = api_client
        self._install_ids = install_ids
        self._local_host = local_host
        self._use_local = use_local and local_host
        self._enable_cost = enable_cost
        self._enable_statistics = enable_statistics
        self._enable_insights = enable_insights
        self._enable_events = enable_events
        self._enable_adaptive_polling = enable_adaptive_polling
        self._enable_charger_session = enable_charger_session
        self._session_history = session_history
        self._on_auth_error = on_auth_error
        self._base_update_interval_seconds = int(update_interval)
        self.data: dict[str, JullixInstallationSnapshot] = {}
        self.last_installation_errors: dict[str, Exception] = {}
        self.install_metrics: dict[str, InstallRuntimeMetrics] = {}
        self._edge_state: dict[str, InstallEdgeState] = {}
        self._local_client = None
        self._sem = asyncio.Semaphore(_FETCH_CONCURRENCY)
        self._refresh_seq = 0
        self._last_good: dict[str, JullixInstallationSnapshot] = {}
        self._failing: set[str] = set()
        self._local_merge_failed = False
        self._entry_id: str | None = None
        self._repairs: Any = None
        self.entity_discovery: Any = None
        # Per-charger choices for the next session (see controls.ChargerPrefs).
        self.charger_prefs: dict[str, Any] = {}
        self.charger_prefs_store: Any = None
        self._slow_tasks: dict[str, asyncio.Task[Any]] = {}
        self._slow_results: dict[str, Any] = {}
        if self._use_local and local_host:
            from .local_client import JullixLocalClient

            self._local_client = JullixLocalClient(local_host)

    def attach_entry_context(
        self,
        entry_id: str,
        repairs_manager: Any,
        entity_discovery: Any,
    ) -> None:
        """Bind config-entry scoped helpers after coordinator creation."""
        self._entry_id = entry_id
        self._repairs = repairs_manager
        self.entity_discovery = entity_discovery

    async def _limited(self, coro: Coroutine[Any, Any, Any]) -> Any:
        async with self._sem:
            return await coro

    async def _fetch_slow(
        self, key: str, fetch: Callable[[], Coroutine[Any, Any, Any]]
    ) -> Any:
        """Fetch without letting a stalled endpoint hold up the refresh.

        A request that takes too long continues in the background. Until it is done
        the previous result is used, and a later refresh picks up the new one. Only the
        first request is waited for in full, because entities are created from it.
        """
        first = key not in self._slow_results
        task = self._slow_tasks.get(key)
        if task is None:
            task = self._slow_tasks[key] = asyncio.create_task(fetch())
        await asyncio.wait({task}, timeout=None if first else _SLOW_FETCH_WAIT_S)
        if not task.done():
            _LOGGER.debug("Still waiting for %s; using the previous result", key)
            return self._slow_results[key]
        del self._slow_tasks[key]
        self._slow_results[key] = None
        self._slow_results[key] = task.result()
        return self._slow_results[key]

    async def _async_update_data(self) -> dict[str, JullixInstallationSnapshot]:
        """Fetch data from the API for all installations."""
        self._refresh_seq += 1
        extended = run_extended_this_refresh(self._refresh_seq)
        _LOGGER.debug(
            "Coordinator refresh seq=%s extended_groups=%s",
            self._refresh_seq,
            extended,
        )

        result: dict[str, JullixInstallationSnapshot] = {}
        self.last_installation_errors.clear()
        self._local_merge_failed = False

        for install_id in self._install_ids:
            t0 = time.perf_counter()
            fetch_err: Exception | None = None
            fresh_ok = False
            try:
                snap = await self._build_snapshot_for_install(install_id, extended)
                snap = await self._merge_local(install_id, snap)
                prev = self._last_good.get(install_id)
                if prev and not extended:
                    snap = self._preserve_extended_fields(snap, prev)

                result[install_id] = snap
                self._last_good[install_id] = snap
                fresh_ok = True
                if install_id in self._failing:
                    self._failing.discard(install_id)
                    _LOGGER.info("Installation %s is updating again", install_id)
                dt_ms = (time.perf_counter() - t0) * 1000
                _LOGGER.debug(
                    "Installation %s snapshot ok in %.0f ms",
                    install_id,
                    dt_ms,
                )
                m = self.install_metrics.setdefault(install_id, InstallRuntimeMetrics())
                m.last_latency_ms = dt_ms
                m.last_success_at = dt_util.utcnow()
            except JullixAuthError as err:
                fetch_err = err
                self.last_installation_errors[install_id] = err
                self._log_failure(install_id, err)
                if prev := self._last_good.get(install_id):
                    result[install_id] = await self._merge_local(install_id, prev)
            except Exception as err:
                fetch_err = err
                self.last_installation_errors[install_id] = err
                self._log_failure(install_id, err)
                if prev := self._last_good.get(install_id):
                    result[install_id] = await self._merge_local(install_id, prev)

            if install_id in result:
                snap_final = result[install_id]
                prev_e = self._edge_state.get(install_id)
                err_e = fetch_err if not fresh_ok else None
                if self._enable_events:
                    self._edge_state[install_id] = detect_and_fire_events(
                        self.hass,
                        install_id,
                        snap_final,
                        prev_e,
                        err_e,
                    )
                elif err_e is None:
                    self._edge_state[install_id] = edge_state_from_snapshot(
                        snap_final, prev=prev_e
                    )

        auth_error = next(
            (
                err
                for err in self.last_installation_errors.values()
                if isinstance(err, JullixAuthError)
            ),
            None,
        )
        if auth_error and not result:
            # Home Assistant asks for a new token when this is raised.
            raise ConfigEntryAuthFailed(str(auth_error)) from auth_error
        if auth_error and self._on_auth_error:
            self._on_auth_error()

        if not result and self._install_ids:
            last_err = self.last_installation_errors.get(
                self._install_ids[0], Exception("No data")
            )
            _LOGGER.debug(
                "All installations failed to update: %s",
                self.last_installation_errors,
            )
            raise UpdateFailed(f"Failed to update: {last_err}") from last_err

        if self._enable_adaptive_polling:
            self._apply_adaptive_update_interval(result)

        if self._session_history and self._enable_charger_session:
            from .derived.charger_session import parse_chargersession

            for iid, snap in result.items():
                ins = parse_chargersession(snap.chargersession_raw)
                if ins and ins.session_id:
                    self.hass.async_create_task(
                        self._session_history.maybe_append(
                            iid,
                            ins.session_id,
                            {
                                "energy_kwh": ins.energy_kwh,
                                "charger_mac": ins.charger_mac,
                                "state": ins.state,
                            },
                        )
                    )

        cloud_charger_missing = self._installs_missing_cloud_chargers(result)
        if self._repairs:
            self._repairs.async_update(
                install_errors=dict(self.last_installation_errors),
                use_local=bool(self._use_local),
                local_merge_failed=self._local_merge_failed,
                cloud_charger_missing=cloud_charger_missing,
            )

        if self.entity_discovery:
            for iid, snap in result.items():
                self.entity_discovery.async_process_snapshot(iid, snap)

        return result

    def _log_failure(self, install_id: str, err: Exception) -> None:
        """Warn once per outage; the refresh repeats every minute or less."""
        _LOGGER.log(
            logging.DEBUG if install_id in self._failing else logging.WARNING,
            "Could not update installation %s: %s",
            install_id,
            err,
        )
        self._failing.add(install_id)

    async def _merge_local(
        self, install_id: str, snap: JullixInstallationSnapshot
    ) -> JullixInstallationSnapshot:
        """Add Jullix-Direct data, also to the last known data during a cloud outage."""
        if not self._local_client or install_id != self._install_ids[0]:
            return snap
        try:
            local_data = await self._local_client.get_ems_data()
        except Exception as exc:  # noqa: BLE001 - the cloud data is still usable
            self._local_merge_failed = True
            _LOGGER.debug("Local Jullix-Direct merge failed: %s", exc)
            return snap
        if not local_data:
            return snap
        merged = merge_local_snapshot(snap, local_data)
        return replace(
            merged,
            energy_totals=_keep_known_totals(merged.energy_totals, snap.energy_totals),
        )

    def _installs_missing_cloud_chargers(
        self,
        result: dict[str, JullixInstallationSnapshot],
    ) -> list[str]:
        """Installations with local/detail charger data but no cloud-controllable chargers."""
        missing: list[str] = []
        for install_id, snap in result.items():
            if snap.chargers:
                continue
            has_local = snap.local_ems.has_charger_data()
            has_detail = bool(snap.charger_detail_rows)
            if not (has_local or has_detail):
                continue
            missing.append(install_id)
            _LOGGER.warning(
                "Installation %s has charger telemetry (local=%s detail_rows=%s) "
                "but the cloud charger list is empty; charger control entities "
                "and set_charger_control will not work until Jullix exposes the "
                "charger on /api/v1/charger/installation/{id}/all",
                install_id,
                has_local,
                len(snap.charger_detail_rows),
            )
        return missing

    def _apply_adaptive_update_interval(
        self,
        result: dict[str, JullixInstallationSnapshot],
    ) -> None:
        """Shorten polling while chargers/grid/battery are active; otherwise use user interval."""
        base = max(MIN_SCAN_INTERVAL, self._base_update_interval_seconds)
        active = False
        for snap in result.values():
            for ch in snap.chargers:
                pw = snap.charger_power_watts(ch.index)
                if pw is not None and pw >= CHARGER_ACTIVE_POWER_W:
                    active = True
                    break
            gw = snap.power_summary.power_watts("grid")
            if gw is not None and abs(gw) >= ADAPTIVE_ACTIVE_GRID_ABS_W:
                active = True
            for slot in snap.battery_slots:
                bpw = slot.power_watts
                if bpw is not None and abs(bpw) >= ADAPTIVE_ACTIVE_BATTERY_ABS_W:
                    active = True
            if active:
                break
        fast = max(MIN_SCAN_INTERVAL, min(ADAPTIVE_FAST_POLL_SECONDS, base))
        seconds = fast if active else base
        new_delta = timedelta(seconds=seconds)
        if self.update_interval != new_delta:
            self.update_interval = new_delta
            _LOGGER.debug(
                "Adaptive polling: interval=%ss active=%s",
                seconds,
                active,
            )

    def _preserve_extended_fields(
        self,
        snap: JullixInstallationSnapshot,
        prev: JullixInstallationSnapshot,
    ) -> JullixInstallationSnapshot:
        """Reuse extended-tier fields from previous snapshot between extended polls."""
        return replace(
            snap,
            cost_savings=prev.cost_savings,
            cost_total=prev.cost_total,
            weather_alarm=prev.weather_alarm,
            statistics_energy_daily=prev.statistics_energy_daily,
            statistics_energy_monthly=prev.statistics_energy_monthly,
            statistics_energy_yearly=prev.statistics_energy_yearly,
            algorithm_overview=prev.algorithm_overview,
            tariff=prev.tariff,
            weather_forecast=prev.weather_forecast,
            cost_hourly_price=prev.cost_hourly_price,
            chargersession_raw=prev.chargersession_raw,
            installation_meta=prev.installation_meta,
            charger_status_by_mac=prev.charger_status_by_mac,
            charger_events_by_mac=prev.charger_events_by_mac,
            charger_energies_by_mac=prev.charger_energies_by_mac,
            algorithm_settings=prev.algorithm_settings,
            algorithm_results=prev.algorithm_results,
            algorithm_usage=prev.algorithm_usage,
            algorithm_pvpredict=prev.algorithm_pvpredict,
            algorithm_mode=prev.algorithm_mode,
            captar_summary=prev.captar_summary,
            charger_cars_by_mac=prev.charger_cars_by_mac,
            energy_totals=_keep_known_totals(snap.energy_totals, prev.energy_totals),
        )

    async def _build_snapshot_for_install(
        self,
        install_id: str,
        extended: bool,
    ) -> JullixInstallationSnapshot:
        raw = await self._fetch_raw_bundle(install_id, extended)
        return build_installation_snapshot(raw)

    async def _fetch_raw_bundle(
        self,
        install_id: str,
        extended: bool,
    ) -> RawInstallFetches:
        """Parallel core fetches; extended group when scheduled."""
        today = date.today()

        detail_coros = [
            self._limited(self._api_client.get_actual_detail(install_id, dt))
            for dt in _DETAIL_TYPES
        ]
        core_coros = [
            self._limited(self._api_client.get_power_summary(install_id)),
            *detail_coros,
            self._limited(self._api_client.get_chargers(install_id)),
            self._limited(self._api_client.get_plugs(install_id)),
            self._limited(
                self._api_client.get_history_plug_energy(
                    install_id, today.year, today.month, today.day
                )
            ),
            self._limited(
                self._api_client.get_history_battery_energy(
                    install_id, today.year, today.month, today.day
                )
            ),
        ]
        labels = [
            "power_summary",
            *_DETAIL_TYPES,
            "chargers",
            "plugs",
            "plug_energy",
            "battery_energy",
        ]

        core_results = await asyncio.gather(*core_coros, return_exceptions=True)
        if isinstance(core_results[0], Exception):
            # An outage or a rejected token. The other requests are optional, and there
            # Jullix also answers 401 when the account may not see that one endpoint.
            raise core_results[0]
        fetch: dict[str, Any] = {}
        for label, res in zip(labels, core_results):
            if isinstance(res, Exception):
                _LOGGER.debug(
                    "Fetch %s failed for %s: %s",
                    label,
                    install_id,
                    res,
                )
                fetch[label] = None
            else:
                fetch[label] = res

        chargers_raw = fetch["chargers"]
        charger_control: dict[str, Any] = {}
        if chargers_raw is not None:
            devices = parse_chargers_list(chargers_raw)
            if devices:
                ctrl_tasks = [
                    self._limited(self._api_client.get_charger_control(d.mac))
                    for d in devices
                ]
                ctrl_results = await asyncio.gather(*ctrl_tasks, return_exceptions=True)
                for d, ctrl_res in zip(devices, ctrl_results):
                    if isinstance(ctrl_res, Exception):
                        _LOGGER.debug(
                            "Charger control failed mac=%s install=%s: %s",
                            d.mac,
                            install_id,
                            ctrl_res,
                        )
                    elif ctrl_res:
                        charger_control[d.mac] = ctrl_res

        cost_savings = None
        cost_total = None
        stats_d = stats_m = stats_y = None
        weather_alarm = weather_forecast = None
        algo = tariff = None
        cost_hourly = None
        chargersession_raw = None
        installation_meta = None
        charger_status_by_mac: dict[str, Any] = {}
        charger_events_by_mac: dict[str, Any] = {}
        charger_energies_by_mac: dict[str, Any] = {}
        plug_energy_by_mac: dict[str, Any] = {}
        algorithm_settings = algorithm_results = None
        algorithm_usage = algorithm_pvpredict = None
        algorithm_mode = captar_summary = None
        charger_cars_by_mac: dict[str, Any] = {}

        if extended:
            ext_coros: list[Any] = [
                self._limited(self._api_client.get_weather_alarm(install_id)),
                self._limited(self._api_client.get_weather_forecast(install_id)),
                self._limited(self._api_client.get_algorithm_overview(install_id)),
                self._limited(self._api_client.get_tariff(install_id)),
                self._limited(self._api_client.get_installation(install_id)),
                self._limited(self._api_client.get_algorithm_settings(install_id)),
                self._limited(self._api_client.get_algorithm_results(install_id)),
                self._limited(self._api_client.get_algorithm_usage(install_id)),
                self._limited(self._api_client.get_algorithm_pvpredict(install_id)),
                self._limited(self._api_client.get_algorithm_mode(install_id)),
                self._limited(self._api_client.get_captar_summary(install_id)),
            ]
            ext_labels = [
                "weather_alarm",
                "weather_forecast",
                "algorithm",
                "tariff",
                "installation_meta",
                "algorithm_settings",
                "algorithm_results",
                "algorithm_usage",
                "algorithm_pvpredict",
                "algorithm_mode",
                "captar_summary",
            ]
            if self._enable_cost:
                ext_coros.extend(
                    [
                        self._fetch_slow(
                            f"cost_savings_{install_id}",
                            lambda: self._api_client.get_cost_savings(install_id),
                        ),
                        self._limited(
                            self._api_client.get_cost_total(
                                install_id, today.year, today.month
                            )
                        ),
                    ]
                )
                ext_labels.extend(["cost_savings", "cost_total"])
                ext_coros.append(
                    self._limited(
                        self._api_client.get_cost_hourly_price(
                            install_id, today.year, today.month, today.day
                        )
                    )
                )
                ext_labels.append("cost_hourly")
            if self._enable_charger_session:
                ext_coros.append(
                    self._limited(
                        self._api_client.get_chargersession_installation(install_id)
                    )
                )
                ext_labels.append("chargersession")
            if self._enable_statistics:
                ext_coros.extend(
                    [
                        self._limited(
                            self._api_client.get_statistics_energy_daily(install_id)
                        ),
                        self._limited(
                            self._api_client.get_statistics_energy_monthly(install_id)
                        ),
                        self._limited(
                            self._api_client.get_statistics_energy_yearly(install_id)
                        ),
                    ]
                )
                ext_labels.extend(["stats_d", "stats_m", "stats_y"])

            ext_results = await asyncio.gather(*ext_coros, return_exceptions=True)
            ext_map = dict(zip(ext_labels, ext_results))
            for key, res in ext_map.items():
                if isinstance(res, Exception):
                    _LOGGER.debug(
                        "Extended fetch %s failed for %s: %s",
                        key,
                        install_id,
                        res,
                    )
                    continue
                if key == "weather_alarm":
                    weather_alarm = res
                elif key == "weather_forecast":
                    weather_forecast = res
                elif key == "algorithm":
                    algo = res
                elif key == "tariff":
                    tariff = res
                elif key == "cost_savings":
                    cost_savings = res
                elif key == "cost_total":
                    cost_total = res
                elif key == "stats_d":
                    stats_d = res
                elif key == "stats_m":
                    stats_m = res
                elif key == "stats_y":
                    stats_y = res
                elif key == "installation_meta":
                    installation_meta = res
                elif key == "algorithm_settings":
                    algorithm_settings = res
                elif key == "algorithm_results":
                    algorithm_results = res
                elif key == "algorithm_usage":
                    algorithm_usage = res
                elif key == "algorithm_pvpredict":
                    algorithm_pvpredict = res
                elif key == "algorithm_mode":
                    algorithm_mode = res
                elif key == "captar_summary":
                    captar_summary = res
                elif key == "chargersession":
                    chargersession_raw = res
                elif key == "cost_hourly":
                    cost_hourly = res

            chargers_for_ext = parse_chargers_list(chargers_raw) if chargers_raw else []
            if chargers_for_ext:
                today = date.today()
                status_tasks = [
                    self._limited(self._api_client.get_charger_status(d.mac))
                    for d in chargers_for_ext
                ]
                events_tasks = [
                    self._limited(self._api_client.get_charger_events(d.mac))
                    for d in chargers_for_ext
                ]
                energy_tasks = [
                    self._limited(
                        self._api_client.get_charger_energies(
                            d.mac, today.year, today.month, today.day
                        )
                    )
                    for d in chargers_for_ext
                ]
                cars_tasks = [
                    self._limited(self._api_client.get_charger_cars(d.mac))
                    for d in chargers_for_ext
                ]
                status_res, events_res, energy_res, cars_res = await asyncio.gather(
                    asyncio.gather(*status_tasks, return_exceptions=True),
                    asyncio.gather(*events_tasks, return_exceptions=True),
                    asyncio.gather(*energy_tasks, return_exceptions=True),
                    asyncio.gather(*cars_tasks, return_exceptions=True),
                )
                for d, st, ev, en, cars in zip(
                    chargers_for_ext, status_res, events_res, energy_res, cars_res
                ):
                    if not isinstance(cars, Exception) and cars:
                        charger_cars_by_mac[d.mac] = cars
                    if not isinstance(st, Exception) and st:
                        charger_status_by_mac[d.mac] = st
                    if not isinstance(ev, Exception) and ev:
                        charger_events_by_mac[d.mac] = ev
                    if not isinstance(en, Exception) and en:
                        charger_energies_by_mac[d.mac] = en

            plugs_for_energy = parse_plugs_list(fetch.get("plugs"))
            if plugs_for_energy:
                plug_energy_tasks = [
                    self._limited(
                        self._api_client.get_plug_energy(
                            p.mac, today.year, today.month, today.day
                        )
                    )
                    for p in plugs_for_energy
                ]
                plug_energy_results = await asyncio.gather(
                    *plug_energy_tasks, return_exceptions=True
                )
                for plug_dev, pe_res in zip(plugs_for_energy, plug_energy_results):
                    if not isinstance(pe_res, Exception) and pe_res:
                        plug_energy_by_mac[plug_dev.mac] = pe_res

        return RawInstallFetches(
            power_summary=fetch.get("power_summary"),
            detail_battery=fetch.get("battery"),
            detail_solar=fetch.get("solar"),
            detail_grid=fetch.get("grid"),
            detail_home=fetch.get("home"),
            detail_plug=fetch.get("plug"),
            detail_charger=fetch.get("charger"),
            detail_metering=fetch.get("metering"),
            chargers_response=chargers_raw,
            charger_control_by_mac=charger_control,
            plugs_response=fetch.get("plugs"),
            plug_energy_today=fetch.get("plug_energy"),
            battery_energy_history=fetch.get("battery_energy"),
            cost_savings=cost_savings,
            cost_total=cost_total,
            weather_alarm=weather_alarm,
            statistics_energy_daily=stats_d,
            statistics_energy_monthly=stats_m,
            statistics_energy_yearly=stats_y,
            algorithm_overview=algo,
            tariff=tariff,
            weather_forecast=weather_forecast,
            cost_hourly_price=cost_hourly,
            chargersession_raw=chargersession_raw,
            installation_meta=installation_meta,
            charger_status_by_mac=charger_status_by_mac,
            charger_events_by_mac=charger_events_by_mac,
            charger_energies_by_mac=charger_energies_by_mac,
            plug_energy_by_mac=plug_energy_by_mac,
            algorithm_settings=algorithm_settings,
            algorithm_results=algorithm_results,
            algorithm_usage=algorithm_usage,
            algorithm_pvpredict=algorithm_pvpredict,
            algorithm_mode=algorithm_mode,
            captar_summary=captar_summary,
            charger_cars_by_mac=charger_cars_by_mac,
        )

    async def async_shutdown(self) -> None:
        """Release resources (e.g. local client session). Call on config entry unload."""
        for task in self._slow_tasks.values():
            task.cancel()
        self._slow_tasks.clear()
        if self._local_client:
            await self._local_client.close()
            self._local_client = None

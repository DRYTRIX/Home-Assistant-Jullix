"""Tests for Jullix coordinator and local merge."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.jullix.models import (
    RawInstallFetches,
    build_installation_snapshot,
    merge_local_snapshot,
)
from custom_components.jullix.coordinator import JullixDataUpdateCoordinator

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "api"


def test_merge_local_snapshot_empty_local_returns_same():
    """merge_local_snapshot with empty local returns the same snapshot object."""
    platform = build_installation_snapshot(
        RawInstallFetches(chargers_response=[{"id": "1"}], power_summary={"data": {"powers": {}}})
    )
    result = merge_local_snapshot(platform, {})
    assert result is platform


def test_merge_local_snapshot_merge_charger_rows():
    """Local charger list overwrites detail charger rows."""
    platform = build_installation_snapshot(
        RawInstallFetches(detail_charger=[{"power": 0}])
    )
    result = merge_local_snapshot(
        platform, {"charger": [{"power": 7.4, "active": True}]}
    )
    assert len(result.charger_detail_rows) == 1
    assert result.charger_detail_rows[0]["power"] == 7.4


def test_merge_local_snapshot_merge_plug_rows():
    """Local plug list overwrites detail plug rows."""
    platform = build_installation_snapshot(RawInstallFetches(detail_plug=[]))
    result = merge_local_snapshot(
        platform, {"plug": [{"power": 100, "plug_state": True}]}
    )
    assert len(result.plug_detail_rows) == 1
    assert result.plug_detail_rows[0]["power"] == 100


def test_merge_local_snapshot_merge_solar_battery_meter():
    """Local solar, battery, and meter merge into snapshot."""
    platform = build_installation_snapshot(
        RawInstallFetches(detail_solar={}, detail_battery=[], detail_metering={})
    )
    local = {
        "solar": {"power": 3.0},
        "battery": [{"soc": 80}],
        "meter": {"channels": [{"value": 1.0}]},
    }
    result = merge_local_snapshot(platform, local)
    assert result.solar_detail.raw.get("power") == 3.0
    assert len(result.battery_slots) == 1
    assert result.battery_slots[0].soc == 80.0
    assert len(result.metering.channels) == 1
    assert result.metering.channels[0].get("value") == 1.0
    assert result.local_ems.solar_fault is None


def test_merge_local_snapshot_nested_meter_local_ems():
    """Nested local meter fields populate local_ems snapshot."""
    platform = build_installation_snapshot(RawInstallFetches())
    local = {
        "meter": {
            "power": {"in": 2.0, "out": 0.5},
            "energy": {"in_1": 100.0, "in_2": 50.0, "out_1": 10.0, "out_2": 5.0},
            "voltage": {"l1": 230.0, "l2": 231.0, "l3": 229.0},
            "water": 1.25,
        }
    }
    result = merge_local_snapshot(platform, local)
    assert result.local_ems.power_in_w == 2000.0
    assert result.local_ems.power_out_w == 500.0
    assert result.local_ems.net_power_w == 1500.0
    assert result.local_ems.energy_in_1_kwh == 100.0
    assert result.local_ems.water_m3 == 1.25


def test_merge_local_snapshot_battery_envelope():
    """Local EMS battery envelope is unwrapped and parsed."""
    platform = build_installation_snapshot(RawInstallFetches(detail_battery=[]))
    local = {
        "battery": {
            "data": [
                {
                    "name": "Pack A",
                    "power": 0.5,
                    "energy_charged": 100.0,
                    "energy_discharged": 90.0,
                    "battery": {"soc": 72.0},
                }
            ],
            "status": "ok",
        }
    }
    result = merge_local_snapshot(platform, local)
    assert len(result.battery_slots) == 1
    assert result.battery_slots[0].soc == 72.0
    assert result.battery_slots[0].energy_charged_kwh == 100.0
    assert result.battery_slots[0].energy_discharged_kwh == 90.0


def test_merge_local_snapshot_invalid_battery_keeps_platform_slots():
    """Unparseable local battery payload must not wipe cloud battery slots."""
    platform = build_installation_snapshot(
        RawInstallFetches(
            detail_battery={
                "data": [
                    {
                        "name": "Cloud",
                        "power": 1.0,
                        "battery": {"soc": 55.0},
                    }
                ]
            }
        )
    )
    assert len(platform.battery_slots) == 1
    result = merge_local_snapshot(platform, {"battery": {"status": "ok"}})
    assert len(result.battery_slots) == 1
    assert result.battery_slots[0].soc == 55.0


def test_merge_local_snapshot_ignores_empty_charger_list():
    """Empty local charger list does not clear existing rows."""
    platform = build_installation_snapshot(
        RawInstallFetches(detail_charger=[{"power": 7}])
    )
    result = merge_local_snapshot(platform, {"charger": []})
    assert len(result.charger_detail_rows) == 1
    assert result.charger_detail_rows[0]["power"] == 7


def test_power_summary_fixture_parses_to_watts():
    """JSON fixture loads and grid power is converted kW → W."""
    raw = json.loads((FIXTURES / "power_summary.json").read_text())
    snap = build_installation_snapshot(RawInstallFetches(power_summary=raw))
    assert snap.power_summary.power_watts("grid") == 500.0


@pytest.fixture
def mock_hass():
    """Minimal HomeAssistant mock for coordinator."""
    return MagicMock()


def _async_return(value=None):
    """Helper: return an AsyncMock that resolves to value."""
    return AsyncMock(return_value=value)


class _MockApiClientForFetch:
    """Fake API client where every method is an AsyncMock (no MagicMock to await)."""

    get_power_summary = _async_return({"data": {"powers": {"grid": 0.5}}})
    get_actual_detail = _async_return({"data": []})
    get_chargers = _async_return([])
    get_charger_control = _async_return(
        {"data": {"config": {"mode": "eco", "max_power": 11.0}}}
    )
    get_plugs = _async_return([])
    get_history_plug_energy = _async_return({})
    get_history_battery_energy = _async_return({})
    get_cost_savings = _async_return({"savings": 10})
    get_cost_total = _async_return({"data": {"total": 50.0}})
    get_weather_alarm = _async_return({"data": []})
    get_statistics_energy_daily = _async_return({"data": []})
    get_statistics_energy_monthly = _async_return({"data": []})
    get_statistics_energy_yearly = _async_return({"data": []})
    get_algorithm_overview = _async_return({"data": {"state": "ok"}})
    get_tariff = _async_return({"data": {"tariff": "single"}})
    get_weather_forecast = _async_return({"data": []})
    get_cost_hourly_price = _async_return({})
    get_algorithm_mode = _async_return({"mode": 7})
    get_captar_summary = _async_return({"data": {"captar_max": 3.2}})
    get_charger_cars = _async_return({"cars": [{"id": 5, "name": "Car"}]})
    get_chargersession_installation = _async_return({})
    get_installation = _async_return({"data": {"name": "Test site"}})
    get_algorithm_settings = _async_return({"data": {"enabled": True}})
    get_algorithm_results = _async_return({"data": {"status": "ok"}})
    get_algorithm_usage = _async_return({"data": {}})
    get_algorithm_pvpredict = _async_return({"data": {}})
    get_charger_status = _async_return({"data": {"status": "connected"}})
    get_charger_events = _async_return({"data": []})
    get_charger_energies = _async_return({"data": {"energy_kwh": 12.5}})


@pytest.fixture
def mock_api_for_fetch():
    """API client mock for snapshot build. All methods are AsyncMocks."""
    return _MockApiClientForFetch()


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_returns_expected_fields(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """Coordinator builds snapshot with summary, algorithm, tariff, weather."""
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=False,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=True)
    assert result.power_summary.power_watts("grid") == 500.0
    assert result.algorithm_overview == {"state": "ok"}
    assert result.tariff == {"tariff": "single"}
    assert result.weather_forecast == []
    assert result.installation_meta == {"name": "Test site"}
    assert result.algorithm_settings == {"enabled": True}


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_extended_charger_api(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """Extended poll fetches per-charger status, events, and energies."""
    mock_api_for_fetch.get_chargers = AsyncMock(
        return_value=[{"id": "mac-1", "name": "Charger 1"}]
    )
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=False,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=True)
    assert result.charger_status_by_mac["mac-1"]["data"]["status"] == "connected"
    assert result.charger_energies_by_mac["mac-1"]["data"]["energy_kwh"] == 12.5
    assert result.charger_events_by_mac["mac-1"]["data"] == []


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_extended_charger_api_partial_failure(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """A failing per-charger fetch is dropped; the other per-charger fetches still populate."""
    mock_api_for_fetch.get_chargers = AsyncMock(
        return_value=[{"id": "mac-1", "name": "Charger 1"}]
    )
    mock_api_for_fetch.get_charger_status = AsyncMock(
        side_effect=RuntimeError("charger offline")
    )
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=False,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=True)
    assert "mac-1" not in result.charger_status_by_mac
    assert result.charger_energies_by_mac["mac-1"]["data"]["energy_kwh"] == 12.5
    assert result.charger_events_by_mac["mac-1"]["data"] == []


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_extended_no_chargers_skips_per_charger_fetch(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """No chargers means no per-charger status/events/energies fetch and empty dicts."""
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=False,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=True)
    assert result.charger_status_by_mac == {}
    assert result.charger_events_by_mac == {}
    assert result.charger_energies_by_mac == {}


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_installation_display_name_from_meta(_mock_report):
    """installation_display_name uses installation_meta when present."""
    snap = build_installation_snapshot(
        RawInstallFetches(installation_meta={"name": "Home"})
    )
    assert snap.installation_display_name("uuid-1234") == "Home"


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_with_cost_includes_cost_savings(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """When enable_cost is True and extended, snapshot includes cost savings raw."""
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=True,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=True)
    assert result.cost_savings.raw.get("savings") == 10
    assert result.cost_total.total == 50.0


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_extended_assigns_chargersession_and_cost_hourly(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """Extended poll assigns chargersession_raw and cost_hourly_price onto the snapshot."""
    session_payload = {
        "sessions": [
            {
                "id": "sess-1",
                "state": "charging",
                "energy_kwh": 3.5,
                "charger_mac": "aabbccddeeff",
            }
        ]
    }
    hourly_payload = {"prices": [{"hour": 0, "price": 0.12}]}
    mock_api_for_fetch.get_chargersession_installation = AsyncMock(
        return_value=session_payload
    )
    mock_api_for_fetch.get_cost_hourly_price = AsyncMock(return_value=hourly_payload)
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=True,
        enable_charger_session=True,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=True)
    assert result.chargersession_raw == session_payload
    assert result.cost_hourly_price == hourly_payload


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_build_snapshot_with_chargers_populates_charger_control(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """When chargers are returned, charger_control is populated per charger."""
    mock_api_for_fetch.get_chargers = AsyncMock(
        return_value=[{"id": "mac-1", "name": "Charger 1"}]
    )
    mock_api_for_fetch.get_charger_control = AsyncMock(
        return_value={"data": {"config": {"mode": "eco", "max_power": 11.0}}}
    )
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=False,
    )
    result = await coordinator._build_snapshot_for_install("inst-1", extended=False)
    assert len(result.chargers) == 1
    assert result.chargers[0].mac == "mac-1"
    assert "mac-1" in result.charger_control
    assert result.charger_control["mac-1"]["config"]["mode"] == "eco"


@pytest.mark.asyncio
@patch("homeassistant.helpers.frame.report_usage")
async def test_async_update_data_uses_last_good_when_build_raises(
    _mock_report, mock_hass, mock_api_for_fetch
):
    """If snapshot build raises, previous snapshot is kept for that installation."""
    coordinator = JullixDataUpdateCoordinator(
        hass=mock_hass,
        api_client=mock_api_for_fetch,
        install_ids=["inst-1"],
        enable_cost=False,
    )
    # Mirror HA DataUpdateCoordinator: parent refresh assigns self.data from the return value.
    coordinator.data = await coordinator._async_update_data()
    assert "inst-1" in coordinator.data
    good = coordinator.data["inst-1"]

    with patch.object(
        coordinator,
        "_build_snapshot_for_install",
        new_callable=AsyncMock,
        side_effect=RuntimeError("network down"),
    ):
        coordinator.data = await coordinator._async_update_data()
    assert coordinator.data["inst-1"] is good


def _failing_coordinator(error, method="get_power_summary", local=None):
    """Coordinator whose second refresh fails with the given error."""
    api = AsyncMock()
    api.get_chargers.return_value = [{"id": "c1"}]
    api.get_plugs.return_value = [{"id": "p1"}]
    api.get_power_summary.return_value = {"data": {"powers": {"grid": 1.0}}}
    with patch("homeassistant.helpers.frame.report_usage"):
        coordinator = JullixDataUpdateCoordinator(
            MagicMock(), api, ["1"], enable_events=False
        )
    coordinator._local_client = local
    coordinator.fail = lambda: setattr(getattr(api, method), "side_effect", error)
    coordinator.recover = lambda: setattr(getattr(api, method), "side_effect", None)
    return coordinator


async def test_rejected_token_is_noticed():
    from custom_components.jullix.api import JullixAuthError

    coordinator = _failing_coordinator(JullixAuthError("expired"))
    first = await coordinator._async_update_data()
    coordinator.fail()
    assert await coordinator._async_update_data() == first
    assert isinstance(coordinator.last_installation_errors["1"], JullixAuthError)


@pytest.mark.parametrize("method", ["get_plugs", "get_charger_control", "get_tariff"])
async def test_endpoint_without_permission_is_not_a_rejected_token(method):
    """Jullix answers 401 for both; the power summary shows that the token works."""
    from custom_components.jullix.api import JullixAuthError

    coordinator = _failing_coordinator(JullixAuthError("forbidden"), method)
    coordinator.fail()
    assert "1" in await coordinator._async_update_data()
    assert not coordinator.last_installation_errors


async def test_outage_keeps_last_values_and_warns_once(caplog):
    from custom_components.jullix.api import JullixApiError

    coordinator = _failing_coordinator(JullixApiError("API error 503"))
    first = await coordinator._async_update_data()
    coordinator.fail()
    for _ in range(3):
        assert await coordinator._async_update_data() == first
    assert "1" in coordinator.last_installation_errors
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 1
    coordinator.recover()
    await coordinator._async_update_data()
    assert not coordinator.last_installation_errors


async def test_missing_optional_data_is_not_an_outage():
    from custom_components.jullix.api import JullixApiError

    coordinator = _failing_coordinator(JullixApiError("API error 500"), "get_tariff")
    coordinator.fail()
    assert "1" in await coordinator._async_update_data()
    assert not coordinator.last_installation_errors


async def test_local_data_keeps_updating_during_an_outage():
    from custom_components.jullix.api import JullixApiError

    local = AsyncMock()
    local.get_ems_data.return_value = {"solar": {"power": 1.0}}
    coordinator = _failing_coordinator(JullixApiError("API error 503"), local=local)
    await coordinator._async_update_data()
    coordinator.fail()
    local.get_ems_data.return_value = {"solar": {"power": 2.0}}
    snap = (await coordinator._async_update_data())["1"]
    assert snap.solar_detail.raw["power"] == 2.0
    assert snap.power_summary.power_watts("grid") == 1000.0


async def test_rejected_token_starts_a_new_login():
    from homeassistant.exceptions import ConfigEntryAuthFailed

    from custom_components.jullix.api import JullixAuthError

    coordinator = _failing_coordinator(JullixAuthError("expired"))
    coordinator._on_auth_error = MagicMock()
    await coordinator._async_update_data()
    coordinator.fail()
    await coordinator._async_update_data()
    coordinator._on_auth_error.assert_called_once()

    # At startup there is no data to keep: Home Assistant starts the login itself.
    coordinator._last_good.clear()
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()
    coordinator._on_auth_error.assert_called_once()

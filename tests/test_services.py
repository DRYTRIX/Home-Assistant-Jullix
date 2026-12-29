"""Tests for Jullix custom service handlers."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.jullix import (
    DOMAIN,
    _handle_assign_chargersession,
    _handle_force_algorithm_command,
    _handle_run_algorithm_hourly,
    _handle_set_charger_control,
    _handle_update_tariff,
)


@pytest.fixture
def hass_with_jullix():
    """Fake hass with DOMAIN data and one config entry."""
    hass = MagicMock()
    api = AsyncMock()
    coord = AsyncMock()
    coord.async_request_refresh = AsyncMock()
    coord.data = {}
    coord.charger_prefs = {}
    coord.charger_prefs_store = None
    hass.data = {
        DOMAIN: {
            "entry-1": {
                "install_ids": ["inst-1", "inst-2"],
                "api_client": api,
                "coordinator": coord,
            },
        },
    }
    hass.data[DOMAIN]["entry-1"]["api_client"] = api
    hass.data[DOMAIN]["entry-1"]["coordinator"] = coord
    # Ensure api_client has update_tariff for update_tariff service test
    api.update_tariff = AsyncMock(return_value={})
    return hass


@pytest.mark.asyncio
async def test_set_charger_control_calls_api_and_refreshes(hass_with_jullix):
    """set_charger_control finds entry, calls API, refreshes coordinator."""
    call = MagicMock()
    call.data = {
        "installation_id": "inst-1",
        "charger_mac": "AA:BB:CC",
        "enabled": True,
        "mode": "eco",
    }
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]
    coord = hass_with_jullix.data[DOMAIN]["entry-1"]["coordinator"]

    await _handle_set_charger_control(hass_with_jullix, call)

    api.set_charger_control.assert_called_once_with(
        "aabbcc",
        {"car_id": None, "energy_to_charge": 0, "max_power": 0, "mode": "eco"},
    )
    coord.async_request_refresh.assert_called_once()


@pytest.mark.asyncio
async def test_set_charger_control_with_mode_and_max_power(hass_with_jullix):
    """set_charger_control sends mode and max_power."""
    call = MagicMock()
    call.data = {
        "installation_id": "inst-1",
        "charger_mac": "AA:BB:CC",
        "mode": "eco",
        "max_power": 11.0,
    }
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]

    await _handle_set_charger_control(hass_with_jullix, call)

    api.set_charger_control.assert_called_once()
    payload = api.set_charger_control.call_args[0][1]
    assert payload["mode"] == "eco"
    assert payload["max_power"] == 11.0


@pytest.mark.asyncio
async def test_set_charger_control_unknown_installation_raises(hass_with_jullix):
    """set_charger_control raises ServiceValidationError when installation_id not configured."""
    from homeassistant.exceptions import ServiceValidationError

    call = MagicMock()
    call.data = {
        "installation_id": "unknown-install",
        "charger_mac": "AA:BB:CC",
        "enabled": True,
    }
    with pytest.raises(ServiceValidationError, match="No Jullix configuration includes"):
        await _handle_set_charger_control(hass_with_jullix, call)


@pytest.mark.asyncio
async def test_set_charger_control_invalid_mac_raises_clear_error(hass_with_jullix):
    """INVALID_MAC from the API becomes a clear HomeAssistantError."""
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.jullix.api import JullixApiError

    call = MagicMock()
    call.data = {
        "installation_id": "inst-1",
        "charger_mac": "d0:9f:d9:10:00:90",
        "mode": "eco",
    }
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]
    api.set_charger_control = AsyncMock(
        side_effect=JullixApiError("API error 400: '{\"status\": \"INVALID_MAC\"}'")
    )

    with pytest.raises(HomeAssistantError, match="INVALID_MAC"):
        await _handle_set_charger_control(hass_with_jullix, call)

    assert api.set_charger_control.call_args[0][0] == "d09fd9100090"


@pytest.mark.asyncio
async def test_run_algorithm_hourly_calls_api_and_refreshes(hass_with_jullix):
    """run_algorithm_hourly calls API and refreshes coordinator."""
    call = MagicMock()
    call.data = {"installation_id": "inst-1"}
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]
    coord = hass_with_jullix.data[DOMAIN]["entry-1"]["coordinator"]

    await _handle_run_algorithm_hourly(hass_with_jullix, call)

    api.run_algorithm_hourly.assert_called_once_with("inst-1")
    coord.async_request_refresh.assert_called_once()


@pytest.mark.asyncio
async def test_assign_chargersession_sends_only_documented_fields(hass_with_jullix):
    """The API assigns a car to a session; charger_mac is accepted but not sent."""
    call = MagicMock()
    call.data = {
        "installation_id": "inst-1",
        "session_id": "sess-123",
        "charger_mac": "MAC1",
        "car_id": "7",
    }
    entry = hass_with_jullix.data[DOMAIN]["entry-1"]

    await _handle_assign_chargersession(hass_with_jullix, call)

    entry["api_client"].assign_chargersession.assert_called_once_with(
        {"session_id": "sess-123", "car_id": "7"}
    )
    entry["coordinator"].async_request_refresh.assert_called_once()


@pytest.mark.asyncio
async def test_update_tariff_is_rejected_without_calling_api(hass_with_jullix):
    """update_tariff explains that it is unsupported instead of editing a contract."""
    from homeassistant.exceptions import ServiceValidationError

    call = MagicMock()
    call.data = {"installation_id": "inst-1", "tariff": "dual"}
    with pytest.raises(ServiceValidationError, match="no longer supported"):
        await _handle_update_tariff(hass_with_jullix, call)
    hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"].update_tariff.assert_not_called()


@pytest.mark.asyncio
async def test_set_charger_control_settings_need_a_running_session(hass_with_jullix):
    """Changing only a setting must never start charging."""
    from homeassistant.exceptions import ServiceValidationError

    call = MagicMock()
    call.data = {"installation_id": "inst-1", "charger_mac": "aabbcc", "max_power": 7.0}
    with pytest.raises(ServiceValidationError, match="not charging"):
        await _handle_set_charger_control(hass_with_jullix, call)
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]
    api.set_charger_control.assert_not_called()


@pytest.mark.asyncio
async def test_set_charger_control_disabled_stops(hass_with_jullix):
    """enabled: false sends the mode that stops charging."""
    call = MagicMock()
    call.data = {"installation_id": "inst-1", "charger_mac": "aabbcc", "enabled": False}
    await _handle_set_charger_control(hass_with_jullix, call)
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]
    assert api.set_charger_control.call_args[0][1]["mode"] == "invalid"


@pytest.mark.asyncio
async def test_update_tariff_unknown_installation_raises(hass_with_jullix):
    """update_tariff raises ServiceValidationError when installation_id not configured."""
    from homeassistant.exceptions import ServiceValidationError

    call = MagicMock()
    call.data = {"installation_id": "unknown-install", "tariff": "single"}
    with pytest.raises(ServiceValidationError, match="No Jullix configuration includes"):
        await _handle_update_tariff(hass_with_jullix, call)


@pytest.mark.asyncio
async def test_force_algorithm_command_calls_api_and_refreshes(hass_with_jullix):
    """force_algorithm_command posts documented field names and refreshes coordinator."""
    call = MagicMock()
    call.data = {"installation_id": "inst-1", "charger_current": 16.0}
    api = hass_with_jullix.data[DOMAIN]["entry-1"]["api_client"]
    api.force_algorithm_command = AsyncMock(return_value={})
    coord = hass_with_jullix.data[DOMAIN]["entry-1"]["coordinator"]

    await _handle_force_algorithm_command(hass_with_jullix, call)

    api.force_algorithm_command.assert_called_once_with(
        "inst-1", {"manual_charger_current": 16.0}
    )
    coord.async_request_refresh.assert_called_once()


@pytest.mark.asyncio
async def test_force_algorithm_command_unknown_installation_raises(hass_with_jullix):
    """force_algorithm_command raises ServiceValidationError when installation_id not configured."""
    from homeassistant.exceptions import ServiceValidationError

    call = MagicMock()
    call.data = {"installation_id": "unknown-install", "command": "refresh"}
    with pytest.raises(ServiceValidationError, match="No Jullix configuration includes"):
        await _handle_force_algorithm_command(hass_with_jullix, call)


@pytest.mark.asyncio
async def test_set_charger_control_follows_the_option(hass_with_jullix):
    from homeassistant.exceptions import ServiceValidationError

    data = hass_with_jullix.data[DOMAIN]["entry-1"]
    data["charger_control"] = False
    call = MagicMock(
        data={"installation_id": "inst-1", "charger_mac": "AA", "enabled": False}
    )
    with pytest.raises(ServiceValidationError, match="turned off"):
        await _handle_set_charger_control(hass_with_jullix, call)
    data["api_client"].set_charger_control.assert_not_called()


def test_raw_gateway_command_is_for_administrators(monkeypatch):
    import custom_components.jullix as jullix

    admin, everyone = MagicMock(), MagicMock()
    everyone.services.has_service.return_value = False
    monkeypatch.setattr(jullix, "async_register_admin_service", admin)
    jullix._register_services(everyone)
    assert admin.call_args[0][2] == "force_algorithm_command"
    names = [c[0][1] for c in everyone.services.async_register.call_args_list]
    assert len(names) == 4 and "force_algorithm_command" not in names

"""Charger and plug control semantics (payloads follow the Platform API spec)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.jullix.api import JullixApiError
from custom_components.jullix.controls import (
    ChargerPrefs,
    async_set_charger_mode,
    build_charger_control,
    charger_prefs,
    charger_state,
    plug_is_on,
    plug_operation,
    plug_operation_options,
    resume_mode,
    resume_mode,
)
from custom_components.jullix.models import RawInstallFetches, build_installation_snapshot

MAC = "a1b2c3d4e5f6"


def _snap(control=None, **charger):
    return build_installation_snapshot(
        RawInstallFetches(
            chargers_response={
                "status": "ok",
                "chargers": [{"id": MAC, "name": "Muon", "online": True, **charger}],
            },
            charger_control_by_mac=(
                {MAC: {"status": "ok", "control": control}} if control else {}
            ),
        )
    )


def _state(control=None, **charger):
    return charger_state(_snap(control, **charger), MAC)


def test_control_envelope_is_unwrapped():
    state = _state(
        {"mode": "max", "max_power": 7.4, "energy_to_charge": 0, "car": {"id": 3, "name": "EV"}}
    )
    assert (state.active_mode, state.max_power, state.car_id) == ("max", 7.4, "3")


def test_invalid_mode_means_not_charging():
    state = _state({"mode": "invalid"}, active=True, config={"default_mode": "turbo"})
    assert state.mode == "invalid"
    assert state.active_mode is None
    assert resume_mode(state, ChargerPrefs()) == "turbo"


def test_local_numeric_mode_and_lifetime_energy():
    """Local EMS reports mode as a number and energy as a lifetime counter."""
    snap = build_installation_snapshot(
        RawInstallFetches(
            chargers_response=[{"id": MAC}],
            detail_charger=[{"id": MAC, "mode": 4, "energy": 15894.4}],
        )
    )
    state = charger_state(snap, MAC)
    assert state.active_mode == "block"
    assert state.session_energy is None


def test_stop_payload():
    state = _state({"mode": "eco", "car": {"id": 3, "name": "EV"}})
    assert build_charger_control(state, ChargerPrefs(), "invalid") == {
        "car_id": "3",
        "energy_to_charge": 0,
        "max_power": 0,
        "mode": "invalid",
    }


@pytest.mark.parametrize(
    ("control", "config", "prefs", "expected"),
    [
        ({"mode": "invalid", "max_power": 0}, {"default_max_mode_power": 9}, None, 9),
        ({"mode": "max", "max_power": 7.4}, {"default_max_mode_power": 9}, None, 7.4),
        ({"mode": "max", "max_power": 7.4}, {}, 5.0, 5.0),
    ],
)
def test_max_mode_always_has_a_power(control, config, prefs, expected):
    payload = build_charger_control(
        _state(control, config=config), ChargerPrefs(max_power=prefs), "max"
    )
    assert payload["max_power"] == expected


@pytest.mark.parametrize("config", [{}, {"max_mode_limit": 22}])
def test_max_mode_never_guesses_a_power(config):
    with pytest.raises(HomeAssistantError, match="Max power"):
        build_charger_control(
            _state({"mode": "invalid"}, config=config), ChargerPrefs(), "max"
        )


def test_switching_on_never_guesses_a_mode():
    with pytest.raises(HomeAssistantError, match="Select a mode"):
        resume_mode(_state({"mode": "invalid"}), ChargerPrefs())
    default = _state({"mode": "invalid"}, config={"default_mode": "turbo"})
    assert resume_mode(default, ChargerPrefs()) == "turbo"


def test_block_mode_requires_energy():
    with pytest.raises(HomeAssistantError, match="energy"):
        build_charger_control(_state({"mode": "invalid"}), ChargerPrefs(), "block")


def test_block_mode_adds_energy_of_running_session():
    prefs = ChargerPrefs(energy_to_charge=20)
    running = _state({"mode": "eco"}, energy=4.0)
    assert build_charger_control(running, prefs, "block")["energy_to_charge"] == 24.0
    idle = _state({"mode": "invalid"}, energy=4.0)
    assert build_charger_control(idle, prefs, "block")["energy_to_charge"] == 20


async def test_switching_off_and_on_resumes_mode():
    coordinator = SimpleNamespace(
        data={"i": _snap({"mode": "turbo"})},
        charger_prefs={},
        async_request_refresh=AsyncMock(),
    )
    api = SimpleNamespace(set_charger_control=AsyncMock())
    await async_set_charger_mode(coordinator, api, "i", MAC, "invalid")
    coordinator.data = {"i": _snap({"mode": "invalid"})}
    await async_set_charger_mode(coordinator, api, "i", MAC, None)
    sent = [c.args[1]["mode"] for c in api.set_charger_control.call_args_list]
    assert sent == ["invalid", "turbo"]


async def test_rejected_command_does_not_change_preferences():
    coordinator = SimpleNamespace(
        data={"i": _snap({"mode": "invalid"})},
        charger_prefs={},
        async_request_refresh=AsyncMock(),
    )
    api = SimpleNamespace(
        set_charger_control=AsyncMock(side_effect=JullixApiError("API error 400: nope"))
    )
    with pytest.raises(HomeAssistantError, match="nope"):
        await async_set_charger_mode(coordinator, api, "i", MAC, "turbo")
    assert charger_prefs(coordinator, MAC).mode is None


def test_plug_online_is_not_on():
    """`active` means the plug is reachable."""
    assert plug_is_on({"active": True, "relay": False, "state": 2}) is False
    assert plug_is_on({"active": True, "relay": True, "state": 2}) is True
    assert plug_is_on({"active": True, "state": 0}) is False
    assert plug_is_on({"state": 1}) is True
    assert plug_is_on({"active": True}) is None


def test_plug_operation():
    assert [plug_operation({"state": n}) for n in (0, 1, 2, 9)] == ["off", "on", "auto", None]
    assert plug_operation_options("monitoring") == ["off", "on"]
    assert plug_operation_options("boiler") == ["auto", "on"]
    assert plug_operation_options("eco") == ["auto", "on", "off"]


async def test_preferences_survive_a_restart():
    from custom_components.jullix.charger_prefs_store import ChargerPrefsStore

    disk = {}
    backend = MagicMock(
        async_save=AsyncMock(side_effect=disk.update), async_load=AsyncMock(return_value=disk)
    )
    with patch("custom_components.jullix.charger_prefs_store.Store", return_value=backend):
        store = ChargerPrefsStore(MagicMock(), "entry")
        prefs = {MAC: ChargerPrefs(mode="max", max_power=7.4, car_id="3")}
        await store.async_save(prefs)
        disk[MAC]["from_a_newer_version"] = 1
        assert await store.async_load() == prefs


async def test_remembered_car_that_is_unlinked_is_not_sent():
    snap = build_installation_snapshot(
        RawInstallFetches(
            chargers_response=[{"id": MAC}],
            charger_control_by_mac={MAC: {"control": {"mode": "eco", "car": {"id": 2}}}},
            charger_cars_by_mac={MAC: {"cars": [{"id": 2, "name": "B"}]}},
        )
    )
    coordinator = SimpleNamespace(
        data={"i": snap},
        charger_prefs={MAC: ChargerPrefs(car_id="9")},
        async_request_refresh=AsyncMock(),
    )
    api = SimpleNamespace(set_charger_control=AsyncMock())
    await async_set_charger_mode(coordinator, api, "i", MAC, "turbo")
    assert api.set_charger_control.call_args.args[1]["car_id"] == "2"

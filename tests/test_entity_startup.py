"""Entities must have a state as soon as they are added, not after the next poll."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

pytest.importorskip("homeassistant")
if isinstance(sys.modules.get("homeassistant"), MagicMock):
    pytest.skip("needs the real Home Assistant package", allow_module_level=True)

from custom_components.jullix import config_flow, device_helpers
from custom_components.jullix.models import RawInstallFetches, build_installation_snapshot


async def test_state_is_set_when_added():
    from custom_components.jullix.switch import JullixPlugSwitch

    snap = build_installation_snapshot(
        RawInstallFetches(plugs_response=[{"id": "p1", "name": "Plug", "state": 1}])
    )
    coordinator = MagicMock(data={"1": snap})
    entity = JullixPlugSwitch(coordinator, MagicMock(), "1", "Home", 0, "p1", "x", "Plug")
    entity.async_write_ha_state = MagicMock()
    assert entity.is_on is None
    await entity.async_added_to_hass()
    assert entity.is_on is True
    entity.async_write_ha_state.assert_called_once()


@pytest.mark.parametrize("installations", [[{"id": 1}], []])
async def test_token_check_closes_its_connection(monkeypatch, installations):
    client = MagicMock(
        get_installations=AsyncMock(return_value=installations), close=AsyncMock()
    )
    monkeypatch.setattr(config_flow, "JullixApiClient", lambda _token: client)
    if installations:
        assert await config_flow._validate_token(MagicMock(), "x") == installations
    else:
        with pytest.raises(config_flow.FlowTokenError):
            await config_flow._validate_token(MagicMock(), "x")
    client.close.assert_awaited_once()


@pytest.mark.parametrize("current", [True, False])
def test_hub_lookup_on_current_and_older_home_assistant(monkeypatch, current):
    device = SimpleNamespace(id="hub")
    if current:
        registry = SimpleNamespace(
            async_get_device_by_identifier=lambda identifier, entry_id: (
                device if (identifier, entry_id) == (("jullix", "1"), "b") else None
            )
        )
    else:
        registry = SimpleNamespace(async_get_device=lambda identifiers: device)
    monkeypatch.setattr(device_helpers.dr, "async_get", lambda _hass: registry)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [
        SimpleNamespace(entry_id="a"),
        SimpleNamespace(entry_id="b"),
    ]
    assert device_helpers._via_hub(hass, "1") == {"via_device_id": "hub"}

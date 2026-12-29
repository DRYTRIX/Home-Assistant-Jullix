"""Diagnostics must be complete and must not identify anyone."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

from custom_components.jullix.api import JullixApiError
from custom_components.jullix.const import DOMAIN
from custom_components.jullix.diagnostics import (
    async_get_config_entry_diagnostics,
    async_get_device_diagnostics,
)
from custom_components.jullix.models import RawInstallFetches, build_installation_snapshot
from custom_components.jullix.runtime_state import InstallRuntimeMetrics

ENTRY = SimpleNamespace(
    entry_id="e",
    data={"api_token": "SECRET", "install_ids": ["1"], "local_host": "SECRET.local"},
    options={"use_local": True},
)
DEVICE = SimpleNamespace(name="SECRET", identifiers={("other", "x"), (DOMAIN, "1_charger_c1")})


def _hass():
    snap = build_installation_snapshot(
        RawInstallFetches(
            chargers_response=[{"id": "c1", "name": "SECRET garage"}],
            installation_meta={"installation": {"name": "SECRET family"}},
        )
    )
    coordinator = SimpleNamespace(
        data={"1": snap},
        last_update_success=True,
        last_installation_errors={"1": JullixApiError("https://SECRET.local failed")},
        install_metrics={
            "1": InstallRuntimeMetrics(
                last_latency_ms=5.0, last_success_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
            )
        },
    )
    return SimpleNamespace(data={DOMAIN: {"e": {"coordinator": coordinator}}})


async def test_diagnostics_show_state_without_names():
    entry = await async_get_config_entry_diagnostics(_hass(), ENTRY)
    device = await async_get_device_diagnostics(_hass(), ENTRY, DEVICE)
    assert entry["installations"]["1"] == device["installation"]
    assert device["installation"]["chargers"] == 1
    assert device["installation"]["last_error"] == "JullixApiError"
    assert entry["connection_mode"] == "cloud_with_local_merge"
    assert "SECRET" not in json.dumps([entry, device])


async def test_diagnostics_of_an_entry_that_is_not_loaded():
    hass = SimpleNamespace(data={})
    assert (await async_get_config_entry_diagnostics(hass, ENTRY))["loaded"] is False
    assert (await async_get_device_diagnostics(hass, ENTRY, DEVICE))["loaded"] is False

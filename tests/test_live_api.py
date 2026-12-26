"""Live API smoke tests (run only when JULLIX_API_TOKEN and JULLIX_INSTALLATION_ID are set).

In CI, add these GitHub secrets:
  - JULLIX_API_TOKEN: your Jullix API JWT token
  - JULLIX_INSTALLATION_ID: installation ID to test against

If either is missing, all tests in this module are skipped.
"""

from __future__ import annotations

import os

import pytest

# Skip entire module if secrets not set (e.g. fork or local run without env)
pytest.importorskip("aiohttp")
JULLIX_API_TOKEN = os.environ.get("JULLIX_API_TOKEN", "").strip()
JULLIX_INSTALLATION_ID = os.environ.get("JULLIX_INSTALLATION_ID", "").strip()
SKIP_LIVE = not JULLIX_API_TOKEN or not JULLIX_INSTALLATION_ID

pytestmark = pytest.mark.skipif(
    SKIP_LIVE,
    reason="JULLIX_API_TOKEN and JULLIX_INSTALLATION_ID must be set for live API tests",
)


@pytest.fixture
def api_client():
    """Real API client using env token."""
    from custom_components.jullix.api import JullixApiClient
    return JullixApiClient(api_token=JULLIX_API_TOKEN)


@pytest.fixture
def install_id():
    """Installation ID from env."""
    return JULLIX_INSTALLATION_ID


@pytest.mark.asyncio
async def test_get_installations_returns_list(api_client):
    """Live API: get_installations returns a non-empty list."""
    installations = await api_client.get_installations()
    assert isinstance(installations, list)
    assert len(installations) >= 1


@pytest.mark.asyncio
async def test_get_power_summary(api_client, install_id):
    """Live API: get_power_summary returns data for the installation."""
    data = await api_client.get_power_summary(install_id)
    assert data is not None


@pytest.mark.asyncio
async def test_get_chargers(api_client, install_id):
    """Live API: get_chargers returns a list (may be empty)."""
    chargers = await api_client.get_chargers(install_id)
    assert isinstance(chargers, list)


@pytest.mark.asyncio
async def test_get_plugs(api_client, install_id):
    """Live API: get_plugs returns a list (may be empty)."""
    plugs = await api_client.get_plugs(install_id)
    assert isinstance(plugs, list)


@pytest.mark.asyncio
async def test_get_actual_detail_charger(api_client, install_id):
    """Live API: get_actual_detail for charger returns data."""
    data = await api_client.get_actual_detail(install_id, "charger")
    assert data is not None


@pytest.mark.asyncio
async def test_get_cost_savings(api_client, install_id):
    """Live API: get_cost_savings returns data (may be empty dict)."""
    data = await api_client.get_cost_savings(install_id)
    assert data is not None


@pytest.mark.asyncio
async def test_get_tariff(api_client, install_id):
    """Live API: get_tariff returns data for the installation."""
    data = await api_client.get_tariff(install_id)
    assert data is not None


@pytest.mark.asyncio
async def test_get_algorithm_overview(api_client, install_id):
    """Live API: get_algorithm_overview returns data."""
    data = await api_client.get_algorithm_overview(install_id)
    assert data is not None


@pytest.mark.asyncio
async def test_get_weather_forecast(api_client, install_id):
    """Live API: get_weather_forecast returns data."""
    data = await api_client.get_weather_forecast(install_id)
    assert data is not None


@pytest.mark.asyncio
async def test_get_statistics_energy_daily(api_client, install_id):
    """Live API: get_statistics_energy_daily returns data."""
    data = await api_client.get_statistics_energy_daily(install_id)
    assert data is not None


@pytest.mark.asyncio
async def test_get_history_battery_energy(api_client, install_id):
    """Live API: get_history_battery_energy returns data for today."""
    from datetime import date

    today = date.today()
    data = await api_client.get_history_battery_energy(
        install_id, today.year, today.month, today.day
    )
    assert data is not None


@pytest.fixture
async def live_snapshot(api_client, install_id):
    """Snapshot built from the live responses that the entities depend on."""
    from custom_components.jullix.models import (
        RawInstallFetches,
        build_installation_snapshot,
    )

    chargers = await api_client.get_chargers(install_id)
    macs = [c["id"] for c in chargers if c.get("id")]
    raw = {
        "power_summary": await api_client.get_power_summary(install_id),
        "detail_grid": await api_client.get_actual_detail(install_id, "grid"),
        "installation_meta": await api_client.get_installation(install_id),
        "tariff": await api_client.get_tariff(install_id),
        "algorithm_mode": await api_client.get_algorithm_mode(install_id),
        "captar_summary": await api_client.get_captar_summary(install_id),
        "chargers_response": chargers,
        "charger_control_by_mac": {
            m: await api_client.get_charger_control(m) for m in macs
        },
        "charger_cars_by_mac": {m: await api_client.get_charger_cars(m) for m in macs},
    }
    await api_client.close()
    return raw, build_installation_snapshot(RawInstallFetches(**raw))


def _check(ok, message):
    """Fail without printing values: CI logs are public and this is account data."""
    if not ok:
        pytest.fail(message, pytrace=False)


@pytest.mark.asyncio
async def test_live_responses_are_understood(live_snapshot):
    """A response that contains data must also give the entities a value.

    Endpoints without data are skipped, as not every installation has every device.
    """
    from custom_components.jullix.controls import charger_state
    from custom_components.jullix.models.ems import (
        EMS_MODES,
        OPTIMIZER_MODES,
        captar_peak_watts,
        optimizer_mode_number,
    )

    raw, snap = live_snapshot
    _check(snap.power_summary.power_watts("grid") is not None, "no grid power")
    if raw["installation_meta"]:
        named = snap.installation_display_name("unnamed") != "unnamed"
        _check(named, "installation name not found")
    if raw["captar_summary"]:
        _check(captar_peak_watts(snap) is not None, "monthly peak not found")
    if raw["algorithm_mode"]:
        known = optimizer_mode_number(snap) in OPTIMIZER_MODES
        _check(known, "optimizer mode missing or unknown")
    ems_mode = snap.power_summary.extra.get("mode")
    _check(ems_mode in (None, "unknown", *EMS_MODES), "unknown EMS mode")
    for charger in snap.chargers:
        if raw["charger_control_by_mac"].get(charger.mac):
            mode = charger_state(snap, charger.mac).mode
            _check(mode is not None, "charger mode missing or unknown")


@pytest.mark.asyncio
async def test_close_session(api_client):
    """Live API: client can close without error."""
    await api_client.close()

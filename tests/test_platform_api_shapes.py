"""Parsers against the response shapes documented at mijn.jullix.be/apidocs."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import pytest
from aiohttp import web

from custom_components.jullix import api as api_module
from custom_components.jullix.api import JullixApiClient
from custom_components.jullix import coordinator as coordinator_module
from custom_components.jullix.coordinator import (
    JullixDataUpdateCoordinator,
    _keep_known_totals,
)
from custom_components.jullix.derived import parse_chargersession, parse_hourly_tariff
from custom_components.jullix.models import (
    RawInstallFetches,
    build_installation_snapshot,
    merge_local_snapshot,
)
from custom_components.jullix.models.energy_totals import EnergyTotalsSnapshot


def _build(**raw):
    return build_installation_snapshot(RawInstallFetches(**raw))


async def test_writes_are_multipart_and_survive_a_retry(monkeypatch):
    """The real request body, including on the second attempt after a 503."""
    seen = []

    async def handler(request):
        seen.append((request.content_type, dict(await request.post())))
        return web.json_response({"status": "ok"}, status=503 if len(seen) == 1 else 200)

    app = web.Application()
    app.router.add_put("/api/v1/charger/{mac}/control", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    monkeypatch.setattr(api_module, "API_BASE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setattr(api_module, "_BACKOFF_BASE_S", 0)
    client = JullixApiClient("token")
    try:
        await client.set_charger_control(
            "abc", {"mode": "max", "max_power": 7.4, "car_id": None, "flag": True}
        )
    finally:
        await client.close()
        await runner.cleanup()
    expected = {"mode": "max", "max_power": "7.4", "flag": "true"}
    assert seen == [("multipart/form-data", expected)] * 2


def test_no_weather_alerts_is_empty():
    assert _build(weather_alarm={"meteo_alerts": []}).weather_alarm == []


def test_installation_name_from_envelope():
    snap = _build(installation_meta={"status": "ok", "installation": {"id": 1, "name": "Home"}})
    assert snap.installation_display_name("1") == "Home"


def test_savings_and_total_cost():
    snap = _build(
        cost_savings={
            "savings": [
                {"time": "2026-11-01T00:00:00", "data": {"total": 1.0}},
                {"time": "2026-12-01T00:00:00", "data": {"total": 5.0, "savings_pv": 2.0}},
            ]
        },
        cost_total={"status": "ok", "totals": {"all": 42.5, "buy": 40}, "energy": {}},
    )
    assert snap.cost_savings.float_field("savings") == 5.0
    assert snap.cost_savings.float_field("savings_pv") == 2.0
    assert "total" not in snap.cost_savings.raw
    assert snap.cost_total.total == 42.5


def test_grid_meter_totals():
    snap = _build(
        detail_grid={"data": {"energy_in": 100.5, "energy_out": 20.0, "gas": 7.5, "water": 0}}
    )
    assert snap.energy_totals.grid_import_kwh == 100.5
    assert snap.energy_totals.grid_export_kwh == 20.0
    assert snap.grid_detail.total("gas") == 7.5


def test_submeters_are_flattened_and_not_taken_for_the_grid():
    snap = _build(
        detail_metering={
            "data": {
                "A1": {
                    "0": {
                        "L1": {
                            "power": 3500.0,
                            "voltage": 230.5,
                            "current": 15.2,
                            "energy_import": 15000.75,
                            "energy_export": 500.2,
                        },
                        "L2": {"power": 1.15, "voltage": 230.0, "current": 5.0},
                    }
                }
            }
        }
    )
    value = snap.metering.channel_value_by_id
    assert value("A1_0_L1") == 3500.0
    assert value("A1_0_L2") == pytest.approx(1150.0)
    assert value("A1_0_L1_energy_import") == 15000.75
    assert snap.energy_totals.grid_import_kwh is None


def test_plug_energy_series_and_lifetime_total():
    snap = _build(
        plugs_response={"plugs": [{"id": "p1", "energy": 227.5}, {"id": "p2"}]},
        plug_energy_by_mac={
            "p1": {"data": {"energy": [{"x": "t", "y": 1.0}]}},
            "p2": {"data": {"energy": [{"x": "t", "y": 1.0}, {"x": "u", "y": 0.5}]}},
        },
        plug_energy_today={
            "data": [
                {"plug_name": "TV", "plug_energy": [{"x": "t", "y": 0.2}, {"x": "u", "y": 0.3}]},
                {"plug_name": "Pump", "plug_energy": [{"x": "t", "y": 1.0}]},
            ]
        },
    )
    assert snap.energy_totals.plug_energy_kwh_by_mac == {"p1": 227.5, "p2": 1.5}
    assert snap.plug_energy_today_kwh == pytest.approx(1.5)
    merged = merge_local_snapshot(snap, {"solar": {"power": 1}})
    assert merged.energy_totals.plug_energy_kwh_by_mac == {"p1": 227.5, "p2": 1.5}


def test_quarterly_import_prices():
    raw = {
        "data": {
            "import": [
                {"time": f"2026-12-26T{h:02d}:{m:02d}:00+00:00", "price": p}
                for h, m, p in ((9, 0, 0.1), (9, 30, 0.2), (10, 0, 0.5))
            ]
            + [{"time": "2026-12-27T09:00:00+00:00", "price": 9.0}],
            "export": [],
        }
    }
    now = datetime(2026, 12, 26, 9, 40, tzinfo=timezone.utc)
    insight = parse_hourly_tariff(raw, reference_local=now)
    assert insight.current_hour_price == pytest.approx(0.15)
    assert (insight.cheapest_hour, insight.peak_hour) == (9, 10)


def test_running_session_is_selected():
    insight = parse_chargersession(
        {
            "status": "ok",
            "sessions": [
                {"id": "old", "finished": True, "energy": 9.0, "charger": "m", "cost": 2.0},
                {"id": "now", "finished": False, "energy": 1.5, "charger": "m", "cost": 0.4},
            ],
        }
    )
    assert (insight.session_id, insight.state) == ("now", "active")
    assert (insight.charger_mac, insight.cost_eur) == ("m", 0.4)


def test_totals_between_extended_polls():
    prev = EnergyTotalsSnapshot(
        grid_import_kwh=1.0,
        solar_production_kwh=5.0,
        charger_energy_kwh_by_mac={"c": 3.0},
        plug_energy_kwh_by_mac={"p": 1.0},
    )
    fresh = EnergyTotalsSnapshot(grid_import_kwh=2.0, plug_energy_kwh_by_mac={"p": 1.1})
    kept = _keep_known_totals(fresh, prev)
    assert (kept.grid_import_kwh, kept.solar_production_kwh) == (2.0, 5.0)
    assert kept.charger_energy_kwh_by_mac == {"c": 3.0}
    assert kept.plug_energy_kwh_by_mac == {"p": 1.1}


async def test_stalled_request_does_not_hold_up_a_refresh(monkeypatch):
    """The previous result is used until the request that hangs has finished."""
    monkeypatch.setattr(coordinator_module, "_SLOW_FETCH_WAIT_S", 0.01)
    coordinator = object.__new__(JullixDataUpdateCoordinator)
    coordinator._slow_tasks, coordinator._slow_results = {}, {}
    release = asyncio.Event()
    calls = []

    async def fetch():
        calls.append(1)
        if len(calls) == 2:
            await release.wait()
        if len(calls) == 3:
            raise RuntimeError("down")
        return len(calls)

    assert await coordinator._fetch_slow("k", fetch) == 1
    assert await coordinator._fetch_slow("k", fetch) == 1  # hangs
    assert await coordinator._fetch_slow("k", fetch) == 1  # no second request
    assert len(calls) == 2
    release.set()
    assert await coordinator._fetch_slow("k", fetch) == 2
    with pytest.raises(RuntimeError):
        await coordinator._fetch_slow("k", fetch)
    assert await coordinator._fetch_slow("k", fetch) == 4

"""The shipped blueprints must be valid automations."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("homeassistant")
try:
    from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
    from homeassistant.components.blueprint.models import Blueprint, BlueprintInputs
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers import config_validation as cv
    from homeassistant.util.yaml import load_yaml
except ImportError:
    pytest.skip("needs the real Home Assistant package", allow_module_level=True)

FOLDER = Path(__file__).parent.parent / "blueprints" / "automation" / "jullix"

INPUTS = {
    "charge_when_cheap": {
        "charger_switch": "switch.charging",
        "charger_status": "sensor.status",
        "price_sensor": "sensor.price",
    },
    "monthly_peak_warning": {
        "current_quarter": "sensor.quarter",
        "monthly_peak": "sensor.peak",
        "warning_actions": [{"action": "notify.notify", "data": {"message": "x"}}],
    },
    "notify_grid_outage": {"notify_service": "notify.notify"},
    "solar_surplus_switch": {"grid_power": "sensor.grid", "device_switch": "switch.boiler"},
}


def test_every_blueprint_is_covered():
    assert {path.stem for path in FOLDER.glob("*.yaml")} == INPUTS.keys()


@pytest.mark.parametrize("name", sorted(INPUTS))
async def test_blueprint_is_valid(name, tmp_path):
    # Newer versions only validate templates when a Home Assistant instance is running.
    hass = HomeAssistant(str(tmp_path))
    blueprint = Blueprint(
        load_yaml(str(FOLDER / f"{name}.yaml")),
        expected_domain="automation",
        schema=AUTOMATION_BLUEPRINT_SCHEMA,
    )
    assert blueprint.metadata["source_url"].endswith(f"/{name}.yaml")
    inputs = BlueprintInputs(
        blueprint, {"use_blueprint": {"path": f"{name}.yaml", "input": INPUTS[name]}}
    )
    inputs.validate()
    config = inputs.async_substitute()
    assert cv.TRIGGER_SCHEMA(config.get("triggers", config.get("trigger")))
    assert cv.SCRIPT_SCHEMA(config.get("actions", config.get("action")))
    await hass.async_stop(force=True)

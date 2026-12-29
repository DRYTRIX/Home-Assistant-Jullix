# Jullix automations

## Find your installation ID

Services and many entity IDs need the Jullix installation UUID for your site:

- **Settings → Devices & services → Jullix → [your site]** — copy the UUID from the device page, or
- **Developer tools → States** — filter `jullix` and read the UUID from any entity id (e.g. `sensor.jullix_a1b2c3d4_e5f6_7890_abcd_ef1234567890_summary_solar`).

Examples below use `a1b2c3d4-e5f6-7890-abcd-ef1234567890` as a stand-in; replace it with your value.

## Services

All services use the `jullix` domain. `installation_id` must match a site configured in this Home Assistant instance.

| Service | Purpose |
|---------|---------|
| `jullix.set_charger_control` | Start/stop charging and set the mode (`eco`, `turbo`, `max`, `block`), `max_power` in kW (max mode), `energy_to_charge` in kWh (required for block mode) or `car_id`. Needs `charger_mac`. |
| `jullix.run_algorithm_hourly` | Trigger hourly optimization. |
| `jullix.force_algorithm_command` | Override automatic control on the gateway. Only for administrators of both Home Assistant and Jullix; automations can use it too. |
| `jullix.assign_chargersession` | Assign a car to a charge session. Needs `session_id` and `car_id`. |
| `jullix.update_tariff` | No longer supported; always fails. Manage tariffs in the Jullix portal. |

Field definitions and selectors: [`services.yaml`](../custom_components/jullix/services.yaml).

## `jullix_event` trigger

When **Fire Home Assistant events for charger, battery, and grid changes** is enabled in integration options, the integration emits `jullix_event` on meaningful transitions. Payload includes `type`, `installation_id`, `domain: jullix`, and sometimes `charger_mac`, `power_w`, `soc`, `grid_import_w`.

Automation trigger: platform `event`, `event_type: jullix_event`.

### Event types

| `type` | When |
|--------|------|
| `charger_started` / `charger_stopped` | Active above ~400 W / idle below ~150 W |
| `battery_full` / `battery_empty` | SoC ≥ 95% / ≤ 10% |
| `grid_outage` / `grid_reconnect` | Import below ~300 W for 2 polls with low home load / recovery |

### Example: notify when charging starts

```yaml
automation:
  - alias: "Jullix charger started notify"
    trigger:
      - platform: event
        event_type: jullix_event
        event_data:
          type: charger_started
    action:
      - service: notify.persistent_notification
        data:
          title: "Charging started"
          message: "Charger {{ trigger.event.data.charger_mac }} on {{ trigger.event.data.installation_id }}"
```

### Example: peak tariff warning

Requires **Cost and savings sensors** in integration options.

```yaml
automation:
  - alias: "Jullix peak tariff warning"
    trigger:
      - platform: state
        entity_id: binary_sensor.jullix_a1b2c3d4_e5f6_7890_abcd_ef1234567890_peak_tariff
        to: "on"
    action:
      - service: notify.persistent_notification
        data:
          title: "Peak tariff window"
          message: "Current hour is in a high-price period."
```

### Example: nightly optimization

```yaml
automation:
  - alias: "Jullix nightly optimization"
    trigger:
      - platform: time
        at: "23:30:00"
    action:
      - service: jullix.run_algorithm_hourly
        data:
          installation_id: "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
```

### Example: charge when electricity is cheap

Use the **Current hour price** or **Cheap energy window** sensors (requires **Cost and savings sensors** in options), or import the `charge_when_cheap` blueprint below.

## Blueprints

| Blueprint | What it does | |
|-----------|--------------|---|
| [`charge_when_cheap`](../blueprints/automation/jullix/charge_when_cheap.yaml) | Charge while the electricity price is below a limit. Needs **Cost and savings sensors**. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FDRYTRIX%2FHome-Assistant-Jullix%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fjullix%2Fcharge_when_cheap.yaml) |
| [`monthly_peak_warning`](../blueprints/automation/jullix/monthly_peak_warning.yaml) | Warn when the current quarter-hour comes close to the monthly peak. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FDRYTRIX%2FHome-Assistant-Jullix%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fjullix%2Fmonthly_peak_warning.yaml) |
| [`solar_surplus_switch`](../blueprints/automation/jullix/solar_surplus_switch.yaml) | Turn a switch on while exporting solar power and off when importing. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FDRYTRIX%2FHome-Assistant-Jullix%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fjullix%2Fsolar_surplus_switch.yaml) |
| [`notify_grid_outage`](../blueprints/automation/jullix/notify_grid_outage.yaml) | Send a notification on a grid outage event. | [Import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FDRYTRIX%2FHome-Assistant-Jullix%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fjullix%2Fnotify_grid_outage.yaml) |

With the *Block* mode, set **Energy to charge** before you use `charge_when_cheap`.

## Services vs buttons

- **Run hourly optimization** — available as a **button** on the System device and as `jullix.run_algorithm_hourly`.

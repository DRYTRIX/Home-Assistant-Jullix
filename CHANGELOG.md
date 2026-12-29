# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.16.0] - 2026-12-29

Follows the review for the default HACS catalog.

### Fixed

- A rejected token and a Jullix outage are reported. They used to pass as missing data: entities went unknown while Connection health said `ok`. Entities now keep their last known value, Connection health shows the problem and the log has one warning per outage. Values from a local Jullix-Direct device keep updating.
- Home Assistant asks for a new token when Jullix rejects the current one. The login flow never started, and it checked the old token again instead of showing the form. The custom repair for this, which did nothing, is gone.
- The API token is hidden while you type it.
- `set_charger_control` returns an error when the **Charger controls** option is off. It used to keep working.
- The integration never picks a charging power or mode itself. Max mode used 11 kW and switching on used Eco when nothing was known; both now ask you to choose.
- **Download diagnostics** is available. It was documented, but Home Assistant could not find it. Installation and device names are left out.

### Changed

- `force_algorithm_command` is only for Home Assistant administrators. Automations can still use it.
- **Usage statistics are opt-in.** They are off unless you turn them on, during setup or in the options. The update turns them off for existing installations too, because they used to be on by default. Turn them on again if you want to share them.

## [1.15.1] - 2026-12-26

### Fixed

- **Install census** says goodbye when sharing is turned off, as documented. With a single config entry it never did, because the options reload forgot that sharing was on. Deleting the integration also says goodbye.
- **Install census** sends at most one heartbeat a day. Every reload and restart used to send one.
- Sensors, binary sensors and switches have a value right after a restart or reload. They stayed unknown until the next poll, although the data was already there.
- Adding the integration no longer leaves a connection open, which Home Assistant logged as an error.
- Home Assistant no longer warns about a deprecated device lookup, which stops working in 2027.8.

### Changed

- **Install census**: the receiver now looks up your country from the IP address of the ping and stores only the country, never the address. The form text and the privacy page say so.

## [1.15.0] - 2026-12-26

Compared with the Jullix wiki and Platform API; control requests and several responses did not match.

### Fixed

- **Code owner** in `manifest.json` is `@evilguy4000`, the maintainer. `@dries` is an unrelated GitHub user.
- **All write requests** are sent as `multipart/form-data`, as the API specifies, instead of JSON (#45).
- **Charger control** uses the documented fields. Switching off sends mode `invalid`; there is no `enabled` field. Max mode always sends a power, and block mode an amount of energy.
- **Charger switch state** follows the charging mode. It used to show *on* whenever the charger was online.
- **Plug control** sends the numeric `cmd`, and the switch shows the relay state instead of whether the plug is online.
- Changing **Max power** while the charger is off no longer tries to start eco charging.
- **Weather alarm** no longer counts an empty alert list as an alarm.
- Response parsing for charger status, energy and events, plug energy, savings, monthly total, hourly prices, tariff, charge sessions, installation name, submeters, and cloud grid import/export totals.
- A stalled savings request no longer holds up the other sensors.
- **Current hour price** no longer uses the device class `monetary`, which does not allow its state class.
- Energy totals update on every refresh again instead of only on extended polls.

### Added

- **Entities:** charger car select, energy to charge (block mode), plug operation select (automatic / forced on / forced off), EMS mode, optimizer mode, monthly peak, gas, water, car / smart plug / heat pump power, and plug working mode.
- `set_charger_control`: `energy_to_charge` and `car_id`.
- **Dutch and French** translations of entities, settings and services.
- **Blueprints:** charge when electricity is cheap, monthly peak warning, and run a device on solar surplus.
- Charger choices (last mode, max power, energy to charge, car) survive a restart.
- `force_algorithm_command`: `command_value`, `inverter_power`, `curtail_power`, `charger_current`, and `charger_three_phase`.

### Changed

- `assign_chargersession` requires `car_id`. `charger_mac` is still accepted but not sent.
- `set_charger_control` with only `max_power`, `energy_to_charge` or `car_id` fails when the charger is not charging. Add a mode, or `enabled: true`.
- `force_algorithm_command`: `command` requires `command_value`.
- Entity names follow the language set in Home Assistant. Entity IDs of existing entities do not change.
- Cost sensors use the unit EUR and state class `total`.

### Removed

- **Tariff select**, and `update_tariff` now fails with an explanation. Jullix has no single/dual setting: that endpoint rewrites the prices of an existing contract, which Jullix advises against.

## [1.14.0] - 2026-12-08

### Fixed

- **Charge session sensors:** extended poll results for `chargersession` and hourly tariff are now assigned onto the installation snapshot (they were fetched but dropped).
- **Charger/plug list parsing:** accept `{"data": ...}` envelopes and single-device objects from the cloud list endpoints.

### Added

- **Repair + warning** when local/detail charger telemetry exists but the cloud charger list is empty (no control entities; common for some Eneco-managed chargers). See [troubleshooting](docs/troubleshooting.md#charger-controls-missing--invalid_mac).
- Clearer `set_charger_control` error when the API returns `INVALID_MAC`, plus MAC separator normalization for service calls.

### Changed

- **Install census** is on by default for new installs (opt-out). Existing entries that already disabled it stay off. See [docs/privacy.md](docs/privacy.md).

## [1.13.0] - 2026-12-06

### Added

- **Install census:** anonymous usage ping to the shared DryTrix census (`https://analytics.timetracker.drytrix.com`), same receiver as TimeTracker. Configurable under integration options. See [docs/privacy.md](docs/privacy.md).

## [1.12.2] - 2026-11-11

### Fixed

- **Hassfest:** removed `aiohttp` from manifest `requirements` (provided by Home Assistant core).
- **Zeroconf discovery:** stop re-prompting to add Jullix after it is already configured (unique_id mismatch between discovery and the config entry).

## [1.12.1] - 2026-11-11

### Fixed

- **Statistics sensors** parse the current `period1`/`period2` API shape so daily/monthly/yearly home energy and breakdown attributes populate instead of staying unknown.
- **Charger switch** no longer crashes when API `state`/`status` is an integer.
- **Tariff sensor** unwraps `{"status","tariff":{...}}` envelopes and keeps state under 255 characters.
- **Weather forecast sensor** reads hourly `{time, data}` lists (temperature + attributes) instead of stringifying the whole payload.
- **Device registry:** child devices use `via_device_id` after hub registration (clears HA `via_device` deprecation warnings).
- **Session energy / cost** state classes corrected (`TOTAL_INCREASING` / `TOTAL`) for long-term statistics.
- **Virtual chargers** skipped at discovery; idle charger energy/power report `0`; mode/max power fall back to config defaults.
- **Solar prediction** marks unavailable with `reason=empty_prediction` when pvpredict returns empty series.

### Removed

- **Energy rolling 7 days** entity — the statistics API does not return dated daily rows this sensor expected. Existing entities can be removed from the entity registry after upgrade. Delete any leftover virtual-charger device in the UI if present.

## [1.12.0] - 2026-06-26

### Added

- **CI:** `scripts/check-docs-placeholders.sh` blocks common template leftovers in user-facing docs (runs in HACS validation workflow).
- **HACS publish checklist** expanded with human-review documentation quality criteria and PR reply template.

### Changed

- **README** streamlined for install, setup, and options; services, automations, Energy Dashboard templates, and Lovelace examples moved to [docs/automations.md](docs/automations.md) and [docs/troubleshooting.md](docs/troubleshooting.md).
- **info.md** and [docs/README.md](docs/README.md) aligned with README (HACS 2.0 renders README as storefront).
- **docs/architecture.md**, **docs/entities.md**, and **docs/screenshots/README.md** updated for local EMS, button/select platforms, and current screenshot assets.

### Fixed

- **Framework:** `CONFIG_SCHEMA` registered for config-entry-only domain setup (`config_entry_only_config_schema`).
- **Tests:** Home Assistant stubs support `config_entry_only_config_schema` when core is not installed.

## [1.11.0] - 2026-06-26

### Added

- **Local EMS (Jullix-Direct) sensors:** grid power in/out, net power, dual-tariff import/export (T1/T2), phase voltages (L1–L3), water usage, EV battery SOC, charger temperature, max current, and charger state — registered when a local gateway host is configured and populated when **Merge local Jullix-Direct data** is enabled.
- **Local EMS binary sensors:** EV charger occupied, EV three phase active, battery fault, solar fault (same host + merge requirements).
- **Battery voltage** sensor on the Battery device when voltage data is available from detail or local EMS.

## [1.10.2] - 2026-06-25

### Fixed

- **Integration setup** failed when loading switch, number, or select platforms because top-level platform modules imported `JullixInstallationSnapshot` from `..models` instead of `.models` (`ModuleNotFoundError: No module named 'custom_components.models'`).

## [1.10.1] - 2026-06-25

### Fixed

- **Integration setup** failed on load because `async_setup()` did not accept Home Assistant's `config` argument (`TypeError: async_setup() takes 1 positional argument but 2 were given`).

## [1.10.0] - 2026-06-25

### Added

- **Home Assistant framework:** config-entry deduplication, Repairs issues (auth/API/local EMS), device diagnostics, service unload when the last entry is removed, API client session cleanup, `quality_scale: bronze`.
- **Energy Dashboard sensors:** grid import/export kWh, solar production kWh, per-plug cumulative energy, per-charger energy total (when API provides lifetime totals); per-plug energy fetched on extended polls.
- **Button** platform — **Run hourly optimization** on the System device.
- **Tariff select** entity when cost sensors are enabled.
- **Dynamic entity discovery** for new chargers/plugs after setup (sensors, switches, selects, numbers).
- **Session history sensors** — last session energy and session ID when session history option is on.
- **Docs:** [Quality scale](docs/quality-scale.md), [Automations](docs/automations.md), grid-outage blueprint; expanded Energy Dashboard mapping in troubleshooting.

### Changed

- **Energy statistics** option defaults to on for new entries.
- **Local EMS merge** applies when the config entry has a single installation (unchanged) or to the first site in multi-site entries; consecutive local failures surface a repair issue.
- **Battery history backfill** matches slots by `localid` / device id when list lengths differ.

### Fixed

- **Charger mode** and **max power** entities read control state from the installation snapshot (not a dict on coordinator data).

## [1.9.0] - 2026-06-25

### Added

- **Battery energy sensors** — per-battery **Energy charged** and **Energy discharged** (`device_class: energy`, `state_class: total_increasing`) for Home Assistant's Energy Dashboard, sourced from Jullix-Direct EMS and cloud battery energy history ([#21](https://github.com/DRYTRIX/Home-Assistant-Jullix/issues/21)).

### Fixed

- **Local EMS battery merge** — unwrap the `{"data": [...]}` envelope from `/api/ems/battery` and do not replace cloud battery slots when local parsing yields no devices.

## [1.8.0] - 2026-06-24

### Added

- **Brand assets** in `custom_components/jullix/brand/` (HA 2026.3+ local brands) and **`contrib/home-assistant-brands/jullix/`** for upstream [home-assistant/brands](https://github.com/home-assistant/brands) PRs — see [docs/brands.md](docs/brands.md).
- **Extended API wiring:** installation metadata, per-charger status/energy/events, algorithm settings/results/usage/PV predict (extended poll).
- **Service** `jullix.force_algorithm_command` to send optimizer force commands.
- **Docs:** [HACS default catalog checklist](docs/hacs-publish.md).

### Changed

- Installation **device names** use the Jullix site name from `get_installation` when available.
- Removed unused **`OPTION_DEFAULT_INSTALL`** constant.

### Fixed

- **Options flow ("Configure")** raised a 500 Internal Server Error on Home Assistant 2025.12+ because the options flow handler was constructed with the now-removed `config_entry` constructor argument ([#21](https://github.com/DRYTRIX/Home-Assistant-Jullix/issues/21)).
- **Initial setup** could fail to finish validating the API token: the token-validation progress step returned a form result directly instead of handing off via `async_show_progress_done`, which Home Assistant's config flow manager rejects, silently breaking the flow.

## [1.7.1] - 2026-03-29

### Fixed

- **Config flow:** import **`ZeroconfServiceInfo`** from supported Home Assistant locations (and tolerate minimal environments without the **zeroconf** package).
- **Config flow / translations:** **`progress.validate_token`** uses a flat string value so the token validation step shows the correct message.

### Changed

- **Setup:** load **`JullixDataUpdateCoordinator`** and **`SessionHistoryRecorder`** only when applying a config entry (lighter module import path).
- **`derived`:** re-export **`format_hour_hint`** and **`estimate_session_cost_eur`** for reuse and tests.
- **`manifest.json`:** conventional key ordering (documentation block before **zeroconf**).

### Tests

- Stronger **homeassistant** stubs when the full core package is not installed (**`DataUpdateCoordinator`** base, **`util.dt`**, **`ServiceValidationError`**, frame helper).
- Config flow tests avoid double-scheduling the validation task; coordinator tests assign **`data`** like the real refresh path.

## [1.7.0] - 2026-03-29

### Added

- **Binary sensor** platform (for example peak tariff when the cost data path is enabled).
- Optional **`jullix_event`** firing for charger, battery, and grid-style transitions.
- Optional **session history** (last records in Home Assistant storage).
- **Modular layout:** `models/` installation snapshot, `sensors/` factories, `derived/` helpers, `features.py` for adaptive and extended polling, `runtime_state.py`, `device_helpers.py`.
- **Translations** under `translations/` (English).
- **Documentation:** [Architecture](docs/architecture.md), [Feature tiers](docs/features.md), [Development](docs/development.md), [Troubleshooting](docs/troubleshooting.md), [Releasing](docs/releasing.md), and [Screenshots](docs/screenshots/README.md).
- Tests for derived helpers, events, and models; shared **fixtures** under `tests/fixtures/`.

### Changed

- **Coordinator** and entity setup refactored around the snapshot model and optional API fetch groups.
- **Config flow** and **options** extended for events, session history, insights, adaptive polling, and related toggles.
- **README** and HACS **`info.md`** updated for the current feature set and doc links.
- **CI:** separate workflow job installs Home Assistant (`>=2024.12.0`) and runs config flow and entity tests; unit-test job keeps using `requirements-test-ci.txt`.

## [1.6.1]

### Fixed

- Tests: fix coordinator mock so all API methods are `AsyncMock`s (resolves `object MagicMock can't be used in 'await' expression` in CI).

## [1.6.0]

### Added

- Energy statistics sensors (daily / monthly / yearly, optional).
- Weather alarm sensor.
- Cost total this month (when cost sensors are enabled).
- `jullix.update_tariff` service.
- Integration option “Enable energy statistics sensors”.

### Changed

- Extended API client and coordinator tests; config flow test fixes; live API smoke tests for cost, tariff, algorithm, weather, and statistics.

## [1.5.2]

### Fixed

- Documentation: fix screenshot references (remove deleted energy placeholder; README and `info.md` use existing screenshots only).

## [1.5.1]

### Fixed

- Hassfest: remove invalid `icon` key from `manifest.json`.

### Changed

- README: add repository setup (HACS description / topics) section.

## [1.5.0]

### Added

- CI uses `requirements-test-ci.txt` for faster unit tests (config flow and entity tests skipped in CI).
- Hassfest validation workflow.
- `REPO_SETUP.md` and documentation updates.

### Changed

- Config flow test fix (options flow handler).

## [1.4.0]

### Changed

- API client: use `ThreadedResolver` for aiohttp (improved DNS compatibility).
- HACS brand icon; test updates.

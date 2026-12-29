"""Charger and plug control semantics of the Jullix Platform API.

Chargers have no on/off flag: charging runs while ``mode`` is eco, turbo, max or
block, and ``invalid`` stops it. ``max_power`` only applies to max mode and
``energy_to_charge`` only to block mode, so both can be chosen up front and are
remembered (``ChargerPrefs``) until the matching mode is started.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from homeassistant.exceptions import HomeAssistantError

from .api import JullixApiError
from .models import JullixInstallationSnapshot
from .models.util import normalize_charger_mac, safe_float, unwrap_key

CHARGER_MODES = ["eco", "turbo", "max", "block"]
CHARGER_MODE_OFF = "invalid"
# Numeric modes reported by the local /api/ems/charger endpoint.
_NUMERIC_MODES = [CHARGER_MODE_OFF, *CHARGER_MODES]

PLUG_OFF = 0
PLUG_ON = 1
PLUG_AUTO = 2
PLUG_OPERATIONS = {"off": PLUG_OFF, "on": PLUG_ON, "auto": PLUG_AUTO}


@dataclass
class ChargerPrefs:
    """Choices made in Home Assistant that apply to the next charging session."""

    mode: str | None = None
    max_power: float | None = None
    energy_to_charge: float | None = None
    car_id: str | None = None


def charger_prefs(coordinator: Any, mac: str) -> ChargerPrefs:
    """Return the (mutable) preferences for a charger."""
    store = getattr(coordinator, "charger_prefs", None)
    if not isinstance(store, dict):
        return ChargerPrefs()
    return store.setdefault(normalize_charger_mac(mac), ChargerPrefs())


async def async_save_charger_prefs(coordinator: Any) -> None:
    """Persist the preferences of all chargers."""
    store = getattr(coordinator, "charger_prefs_store", None)
    if store is not None:
        await store.async_save(coordinator.charger_prefs)


def _normalize_mode(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return _NUMERIC_MODES[value] if 0 <= value < len(_NUMERIC_MODES) else None
    mode = str(value).lower()
    return mode if mode in _NUMERIC_MODES else None


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class ChargerState:
    """Charger control state combined from the list, status, detail and control data."""

    mode: str | None
    max_power: float | None
    energy_to_charge: float | None
    session_energy: float | None
    car_id: str | None
    car_name: str | None
    config: dict[str, Any]

    @property
    def active_mode(self) -> str | None:
        """Mode of the running session, or None when charging is off or unknown."""
        return self.mode if self.mode in CHARGER_MODES else None

    @property
    def default_mode(self) -> str | None:
        mode = _normalize_mode(self.config.get("default_mode"))
        return mode if mode in CHARGER_MODES else None

    @property
    def default_max_power(self) -> float | None:
        """Power chosen in Jullix. ``max_mode_limit`` is only a limit, not a choice."""
        return safe_float(self.config.get("default_max_mode_power")) or None


def charger_state(snap: JullixInstallationSnapshot | None, mac: str) -> ChargerState:
    """Combine every source that describes a charger; the control endpoint wins."""
    raw: dict[str, Any] = {}
    status: dict[str, Any] = {}
    row: dict[str, Any] = {}
    ctrl: dict[str, Any] = {}
    if snap is not None:
        want = normalize_charger_mac(mac)
        raw = next(
            (c.raw for c in snap.chargers if normalize_charger_mac(c.mac) == want), {}
        )
        status = _as_dict(
            unwrap_key(_by_mac(snap.charger_status_by_mac, want), "charger")
        )
        ctrl = _as_dict(unwrap_key(_by_mac(snap.charger_control, want), "control"))
        row = next(
            (
                r
                for r in snap.charger_detail_rows
                if normalize_charger_mac(str(r.get("id", ""))) == want
            ),
            {},
        )

    config: dict[str, Any] = {}
    for src in (status, row, raw, ctrl):
        config.update(_as_dict(src.get("config")))

    def first(key: str) -> Any:
        for src in (ctrl, _as_dict(ctrl.get("config")), raw, row, status):
            if src.get(key) is not None:
                return src[key]
        return None

    mode = None
    for src in (ctrl, _as_dict(ctrl.get("config")), raw, row, status):
        mode = _normalize_mode(src.get("mode"))
        if mode is not None:
            break

    car = first("car")
    car = car if isinstance(car, dict) else {}
    session_energy = safe_float(raw.get("energy"))
    if session_energy is None:
        # Not from the detail row: the local API reports a lifetime counter there.
        session_energy = safe_float(status.get("energy"))
    return ChargerState(
        mode=mode,
        max_power=safe_float(first("max_power")),
        energy_to_charge=safe_float(first("energy_to_charge")),
        session_energy=session_energy,
        car_id=str(car["id"]) if car.get("id") is not None else None,
        car_name=str(car["name"]) if car.get("name") is not None else None,
        config=config,
    )


def _by_mac(source: dict[str, Any], want: str) -> Any:
    return next((v for k, v in source.items() if normalize_charger_mac(k) == want), None)


def resume_mode(state: ChargerState, prefs: ChargerPrefs) -> str:
    """Mode to use when charging is switched on without naming one."""
    mode = state.active_mode or prefs.mode or state.default_mode
    if mode is None:
        raise HomeAssistantError(
            "No charging mode is known for this charger yet. Select a mode on the "
            "charger, or pass one, to start charging."
        )
    return mode


def build_charger_control(
    state: ChargerState,
    prefs: ChargerPrefs,
    mode: str,
    *,
    max_power: float | None = None,
    energy_to_charge: float | None = None,
    car_id: str | None = None,
) -> dict[str, Any]:
    """Build the form fields for ``PUT /charger/{mac}/control``."""
    car = car_id or prefs.car_id or state.car_id
    if mode == CHARGER_MODE_OFF:
        return {
            "car_id": car,
            "energy_to_charge": 0,
            "max_power": 0,
            "mode": CHARGER_MODE_OFF,
        }

    power = max_power if max_power is not None else state.max_power or 0
    if mode == "max" and max_power is None:
        power = (
            prefs.max_power
            or (state.max_power if state.active_mode == "max" else None)
            or state.default_max_power
        )
        if not power:
            raise HomeAssistantError(
                "Max mode needs a charging power. Set 'Max power' on the charger "
                "first, or pass max_power."
            )

    energy = energy_to_charge
    if mode == "block":
        if energy is None:
            energy = prefs.energy_to_charge
        if energy:
            # The API counts from the start of the session, so when a running session
            # is switched to block, what it already charged has to be added.
            if state.active_mode not in (None, "block"):
                energy += state.session_energy or 0
        else:
            energy = state.energy_to_charge
        if not energy:
            raise HomeAssistantError(
                "Block mode needs the amount of energy to charge. Set 'Energy to "
                "charge' on the charger first, or pass energy_to_charge."
            )
    elif energy is None:
        energy = state.energy_to_charge or 0

    return {
        "car_id": car,
        "energy_to_charge": energy,
        "max_power": power,
        "mode": mode,
    }


async def async_set_charger_mode(
    coordinator: Any,
    api_client: Any,
    install_id: str,
    mac: str,
    mode: str | None,
    **overrides: Any,
) -> None:
    """Start charging in a mode (None = resume) or stop with ``invalid``."""
    snap = coordinator.data.get(install_id)
    state = charger_state(snap, mac)
    prefs = charger_prefs(coordinator, mac)
    cars = _by_mac(snap.charger_cars_by_mac, normalize_charger_mac(mac)) if snap else None
    if cars and prefs.car_id not in {str(car["id"]) for car in cars}:
        prefs.car_id = None  # The remembered car is no longer linked to this charger.
    target = mode or resume_mode(state, prefs)
    payload = build_charger_control(state, prefs, target, **overrides)
    await async_write(api_client.set_charger_control(mac, payload))
    # Remember the mode, so that switching off and on again resumes it.
    if target == CHARGER_MODE_OFF:
        prefs.mode = state.active_mode or prefs.mode
    else:
        prefs.mode = target
        prefs.car_id = None  # The API knows the car now; follow later changes there.
    await async_save_charger_prefs(coordinator)
    await coordinator.async_request_refresh()


async def async_write(call: Any) -> Any:
    """Await an API write and turn API errors into errors the UI can show."""
    try:
        return await call
    except JullixApiError as err:
        if "INVALID_MAC" in str(err):
            raise HomeAssistantError(
                "Jullix cloud does not know this device (INVALID_MAC). Use the cloud id "
                "from a Jullix charger device if present. Some Eneco-managed chargers "
                "appear in the portal / local EMS but are not controllable via the "
                "cloud API."
            ) from err
        raise HomeAssistantError(f"Jullix rejected the command: {err}") from err


def plug_sources(
    snap: JullixInstallationSnapshot, mac: str
) -> list[dict[str, Any]]:
    """Plug list entry first, then the matching detail row."""
    want = normalize_charger_mac(mac)
    out = [p.raw for p in snap.plugs if normalize_charger_mac(p.mac) == want]
    out.extend(
        r
        for r in snap.plug_detail_rows
        if normalize_charger_mac(str(r.get("id", ""))) == want
    )
    return out


def plug_operation(*sources: dict[str, Any]) -> str | None:
    """Requested plug operation (off / on / auto) from the numeric ``state``."""
    for src in sources:
        value = src.get("state")
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        for name, number in PLUG_OPERATIONS.items():
            if value == number:
                return name
    return None


def plug_operation_options(plug_mode: Any) -> list[str]:
    """Operations Jullix offers for a plug working mode."""
    if plug_mode == "monitoring":
        return ["off", "on"]
    if plug_mode == "boiler":
        return ["auto", "on"]
    return ["auto", "on", "off"]


def plug_is_on(*sources: dict[str, Any]) -> bool | None:
    """Actual relay state. ``active`` is ignored: it means *online*, not *on*."""
    for src in sources:
        for key in ("relay", "plug_state", "enabled", "on"):
            if isinstance(src.get(key), bool):
                return src[key]
    operation = plug_operation(*sources)
    if operation in ("on", "off"):
        return operation == "on"
    for src in sources:
        for key in ("state", "status"):
            value = src.get(key)
            if isinstance(value, str) and value.lower() in ("on", "off"):
                return value.lower() == "on"
    return None

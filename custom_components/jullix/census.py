"""Anonymous install census client (schema 3; opt-in).

Posts a fixed privacy-safe JSON payload to the shared DryTrix census receiver
(same URL as TimeTracker). Nothing is sent when the option is off, except one
goodbye when sharing is turned off or the integration is removed.
"""

from __future__ import annotations

import asyncio
import logging
import platform
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from aiohttp import ClientTimeout

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration

from .const import (
    CENSUS_APP,
    CENSUS_DIMS_KEYS,
    CENSUS_EVENTS,
    CENSUS_FEATURES,
    CENSUS_FEATURES_SET,
    CENSUS_SCHEMA_VERSION,
    CENSUS_TOP_LEVEL_KEYS,
    CENSUS_URL,
    CONF_INSTALL_IDS,
    DOMAIN,
    OPTION_ENABLE_ADAPTIVE_POLLING,
    OPTION_ENABLE_CENSUS,
    OPTION_ENABLE_CHARGER_CONTROL,
    OPTION_ENABLE_CHARGER_SESSION,
    OPTION_ENABLE_COST,
    OPTION_ENABLE_EVENTS,
    OPTION_ENABLE_INSIGHTS,
    OPTION_ENABLE_PLUG_CONTROL,
    OPTION_ENABLE_SESSION_HISTORY,
    OPTION_ENABLE_STATISTICS,
    OPTION_USE_LOCAL,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
STORE_KEY = f"{DOMAIN}.census"
HEARTBEAT_INTERVAL = timedelta(hours=24)
# Reloads and restarts also report; the receiver takes 5 pings a day per install.
# A bit under a day, so the daily timer is never skipped.
MIN_HEARTBEAT_GAP = timedelta(hours=20)
_META_KEY = "_census"

# Map option keys → census feature allowlist names
_FEATURE_OPTION_MAP: tuple[tuple[str, str, bool], ...] = (
    (OPTION_ENABLE_COST, "cost", False),
    (OPTION_ENABLE_STATISTICS, "statistics", True),
    (OPTION_ENABLE_CHARGER_CONTROL, "charger_control", True),
    (OPTION_ENABLE_PLUG_CONTROL, "plug_control", True),
    (OPTION_ENABLE_INSIGHTS, "insights", True),
    (OPTION_ENABLE_EVENTS, "events", True),
    (OPTION_ENABLE_ADAPTIVE_POLLING, "adaptive_polling", False),
    (OPTION_ENABLE_CHARGER_SESSION, "charger_session", True),
    (OPTION_ENABLE_SESSION_HISTORY, "session_history", False),
)


def _bucket_site_count(n: int) -> str:
    if n <= 1:
        return "1"
    if n <= 5:
        return "2-5"
    return "6+"


def _normalize_locale(hass: HomeAssistant) -> str:
    raw = (getattr(hass.config, "language", None) or "unknown").strip()
    if not raw or raw == "unknown":
        return "unknown"
    # Only language + region is cut to 5 characters; zh-Hans has a script, not a region.
    parts = raw.split("-")
    if len(parts) >= 2 and len(parts[0]) == 2 and len(parts[1]) == 2:
        return f"{parts[0]}_{parts[1]}"
    return "_".join(parts)[:16]


def _ha_version_mm(hass: HomeAssistant) -> str:
    try:
        ver = str(getattr(hass.config, "version", "") or "")
        parts = ver.split(".")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            return f"{parts[0]}.{parts[1]}"
    except Exception:  # noqa: BLE001 — fail-open for census dims
        pass
    return "unknown"


def _tri_bool(value: bool | None) -> bool | str:
    if value is True:
        return True
    if value is False:
        return False
    return "unknown"


def sanitize_census_payload(data: dict[str, Any]) -> dict[str, Any] | None:
    """Drop undeclared keys; enforce feature allowlist; strip previous_version unless upgraded."""
    if not isinstance(data, dict):
        return None

    event = data.get("event")
    if event not in CENSUS_EVENTS:
        return None

    clean: dict[str, Any] = {}
    for key in CENSUS_TOP_LEVEL_KEYS:
        if key in ("previous_version", "dims"):
            continue
        if key in data:
            clean[key] = data[key]

    clean["event"] = event
    clean["schema_version"] = CENSUS_SCHEMA_VERSION
    clean["app"] = CENSUS_APP

    if event == "upgraded":
        prev = data.get("previous_version")
        if prev is not None and str(prev).strip():
            clean["previous_version"] = str(prev)[:64]

    raw_dims = data.get("dims")
    dims_in = raw_dims if isinstance(raw_dims, dict) else {}
    dims: dict[str, Any] = {}
    for key in CENSUS_DIMS_KEYS:
        if key == "features":
            continue
        if key in dims_in:
            dims[key] = dims_in[key]

    raw_features = dims_in.get("features", [])
    if not isinstance(raw_features, (list, tuple)):
        raw_features = []
    seen: set[str] = set()
    for feature in raw_features:
        if feature in CENSUS_FEATURES_SET and feature not in seen:
            seen.add(feature)
    dims["features"] = [f for f in CENSUS_FEATURES if f in seen]

    clean["dims"] = dims
    return {k: clean[k] for k in sorted(clean.keys())}


def collect_enabled_features(entries: list[ConfigEntry]) -> list[str]:
    """Union of enabled option flags across loaded entries (allowlisted order)."""
    found: set[str] = set()
    for entry in entries:
        options = entry.options or {}
        for option_key, feature, default in _FEATURE_OPTION_MAP:
            if bool(options.get(option_key, default)):
                found.add(feature)
    return [f for f in CENSUS_FEATURES if f in found]


def collect_presence_dims(hass: HomeAssistant) -> dict[str, bool | str]:
    """Coarse hardware presence from coordinator snapshots (never IDs/names)."""
    has_battery: bool | None = None
    has_charger: bool | None = None
    has_solar: bool | None = None

    dom = hass.data.get(DOMAIN)
    if not isinstance(dom, dict):
        return {
            "has_battery": "unknown",
            "has_charger": "unknown",
            "has_solar": "unknown",
        }

    for data in dom.values():
        if not isinstance(data, dict):
            continue
        coordinator = data.get("coordinator")
        if coordinator is None or not getattr(coordinator, "data", None):
            continue
        for snap in coordinator.data.values():
            if snap is None:
                continue
            slots = getattr(snap, "battery_slots", ()) or ()
            if slots:
                has_battery = True
            elif has_battery is None:
                has_battery = False

            chargers = getattr(snap, "chargers", ()) or ()
            if chargers:
                has_charger = True
            elif has_charger is None:
                has_charger = False

            solar = getattr(snap, "solar_detail", None)
            solar_power = None
            if solar is not None and hasattr(solar, "power_watts"):
                try:
                    solar_power = solar.power_watts()
                except Exception:  # noqa: BLE001
                    solar_power = None
            powers = getattr(getattr(snap, "power_summary", None), "powers", None) or {}
            summary_solar = powers.get("solar") if isinstance(powers, dict) else None
            solar_raw = getattr(solar, "raw", None) if solar is not None else None
            if solar_power is not None or summary_solar is not None or (
                isinstance(solar_raw, dict) and solar_raw
            ):
                has_solar = True
            elif has_solar is None:
                has_solar = False

    return {
        "has_battery": _tri_bool(has_battery),
        "has_charger": _tri_bool(has_charger),
        "has_solar": _tri_bool(has_solar),
    }


def any_entry_uses_local(entries: list[ConfigEntry]) -> bool:
    for entry in entries:
        options = entry.options or {}
        if bool(options.get(OPTION_USE_LOCAL, False)):
            return True
    return False


def site_count_across_entries(entries: list[ConfigEntry]) -> int:
    ids: set[str] = set()
    for entry in entries:
        for iid in entry.data.get(CONF_INSTALL_IDS, []) or []:
            ids.add(str(iid))
    return len(ids)


def census_opted_in(entries: list[ConfigEntry]) -> bool:
    return any(bool((e.options or {}).get(OPTION_ENABLE_CENSUS, False)) for e in entries)


class JullixCensusClient:
    """Domain-level census client: one install_id per Home Assistant instance."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store = Store(hass, STORE_VERSION, STORE_KEY)
        self._data: dict[str, Any] = {}
        self._unsub_interval: Any | None = None
        self._app_version: str = "unknown"
        self._started = False

    async def async_load(self) -> None:
        loaded = await self._store.async_load()
        if isinstance(loaded, dict):
            self._data = loaded
        else:
            self._data = {}
        if not self._data.get("install_id"):
            self._data["install_id"] = str(uuid.uuid4())
            await self._store.async_save(self._data)
        try:
            integration = await async_get_integration(self.hass, DOMAIN)
            self._app_version = str(integration.version or "unknown")[:64]
        except Exception:  # noqa: BLE001
            self._app_version = "unknown"

    def _entries(self) -> list[ConfigEntry]:
        return list(self.hass.config_entries.async_entries(DOMAIN))

    def build_payload(
        self, event: str, previous_version: str | None = None
    ) -> dict[str, Any]:
        if event not in CENSUS_EVENTS:
            raise ValueError(f"invalid census event: {event}")

        entries = self._entries()
        presence = collect_presence_dims(self.hass)
        payload: dict[str, Any] = {
            "schema_version": CENSUS_SCHEMA_VERSION,
            "app": CENSUS_APP,
            "install_id": str(self._data.get("install_id")),
            "event": event,
            "app_version": self._app_version,
            "install_method": "source",
            "platform": (platform.system() or "unknown")[:64],
            "architecture": (platform.machine() or "unknown")[:64],
            "release_channel": "stable",
            "locale": _normalize_locale(self.hass),
            "dims": {
                "site_count_bucket": _bucket_site_count(site_count_across_entries(entries)),
                "use_local": any_entry_uses_local(entries),
                "ha_version": _ha_version_mm(self.hass),
                "features": collect_enabled_features(entries),
                "has_battery": presence["has_battery"],
                "has_charger": presence["has_charger"],
                "has_solar": presence["has_solar"],
            },
        }
        if event == "upgraded" and previous_version:
            payload["previous_version"] = str(previous_version)[:64]

        sanitized = sanitize_census_payload(payload)
        if sanitized is None:
            raise ValueError(f"invalid census event: {event}")
        return sanitized

    async def _post(self, payload: dict[str, Any]) -> bool:
        clean = sanitize_census_payload(payload)
        if not clean:
            return False
        if not CENSUS_URL:
            return False

        url = f"{CENSUS_URL.rstrip('/')}/v1/ping"
        session = async_get_clientsession(self.hass)
        try:
            async with session.post(
                url,
                json=clean,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": f"Jullix-Census/{clean.get('app_version', 'unknown')}",
                },
                timeout=ClientTimeout(total=5),
            ) as response:
                ok = response.status in (200, 204)
                if ok:
                    _LOGGER.debug("census.ok event=%s status=%s", clean.get("event"), response.status)
                    self._data["last_ping_at"] = datetime.now(timezone.utc).isoformat()
                    self._data["last_reported_version"] = str(
                        clean.get("app_version") or "unknown"
                    )[:64]
                    await self._store.async_save(self._data)
                else:
                    _LOGGER.warning(
                        "census.fail event=%s status=%s", clean.get("event"), response.status
                    )
                return ok
        except Exception as exc:  # noqa: BLE001 — fail-open
            _LOGGER.warning("census.fail event=%s error=%s", clean.get("event"), exc)
            return False

    async def async_send_first_seen(self) -> bool:
        if self._data.get("first_seen_sent_at"):
            return False
        payload = self.build_payload("first_seen")
        if await self._post(payload):
            self._data["first_seen_sent_at"] = datetime.now(timezone.utc).isoformat()
            await self._store.async_save(self._data)
            return True
        return False

    async def async_send_heartbeat(self) -> bool:
        return await self._post(self.build_payload("heartbeat"))

    async def async_send_upgraded_if_needed(self) -> bool:
        previous = (self._data.get("last_reported_version") or "").strip()
        current = self._app_version
        if not previous:
            self._data["last_reported_version"] = current
            await self._store.async_save(self._data)
            return False
        if previous == current:
            return False
        return await self._post(
            self.build_payload("upgraded", previous_version=previous)
        )

    async def async_send_goodbye(self) -> bool:
        try:
            return await self._post(self.build_payload("goodbye"))
        except Exception:  # noqa: BLE001
            return False

    @property
    def enabled(self) -> bool:
        """Whether sharing was on at the last sync. Stored: a reload unloads first."""
        return bool(self._data.get("enabled"))

    async def async_set_enabled(self, enabled: bool) -> None:
        if self._data.get("enabled") == enabled:
            return
        self._data["enabled"] = enabled
        if not enabled:
            self._data.pop("last_ping_at", None)  # turning it on again reports at once
        await self._store.async_save(self._data)

    def _heartbeat_due(self) -> bool:
        try:
            last = datetime.fromisoformat(str(self._data.get("last_ping_at")))
            age = datetime.now(timezone.utc) - last
        except (TypeError, ValueError):
            return True
        # A clock that was set back must not silence the census.
        return age >= MIN_HEARTBEAT_GAP or age < timedelta(0)

    async def async_report_now(self) -> None:
        """Send first_seen / upgraded, or a heartbeat when none was sent recently."""
        if not census_opted_in(self._entries()):
            return
        await self.async_send_first_seen()
        await self.async_send_upgraded_if_needed()
        if self._data.get("first_seen_sent_at") and self._heartbeat_due():
            await self.async_send_heartbeat()

    @callback
    def _schedule_heartbeat(self, *_args: Any) -> None:
        self.hass.async_create_task(self._async_heartbeat_tick())

    async def _async_heartbeat_tick(self) -> None:
        if not census_opted_in(self._entries()):
            return
        await self.async_send_heartbeat()

    def start_interval(self) -> None:
        if self._unsub_interval is not None:
            return
        self._unsub_interval = async_track_time_interval(
            self.hass, self._schedule_heartbeat, HEARTBEAT_INTERVAL
        )
        self._started = True

    def stop_interval(self) -> None:
        if self._unsub_interval is not None:
            self._unsub_interval()
            self._unsub_interval = None
        self._started = False

    @property
    def started(self) -> bool:
        return self._started


async def async_get_census_client(hass: HomeAssistant) -> JullixCensusClient:
    """Return the domain-level census client, creating it if needed."""
    hass.data.setdefault(DOMAIN, {})
    meta = hass.data[DOMAIN].setdefault("_meta", {})
    client = meta.get(_META_KEY)
    if isinstance(client, JullixCensusClient):
        return client
    client = JullixCensusClient(hass)
    await client.async_load()
    meta[_META_KEY] = client
    return client


def _census_lock(hass: HomeAssistant) -> asyncio.Lock:
    """Entries set up side by side; without this each would send its own first_seen."""
    meta = hass.data.setdefault(DOMAIN, {}).setdefault("_meta", {})
    return meta.setdefault("_census_lock", asyncio.Lock())


async def async_sync_census(hass: HomeAssistant) -> None:
    """Start or stop census based on current options across all entries."""
    async with _census_lock(hass):
        client = await async_get_census_client(hass)
        if census_opted_in(list(hass.config_entries.async_entries(DOMAIN))):
            await client.async_set_enabled(True)
            client.start_interval()
            await client.async_report_now()
            return

        client.stop_interval()
        if client.enabled:
            # One best-effort goodbye, whether or not it arrives.
            await client.async_send_goodbye()
            await client.async_set_enabled(False)


async def async_forget_consent(hass: HomeAssistant) -> None:
    """Stop without a goodbye: nobody agreed to share when it was on by default."""
    async with _census_lock(hass):
        client = await async_get_census_client(hass)
        if not census_opted_in(list(hass.config_entries.async_entries(DOMAIN))):
            client.stop_interval()
            await client.async_set_enabled(False)


async def async_unload_census_if_last(hass: HomeAssistant) -> None:
    """Stop interval when no entries remain."""
    # During unload the current entry may still be listed; check loaded meta
    meta = hass.data.get(DOMAIN, {}).get("_meta", {})
    if int(meta.get("loaded_entries", 0)) > 0:
        return
    client = meta.get(_META_KEY)
    if isinstance(client, JullixCensusClient):
        client.stop_interval()


async def async_remove_census_entry(hass: HomeAssistant, removed: ConfigEntry) -> None:
    """Say goodbye when the last sharing entry is deleted."""
    async with _census_lock(hass):
        client = await async_get_census_client(hass)
        remaining = [
            entry
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.entry_id != removed.entry_id
        ]
        if not client.enabled or census_opted_in(remaining):
            return
        client.stop_interval()
        await client.async_send_goodbye()
        # The install id stays, so adding the integration again is not a new install.
        await client.async_set_enabled(False)

"""Keep the per-charger choices (see ``controls.ChargerPrefs``) across restarts."""

from __future__ import annotations

from dataclasses import asdict, fields
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .controls import ChargerPrefs

STORE_VERSION = 1


class ChargerPrefsStore:
    """Load and save charger preferences for one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}.charger_prefs")

    async def async_load(self) -> dict[str, ChargerPrefs]:
        """Return the stored preferences by charger."""
        stored = await self._store.async_load()
        if not isinstance(stored, dict):
            return {}
        known = {f.name for f in fields(ChargerPrefs)}
        return {
            mac: ChargerPrefs(**{k: v for k, v in prefs.items() if k in known})
            for mac, prefs in stored.items()
            if isinstance(prefs, dict)
        }

    async def async_save(self, prefs: dict[str, Any]) -> None:
        """Write the preferences to disk."""
        await self._store.async_save({mac: asdict(p) for mac, p in prefs.items()})

    async def async_remove(self) -> None:
        """Delete the stored preferences."""
        await self._store.async_remove()

"""Shared base for entities that follow the coordinator."""

from __future__ import annotations

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import JullixDataUpdateCoordinator


class JullixCoordinatorEntity(CoordinatorEntity[JullixDataUpdateCoordinator]):
    """Coordinator entity that has a state as soon as it is added.

    A coordinator only notifies entities on the next refresh. Without this they stay
    unknown until then, although the first refresh already fetched their data.
    """

    async def async_added_to_hass(self) -> None:
        """Take over the data that was fetched before the entity existed."""
        await super().async_added_to_hass()
        self._handle_coordinator_update()

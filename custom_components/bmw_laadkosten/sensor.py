"""Status van de laatste verwerking."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .entity import LaadkostenEntity


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([LastResult(entry)])


class LastResult(LaadkostenEntity, SensorEntity):
    _attr_translation_key = "last_result"
    _attr_icon = "mdi:ev-station"

    def __init__(self, entry) -> None:
        super().__init__(entry, "last_result")

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.manager.signal, callback(lambda: self.async_write_ha_state()))
        )

    @property
    def native_value(self) -> str:
        last = self.manager.state["last"]
        return last["status"] if last else "nog niet uitgevoerd"

    @property
    def extra_state_attributes(self) -> dict:
        last = self.manager.state["last"] or {}
        return {k: last.get(k) for k in ("month", "amount", "message", "filename", "at")}

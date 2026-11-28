"""Knoppen om handmatig te testen of te verwerken."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity

from .const import CONF_AUTO_SUBMIT
from .entity import LaadkostenEntity
from .manager import options


async def async_setup_entry(hass, entry, async_add_entities) -> None:
    async_add_entities([RunButton(entry, "preview", False), RunButton(entry, "process", True)])


class RunButton(LaadkostenEntity, ButtonEntity):
    def __init__(self, entry, key: str, may_submit: bool) -> None:
        super().__init__(entry, key)
        self._attr_translation_key = key
        self._entry, self._may_submit = entry, may_submit

    async def async_press(self) -> None:
        # "Verwerken" dient enkel in als automatisch indienen aan staat.
        await self.manager.run(submit=self._may_submit and options(self._entry)[CONF_AUTO_SUBMIT])

"""BMW laadkosten: maandelijks thuislaadkosten indienen in Liantis Lia."""
from __future__ import annotations

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN, PLATFORMS
from .manager import Manager, PdfView

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

RUN_SCHEMA = vol.Schema(
    {
        vol.Optional("month"): vol.Match(r"^20\d\d-(0[1-9]|1[0-2])$"),
        vol.Optional("submit", default=False): cv.boolean,
        vol.Optional("config_entry_id"): cv.string,
    }
)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async def handle_run(call: ServiceCall) -> dict:
        entries = [
            e for e in hass.config_entries.async_entries(DOMAIN)
            if e.state is ConfigEntryState.LOADED
            and call.data.get("config_entry_id") in (None, e.entry_id)
        ]
        if len(entries) != 1:
            raise ServiceValidationError("Kies precies 1 configuratie (config_entry_id).")
        return await entries[0].runtime_data.run(call.data.get("month"), submit=call.data["submit"])

    hass.services.async_register(
        DOMAIN, "run", handle_run, schema=RUN_SCHEMA, supports_response=SupportsResponse.OPTIONAL
    )
    hass.http.register_view(PdfView(hass))
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    manager = Manager(hass, entry)
    await manager.async_start()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

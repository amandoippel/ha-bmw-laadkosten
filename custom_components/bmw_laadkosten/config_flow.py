"""Instelwizard: BMW koppelen, Lia aanmelden, instellingen."""
from __future__ import annotations

from collections import Counter
from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import selector as s
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from . import const as c
from .bmw import BmwClient
from .errors import AuthError, LaadkostenError
from .lia import LiaClient
from .manager import lia_session
from .runner import lia_identity

DOCS = "https://github.com/amandoippel/ha-bmw-laadkosten#instellen"
PASSWORD = s.TextSelector(s.TextSelectorConfig(type=s.TextSelectorType.PASSWORD, autocomplete="current-password"))


def _select(values: list[str]) -> s.SelectSelector:
    return s.SelectSelector(
        s.SelectSelectorConfig(options=values, custom_value=True, mode=s.SelectSelectorMode.DROPDOWN)
    )


def _number(low: float, high: float, step: float | str) -> s.NumberSelector:
    return s.NumberSelector(s.NumberSelectorConfig(min=low, max=high, step=step, mode=s.NumberSelectorMode.BOX))


def settings_schema(hass: HomeAssistant, values: dict, addresses: list[str], types: list[str]) -> vol.Schema:
    def required(key: str, default: Any = None):
        value = values.get(key, default)
        return vol.Required(key) if value is None else vol.Required(key, default=value)

    services = sorted(f"notify.{name}" for name in hass.services.async_services().get("notify", {}))
    return vol.Schema(
        {
            required(c.CONF_PLATE): str,
            required(c.CONF_NAME): str,
            vol.Optional(c.CONF_VEHICLE, default=values.get(c.CONF_VEHICLE, "")): str,
            required(c.CONF_HOME_ADDRESS, addresses[0] if addresses else None): _select(addresses),
            required(c.CONF_HOME_LABEL, "Thuis"): str,
            required(c.CONF_TARIFF): _number(0.05, 1.5, "any"),
            required(c.CONF_RUN_DAY, c.DEFAULT_RUN_DAY): _number(1, 8, 1),
            required(c.CONF_RUN_TIME, c.DEFAULT_RUN_TIME): s.TimeSelector(),
            required(c.CONF_DESCRIPTION, c.DEFAULT_DESCRIPTION): str,
            required(c.CONF_EXPENSE_TYPE, c.DEFAULT_EXPENSE_TYPE): _select(types or [c.DEFAULT_EXPENSE_TYPE]),
            required(c.CONF_MAX_AMOUNT, c.DEFAULT_MAX_AMOUNT): _number(1, 5000, 1),
            vol.Optional(c.CONF_NOTIFY, description={"suggested_value": values.get(c.CONF_NOTIFY)}): _select(services),
            required(c.CONF_AUTO_SUBMIT, False): bool,
        }
    )


class LaadkostenConfigFlow(ConfigFlow, domain=c.DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._flow: dict | None = None
        self._bmw: BmwClient | None = None
        self._vins: list[str] = []
        self._types: list[str] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> LaadkostenOptionsFlow:
        return LaadkostenOptionsFlow()

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        errors, detail = {}, ""
        if user_input is not None:
            client_id = user_input[c.CONF_BMW_CLIENT_ID].strip()
            self._data[c.CONF_BMW_CLIENT_ID] = client_id
            self._bmw = BmwClient(async_get_clientsession(self.hass), client_id)
            try:
                self._flow = await self._bmw.start_device_flow()
                return await self.async_step_bmw()
            except LaadkostenError as err:
                errors["base"], detail = "failed", str(err)
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(c.CONF_BMW_CLIENT_ID): str}),
            errors=errors,
            description_placeholders={"detail": detail, "docs": DOCS},
        )

    async def async_step_bmw(self, user_input: dict | None = None) -> ConfigFlowResult:
        errors, detail = {}, ""
        if user_input is not None:
            try:
                await self._bmw.finish_device_flow(self._flow)
                if self.source == "reauth":
                    return self.async_update_reload_and_abort(
                        self._get_reauth_entry(), data_updates={c.CONF_BMW_TOKENS: self._bmw.tokens}
                    )
                self._vins = await self._bmw.vehicles()
                if not self._vins:
                    raise AuthError("Geen voertuig gevonden. Je moet hoofdgebruiker van de wagen zijn.")
                return await self.async_step_lia()
            except LaadkostenError as err:
                errors["base"], detail = "failed", str(err)
                try:  # elke code is eenmalig: maak een nieuwe link
                    self._flow = await self._bmw.start_device_flow()
                except LaadkostenError as again:
                    detail += f" {again}"
        return self.async_show_form(
            step_id="bmw",
            data_schema=vol.Schema({}),
            errors=errors,
            description_placeholders={"link": self._flow["link"], "detail": detail},
        )

    async def async_step_lia(self, user_input: dict | None = None) -> ConfigFlowResult:
        errors, detail = {}, ""
        if user_input is not None:
            client = LiaClient(lia_session(self.hass), user_input[c.CONF_LIA_USERNAME], user_input[c.CONF_LIA_PASSWORD])
            try:
                await client.login()
                employer, _employee = await lia_identity(client)
                if self.source == "reauth":
                    return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=user_input)
                self._types = await client.expense_types(employer)
                self._data.update(user_input)
                return await self.async_step_vehicle()
            except LaadkostenError as err:
                errors["base"], detail = "failed", str(err)
        return self.async_show_form(
            step_id="lia",
            data_schema=vol.Schema({vol.Required(c.CONF_LIA_USERNAME): str, vol.Required(c.CONF_LIA_PASSWORD): PASSWORD}),
            errors=errors,
            description_placeholders={"detail": detail},
        )

    async def async_step_vehicle(self, user_input: dict | None = None) -> ConfigFlowResult:
        if user_input is None and len(self._vins) > 1:
            return self.async_show_form(
                step_id="vehicle", data_schema=vol.Schema({vol.Required(c.CONF_VIN): vol.In(self._vins)})
            )
        self._data[c.CONF_VIN] = user_input[c.CONF_VIN] if user_input else self._vins[0]
        await self.async_set_unique_id(self._data[c.CONF_VIN])
        self._abort_if_unique_id_configured()
        return await self.async_step_settings()

    async def async_step_settings(self, user_input: dict | None = None) -> ConfigFlowResult:
        if user_input is not None:
            data = {**self._data, **user_input, c.CONF_BMW_TOKENS: self._bmw.tokens}
            return self.async_create_entry(title=f"Laadkosten {user_input[c.CONF_PLATE]}", data=data)
        now = dt_util.now()
        try:
            sessions = await self._bmw.charging_sessions(self._data[c.CONF_VIN], now - timedelta(days=45), now)
        except LaadkostenError:
            sessions = []
        counts = Counter((x.get("chargingLocation") or {}).get("formattedAddress") for x in sessions)
        addresses = [address for address, _n in counts.most_common() if address]
        return self.async_show_form(
            step_id="settings", data_schema=settings_schema(self.hass, {}, addresses, self._types)
        )

    async def async_step_reauth(self, entry_data: dict) -> ConfigFlowResult:
        return self.async_show_menu(step_id="reauth", menu_options=["reauth_bmw", "lia"])

    async def async_step_reauth_bmw(self, user_input: dict | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        self._bmw = BmwClient(async_get_clientsession(self.hass), entry.data[c.CONF_BMW_CLIENT_ID])
        try:
            self._flow = await self._bmw.start_device_flow()
        except LaadkostenError:
            return self.async_abort(reason="bmw_unreachable")
        return await self.async_step_bmw()


class LaadkostenOptionsFlow(OptionsFlowWithReload):
    async def async_step_init(self, user_input: dict | None = None) -> ConfigFlowResult:
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            # Leeggemaakte melding moet ook echt leeg worden.
            return self.async_create_entry(data={c.CONF_NOTIFY: "", **user_input})
        return self.async_show_form(
            step_id="init",
            data_schema=settings_schema(
                self.hass, current, [current[c.CONF_HOME_ADDRESS]], [current[c.CONF_EXPENSE_TYPE]]
            ),
        )

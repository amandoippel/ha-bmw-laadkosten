"""Verbindt de maandflow met Home Assistant: planning, opslag, meldingen."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web
from homeassistant.components import persistent_notification
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_create_clientsession, async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import const as c
from .bmw import BmwClient
from .errors import ApiError, AuthError, LaadkostenError, SubmitUncertain
from .lia import LiaClient
from .pdf import render
from .runner import PREVIEW, Result, Settings, due_month, previous_month, run_month

_LOGGER = logging.getLogger(__name__)
KEEPALIVE_SECONDS = 5 * 86400
UPDATE_HINT = "Blijft dit gebeuren? Kijk bij Instellingen, Updates of er een nieuwe versie van BMW laadkosten is."


def options(entry: ConfigEntry) -> dict:
    return {**entry.data, **entry.options}


def output_dir(hass: HomeAssistant, entry_id: str) -> Path:
    # Bewust niet in /config/www: dat is zonder aanmelden bereikbaar.
    return Path(hass.config.path(c.DOMAIN, entry_id))


def lia_session(hass: HomeAssistant) -> aiohttp.ClientSession:
    return async_create_clientsession(
        hass, cookie_jar=aiohttp.CookieJar(quote_cookie=False), timeout=aiohttp.ClientTimeout(total=60)
    )


class Manager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self.store: Store = Store(hass, 1, f"{c.DOMAIN}.{entry.entry_id}", private=True)
        self.state: dict[str, Any] = {"months": {}, "last": None}
        self.signal = f"{c.DOMAIN}_{entry.entry_id}"
        self._lock = asyncio.Lock()
        conf = options(entry)
        self.bmw = BmwClient(
            async_get_clientsession(hass),
            conf[c.CONF_BMW_CLIENT_ID],
            entry.data[c.CONF_BMW_TOKENS],
            self._save_tokens,
        )

    async def _save_tokens(self, tokens: dict) -> None:
        self.hass.config_entries.async_update_entry(
            self.entry, data={**self.entry.data, c.CONF_BMW_TOKENS: tokens}
        )

    async def async_start(self) -> None:
        self.state.update(await self.store.async_load() or {})
        hour, minute, second = (int(p) for p in options(self.entry)[c.CONF_RUN_TIME].split(":"))
        self.entry.async_on_unload(
            async_track_time_change(self.hass, self._tick, hour=hour, minute=minute, second=second)
        )
        self.entry.async_create_background_task(self.hass, self._keepalive(), f"{c.DOMAIN}_keepalive")

    @callback
    def _tick(self, _now) -> None:
        self.entry.async_create_background_task(self.hass, self._daily(), f"{c.DOMAIN}_daily")

    async def _keepalive(self) -> None:
        if time.time() - self.bmw.tokens.get("refreshed_at", 0) < KEEPALIVE_SECONDS:
            return
        try:
            async with self._lock:
                await self.bmw.refresh()
        except AuthError as err:
            await self._notify("BMW opnieuw koppelen", str(err))
            self.entry.async_start_reauth(self.hass)
        except LaadkostenError as err:
            _LOGGER.warning("BMW-koppeling verversen mislukt: %s", err)
            if time.time() - self.bmw.tokens.get("refreshed_at", 0) > 10 * 86400:
                await self._notify("BMW-koppeling dreigt te verlopen", str(err))

    async def _daily(self) -> None:
        # Na een geweigerde aanmelding niet elke dag opnieuw proberen (accountblokkade).
        if any(self.entry.async_get_active_flows(self.hass, {"reauth"})):
            return
        await self._keepalive()
        conf = options(self.entry)
        auto = conf[c.CONF_AUTO_SUBMIT]
        # Een voorbeeld telt niet als afgehandeld zodra automatisch indienen aan staat.
        done = {k: v for k, v in self.state["months"].items() if not (auto and v["status"] == PREVIEW)}
        due = due_month(dt_util.now().date(), int(conf[c.CONF_RUN_DAY]), done)
        if due:
            await self.run(f"{due[0]}-{due[1]:02d}", submit=auto)

    async def run(self, month: str | None = None, *, submit: bool = False) -> dict:
        """Verwerkt een maand. Fouten worden gemeld, niet doorgegooid."""
        async with self._lock:
            conf = options(self.entry)
            today = dt_util.now().date()
            year, number = (int(p) for p in month.split("-")) if month else previous_month(today)
            key = f"{year}-{number:02d}"
            settings = Settings(
                vin=conf[c.CONF_VIN], plate=conf[c.CONF_PLATE], name=conf[c.CONF_NAME],
                vehicle=conf.get(c.CONF_VEHICLE, ""), home_address=conf[c.CONF_HOME_ADDRESS],
                home_label=conf[c.CONF_HOME_LABEL], tariff=float(conf[c.CONF_TARIFF]),
                description=conf[c.CONF_DESCRIPTION], expense_type=conf[c.CONF_EXPENSE_TYPE],
                max_amount=float(conf[c.CONF_MAX_AMOUNT]),
            )
            directory = output_dir(self.hass, self.entry.entry_id)

            async def make_pdf(report, **kwargs) -> bytes:
                return await self.hass.async_add_executor_job(lambda: render(report, **kwargs))

            async def save(filename: str, content: bytes) -> None:
                def write() -> None:
                    directory.mkdir(parents=True, exist_ok=True)
                    (directory / filename).write_bytes(content)

                await self.hass.async_add_executor_job(write)

            async def mark(month_key: str, value: dict | None) -> None:
                if value is None:
                    self.state["months"].pop(month_key, None)
                else:
                    self.state["months"][month_key] = value
                await self.store.async_save(self.state)

            try:
                result = await run_month(
                    bmw=self.bmw,
                    lia=LiaClient(lia_session(self.hass), conf[c.CONF_LIA_USERNAME], conf[c.CONF_LIA_PASSWORD]),
                    settings=settings, year=year, month=number, submit=submit, today=today,
                    tz=dt_util.get_default_time_zone(), render=make_pdf, save=save, mark=mark,
                )
                if result.status == PREVIEW and self.state["months"].get(key, {}).get("status") in (None, PREVIEW):
                    await mark(key, {"status": PREVIEW, "amount": result.amount})
                title = f"Laadkosten {key}: {result.status.replace('_', ' ')}"
            except SubmitUncertain as err:
                result = Result("onzeker", key, "", f"{err} Er wordt niet automatisch opnieuw ingediend.", "")
                title = f"Laadkosten {key}: CONTROLEER LIA"
            except AuthError as err:
                result = Result("fout", key, "", str(err), "")
                title = f"Laadkosten {key}: aanmelden mislukt"
                self.entry.async_start_reauth(self.hass)
            except ApiError as err:
                # BMW of Liantis kan iets gewijzigd hebben: wijs op een mogelijke update.
                result = Result("fout", key, "", f"Niets ingediend. {err}\n{UPDATE_HINT}", "")
                title = f"Laadkosten {key}: mislukt"
            except LaadkostenError as err:
                result = Result("fout", key, "", f"Niets ingediend. {err}", "")
                title = f"Laadkosten {key}: mislukt"
            except Exception:  # noqa: BLE001 - de gebruiker moet het altijd horen
                _LOGGER.exception("Onverwachte fout bij maand %s", key)
                uncertain = self.state["months"].get(key, {}).get("status") == "onzeker"
                result = Result(
                    "onzeker" if uncertain else "fout", key, "",
                    "Onverwachte fout, zie het logboek." + (" Controleer Lia." if uncertain else " Niets ingediend."), "",
                )
                title = f"Laadkosten {key}: mislukt"

            self.state["last"] = {**result.__dict__, "at": dt_util.now().isoformat()}
            await self.store.async_save(self.state)
            async_dispatcher_send(self.hass, self.signal)
            await self._notify(title, result.message, result.filename)
            return dict(self.state["last"])

    async def _notify(self, title: str, message: str, filename: str = "") -> None:
        link = None
        if filename:
            link = async_sign_path(
                self.hass, f"/api/{c.DOMAIN}/{self.entry.entry_id}/{filename}",
                timedelta(days=7), use_content_user=True,
            )
        body = message + (f"\n\n[PDF openen]({link})" if link else "")
        persistent_notification.async_create(
            self.hass, body, title, f"{c.DOMAIN}_{self.entry.entry_id}_{title}"
        )
        service = options(self.entry).get(c.CONF_NOTIFY)
        if not service:
            return
        data: dict[str, Any] = {"title": title, "message": message}
        if link and "mobile_app" in service:
            data["data"] = {"url": link, "clickAction": link}
        try:
            await self.hass.services.async_call("notify", service.removeprefix("notify."), data, blocking=True)
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Melding via %s mislukt", service)


class PdfView(HomeAssistantView):
    url = f"/api/{c.DOMAIN}/{{entry_id}}/{{filename}}"
    name = f"api:{c.DOMAIN}:pdf"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def get(self, request: web.Request, entry_id: str, filename: str) -> web.StreamResponse:
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != c.DOMAIN or Path(filename).name != filename or not filename.endswith(".pdf"):
            return web.Response(status=404)
        path = output_dir(self.hass, entry_id) / filename
        if not await self.hass.async_add_executor_job(path.is_file):
            return web.Response(status=404)
        return web.FileResponse(path)

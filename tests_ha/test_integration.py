"""Draait in een echte Home Assistant-testomgeving; BMW en Liantis zijn nagebootst."""
from datetime import datetime, timedelta
from unittest.mock import patch

from freezegun import freeze_time
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.bmw_laadkosten.bmw import BmwClient
from custom_components.bmw_laadkosten.errors import AuthError
from fakes import HOME, Lia, session

DOMAIN = "bmw_laadkosten"
PKG = "custom_components.bmw_laadkosten"


async def start_device(self):
    return {"device_code": "d", "verifier": "v", "link": "https://example.invalid/link"}


async def finish_device(self, flow):
    self.tokens = {"access_token": "a", "refresh_token": "r", "expires_at": 9999999999, "refreshed_at": 9999999999}


async def vehicles(self):
    return ["WBATEST0000000001"]


async def sessions(self, vin, start, end):
    return [session(1, 8, 10.0)]


def patches(lia):
    return (
        patch.object(BmwClient, "start_device_flow", start_device),
        patch.object(BmwClient, "finish_device_flow", finish_device),
        patch.object(BmwClient, "vehicles", vehicles),
        patch.object(BmwClient, "charging_sessions", sessions),
        patch(f"{PKG}.config_flow.LiaClient", return_value=lia),
        patch(f"{PKG}.manager.LiaClient", return_value=lia),
    )


async def setup_entry(hass, auto=False):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"bmw_client_id": "abc"})
    assert result["step_id"] == "bmw" and "example.invalid" in result["description_placeholders"]["link"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "lia", result
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"lia_username": "jan", "lia_password": "geheim"})
    assert result["step_id"] == "settings", result
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"license_plate": "1-ABC-123", "employee_name": "Jan", "home_address": HOME, "tariff": 0.3, "auto_submit": auto},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    await hass.async_block_till_done()
    return result["result"]


async def test_wizard_preview_and_submit_service(hass: HomeAssistant):
    await hass.config.async_set_time_zone("Europe/Brussels")
    lia = Lia()
    with patches(lia)[0], patches(lia)[1], patches(lia)[2], patches(lia)[3], patches(lia)[4], patches(lia)[5], freeze_time("2026-11-02 07:00:00+00:00"):
        entry = await setup_entry(hass)
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert entry.data["run_day"] == 2 and entry.data["description"] == "Opladen {nummerplaat}"
        buttons = hass.states.async_entity_ids("button")
        assert len(buttons) == 2

        preview = await hass.services.async_call(DOMAIN, "run", {"month": "2026-10"}, blocking=True, return_response=True)
        assert preview["status"] == "voorbeeld", preview
        assert not lia.posts
        # Beide knoppen mogen niets indienen zolang automatisch indienen uit staat.
        for button in buttons:
            await hass.services.async_call("button", "press", {"entity_id": button}, blocking=True)
        assert not lia.posts

        done = await hass.services.async_call(DOMAIN, "run", {"month": "2026-10", "submit": True}, blocking=True, return_response=True)
        assert done["status"] == "ingediend", done
        assert len(lia.posts) == 1
        state = hass.states.get(hass.states.async_entity_ids("sensor")[0])
        assert state.state == "ingediend" and state.attributes["amount"] == "3,00"

        # Opties wijzigen werkt en herlaadt.
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        assert flow["step_id"] == "init"
        result = await hass.config_entries.options.async_configure(
            flow["flow_id"],
            {"license_plate": "1-ABC-123", "employee_name": "Jan", "home_address": HOME, "tariff": 0.35, "auto_submit": True},
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        assert entry.options["tariff"] == 0.35 and entry.state is config_entries.ConfigEntryState.LOADED


async def test_scheduled_run_submits_once(hass: HomeAssistant):
    await hass.config.async_set_time_zone("Europe/Brussels")
    lia = Lia()
    p = patches(lia)
    with p[0], p[1], p[2], p[3], p[4], p[5], freeze_time("2026-11-01 07:00:00+00:00") as clock:
        await setup_entry(hass, auto=True)
        for day in (2, 3, 4):
            clock.move_to(f"2026-11-0{day} 08:00:01+00:00")  # 09:00 Brussel
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done(wait_background_tasks=True)
        assert len(lia.posts) == 1


async def test_failure_is_notified(hass: HomeAssistant):
    await hass.config.async_set_time_zone("Europe/Brussels")
    lia = Lia()
    p = patches(lia)
    calls = []

    async def notify(call):
        calls.append(call.data)

    hass.services.async_register("notify", "mobile_app_test", notify)
    with p[0], p[1], p[2], p[3], p[4], p[5], freeze_time("2026-11-02 07:00:00+00:00"):
        entry = await setup_entry(hass)
        hass.config_entries.async_update_entry(entry, data={**entry.data, "notify_service": "notify.mobile_app_test"})

        async def boom():
            raise AuthError("Liantis weigert het wachtwoord.")

        lia.login = boom
        result = await hass.services.async_call(DOMAIN, "run", {"month": "2026-10", "submit": True}, blocking=True, return_response=True)
        await hass.async_block_till_done()
        assert result["status"] == "fout" and not lia.posts
        assert calls and "weigert" in calls[-1]["message"]
        assert any(f["context"]["source"] == "reauth" for f in hass.config_entries.flow.async_progress())
        # Zolang opnieuw aanmelden openstaat, probeert de planning niet meer.
        attempts = len(calls)
        await entry.runtime_data._daily()
        await hass.async_block_till_done()
        assert len(calls) == attempts


async def test_pdf_needs_authentication(hass: HomeAssistant, hass_client, hass_client_no_auth):
    await hass.config.async_set_time_zone("Europe/Brussels")
    lia = Lia()
    p = patches(lia)
    with p[0], p[1], p[2], p[3], p[4], p[5]:
        entry = await setup_entry(hass)
        month = (dt_util.now().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")

        async def own_month(self, vin, start, end):
            s = session(1, 8, 10.0)
            moment = int((start + timedelta(hours=8)).timestamp())
            s["startTime"], s["endTime"] = moment, moment + 60
            return [s]

        with patch.object(BmwClient, "charging_sessions", own_month):
            result = await hass.services.async_call(DOMAIN, "run", {"month": month}, blocking=True, return_response=True)
    url = f"/api/{DOMAIN}/{entry.entry_id}/{result['filename']}"
    anonymous = await hass_client_no_auth()
    assert (await anonymous.get(url)).status == 401
    client = await hass_client()
    response = await client.get(url)
    assert response.status == 200 and (await response.read()).startswith(b"%PDF-")
    assert (await client.get(f"/api/{DOMAIN}/{entry.entry_id}/..%2F..%2Fsecrets.yaml")).status in (400, 404)


async def test_signed_link_works_without_login(hass: HomeAssistant, hass_client_no_auth):
    """De link in de melding moet op de gsm openen zonder extra aanmelding."""
    await hass.config.async_set_time_zone("Europe/Brussels")
    lia = Lia()
    p = patches(lia)
    with p[0], p[1], p[2], p[3], p[4], p[5], freeze_time("2026-11-02 07:00:00+00:00"):
        entry = await setup_entry(hass)
        links = []
        with patch(f"{PKG}.manager.persistent_notification.async_create", side_effect=lambda h, body, *a: links.append(body)):
            await hass.services.async_call(DOMAIN, "run", {"month": "2026-10"}, blocking=True)
        url = links[-1].split("[PDF openen](")[1].rstrip(")")
        assert "authSig=" in url
        client = await hass_client_no_auth()
        assert (await client.get(url)).status == 200
        assert (await client.get(url.replace("10-2026", "09-2026"))).status in (401, 404)
        assert entry

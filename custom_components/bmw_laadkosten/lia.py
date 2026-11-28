"""Liantis Lia zonder browser. Niet-officiële web-API: kan zonder waarschuwing veranderen."""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

from .bmw import pkce
from .errors import ApiError, AuthError, SubmitUncertain

IDP = "https://login.liantis.be/idp"
APP = "https://app.liantis.be"
CLIENT_ID = "liantis-customer"
REDIRECT = "https://lia.liantis.be/auth/callback"
SCOPE = "openid userdetails"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0 Safari/537.36 HomeAssistant-bmw-laadkosten"
)
EXPENSES = f"{APP}/my-expenses-gateway"


def device_profile(identifier: str) -> str:
    return json.dumps(
        {
            "identifier": identifier,
            "metadata": {
                "hardware": {"display": {"width": 1280, "height": 720, "pixelDepth": 24, "angle": 0}},
                "browser": {"userAgent": USER_AGENT, "appName": "Netscape"},
                "platform": {"language": "nl-BE", "platform": "Linux x86_64", "deviceName": "Home Assistant", "timezone": -60},
            },
        }
    )


def fill_callbacks(callbacks: list[dict], username: str, password: str, identifier: str) -> list[str]:
    """Vult de ForgeRock-callbacks in. Een onbekende stap (bv. 2FA) is een fout."""
    seen = []
    for callback in callbacks:
        kind = callback.get("type")
        if kind == "SelectIdPCallback":
            value: Any = "localAuthentication"
        elif kind == "NameCallback":
            value = username
        elif kind == "PasswordCallback":
            value = password
        elif kind == "DeviceProfileCallback":
            value = device_profile(identifier)
        else:
            raise AuthError(
                f"Liantis vraagt een extra stap die niet automatisch kan ({kind}). Meld je eenmaal aan in de browser."
            )
        callback["input"][0]["value"] = value
        seen.append(kind)
    return seen


class LiaClient:
    """Gebruikt een eigen aiohttp-sessie met cookiejar (quote_cookie=False)."""

    def __init__(self, session: Any, username: str, password: str) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._identifier = hashlib.sha256(f"bmw-laadkosten:{username}".encode()).hexdigest()[:36]

    async def _request(self, method: str, url: str, **kwargs: Any) -> tuple[int, Any, dict]:
        headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
        try:
            async with self._session.request(method, url, headers=headers, **kwargs) as resp:
                text = await resp.text()
                try:
                    body = json.loads(text)
                except ValueError:
                    body = text
                return resp.status, body, dict(resp.headers)
        except (OSError, TimeoutError) as err:
            raise ApiError(f"Liantis niet bereikbaar: {type(err).__name__}") from err

    async def login(self) -> None:
        self._session.cookie_jar.clear()
        verifier, challenge = pkce()
        query = {
            "response_type": "code",
            "client_id": CLIENT_ID,
            "state": secrets.token_urlsafe(32),
            "redirect_uri": REDIRECT,
            "scope": SCOPE,
            "context": "mle",
            "loginMethod": "password",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        authorize = f"{IDP}/oauth2/authorize?{urlencode(query)}"
        url = f"{IDP}/json/realms/root/realms/liantis/authenticate"
        params = {
            "goto": authorize,
            "context": "mle",
            "loginMethod": "password",
            "authIndexType": "service",
            "authIndexValue": "login",
        }
        headers = {
            "Accept-API-Version": "protocol=1.0,resource=2.1",
            "X-Requested-With": "forgerock-sdk",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": APP,
            "Referer": f"{APP}/",
        }
        payload: dict | None = None
        password_sent = False
        for _ in range(8):
            status, body, _h = await self._request(
                "POST", url, params=params, headers=headers,
                data=json.dumps(payload) if payload else None,
            )
            if status == 401:
                raise AuthError("Liantis weigert de gebruikersnaam of het wachtwoord.")
            if status != 200 or not isinstance(body, dict):
                raise ApiError(f"Onverwacht antwoord bij het aanmelden bij Liantis ({status}).")
            if "tokenId" in body:
                break
            callbacks = body.get("callbacks")
            if not callbacks:
                raise ApiError("Liantis gaf geen aanmeldstap terug.")
            if password_sent and any(c.get("type") == "PasswordCallback" for c in callbacks):
                # Nooit herhaaldelijk een fout wachtwoord proberen (accountblokkade).
                raise AuthError("Liantis weigert het wachtwoord.")
            kinds = fill_callbacks(callbacks, self._username, self._password, self._identifier)
            password_sent = password_sent or "PasswordCallback" in kinds
            payload = body
        else:
            raise AuthError("Aanmelden bij Liantis lukte niet na meerdere stappen.")

        status, _b, response = await self._request("GET", authorize, allow_redirects=False)
        location = response.get("Location", "")
        code = parse_qs(urlparse(location).query).get("code", [None])[0]
        if status not in (302, 303) or not code or not location.startswith(REDIRECT):
            raise AuthError("Liantis gaf geen toegangscode. Meld je eenmaal aan in de browser (voorwaarden of extra stap?).")
        status, _b, _h = await self._request(
            "POST",
            f"{APP}/myliantis-employee-gateway/oauth2/access_token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": REDIRECT,
                "code_verifier": verifier,
                "client_id": CLIENT_ID,
            },
            headers=self._gateway_headers(),
        )
        if status != 200:
            raise AuthError(f"Liantis kon de aanmelding niet afronden ({status}).")

    @staticmethod
    def _gateway_headers() -> dict:
        return {
            "liantis-client-id": CLIENT_ID,
            "Origin": "https://lia.liantis.be",
            "Referer": "https://lia.liantis.be/",
            "Accept": "application/json, text/plain, */*",
        }

    async def _get(self, url: str, **params: Any) -> Any:
        status, body, _h = await self._request("GET", url, params=params or None, headers=self._gateway_headers())
        if status != 200:
            raise ApiError(f"Liantis-fout {status} bij {urlparse(url).path}.")
        return body

    async def user_details(self) -> dict:
        return await self._get(f"{APP}/myliantis-employee-gateway/authentication/userdetails")

    async def user(self, user_id: str) -> dict:
        return await self._get(f"{APP}/myliantis-employee-gateway/users/{user_id}")

    async def workspaces(self, user_id: str) -> Any:
        return await self._get(f"{APP}/myliantis-employee-gateway/workspaces", userId=user_id)

    async def employer_context(self, user_id: str, employer_id: str) -> dict:
        return await self._get(
            f"{APP}/myliantis-employee-gateway/users/{user_id}/employer-context",
            employerLiantisId=employer_id,
        )

    async def expense_types(self, employer_id: str) -> list[str]:
        body = await self._get(f"{EXPENSES}/expense-types", employerLiantisId=employer_id)
        return [item["type"] for item in body]

    async def expenses(self, employee_id: str, size: int = 100) -> list[dict]:
        body = await self._get(
            f"{EXPENSES}/expense-requests", sort="date,DESC", size=size, page=0, employeeId=employee_id
        )
        if not isinstance(body, dict) or "content" not in body:
            raise ApiError("Onverwachte onkostenlijst van Liantis.")
        return body["content"]

    async def expense(self, expense_id: str) -> dict:
        return await self._get(f"{EXPENSES}/expense-requests/{expense_id}")

    async def attachment(self, expense_id: str, attachment_id: str) -> bytes:
        body = await self._get(f"{EXPENSES}/expense-requests/{expense_id}/attachments/{attachment_id}")
        try:
            return base64.b64decode(str(body).strip().strip('"'), validate=True)
        except ValueError as err:
            raise ApiError("Bijlage kon niet teruggelezen worden.") from err

    async def upload(self, filename: str, content: bytes) -> str:
        import aiohttp

        form = aiohttp.FormData(quote_fields=False)
        form.add_field("files", content, filename=filename, content_type="application/pdf")
        status, body, _h = await self._request(
            "POST", f"{EXPENSES}/expense-request-attachments", data=form, headers=self._gateway_headers()
        )
        if status != 201 or not isinstance(body, list) or not body:
            raise ApiError(f"Bijlage uploaden mislukt ({status}).")
        return body[0]["id"]

    async def create_expense(self, payload: dict) -> dict:
        """Eenmalige POST. Elke twijfel wordt SubmitUncertain."""
        try:
            status, body, _h = await self._request(
                "POST",
                f"{EXPENSES}/expense-requests",
                data=json.dumps(payload),
                headers={**self._gateway_headers(), "Content-Type": "application/json"},
            )
        except ApiError as err:
            raise SubmitUncertain(f"Verbinding verbroken tijdens het indienen: {err}") from err
        if status == 201 and isinstance(body, dict) and body.get("id"):
            return body
        if 400 <= status < 500:
            raise ApiError(f"Liantis weigerde de aangifte ({status}).")
        raise SubmitUncertain(f"Onduidelijk antwoord bij het indienen ({status}).")

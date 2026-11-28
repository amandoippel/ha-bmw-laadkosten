"""BMW CarData: device code flow, tokens verversen en laadsessies ophalen."""
from __future__ import annotations

import base64
import hashlib
import secrets
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from typing import Any

from .errors import ApiError, AuthError

AUTH_URL = "https://customer.bmwgroup.com/gcdm/oauth"
API_URL = "https://api-cardata.bmwgroup.com"
SCOPE = "authenticate_user openid cardata:api:read"
MAX_PAGES = 20


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


class BmwClient:
    """`on_tokens` wordt na elke vernieuwing aangeroepen: het refresh-token roteert."""

    def __init__(
        self,
        session: Any,
        client_id: str,
        tokens: dict | None = None,
        on_tokens: Callable[[dict], Awaitable[None]] | None = None,
    ) -> None:
        self._session = session
        self._client_id = client_id
        self.tokens = dict(tokens or {})
        self._on_tokens = on_tokens

    async def _post(self, path: str, data: dict) -> tuple[int, dict]:
        try:
            async with self._session.post(
                f"{AUTH_URL}/{path}", data=data, headers={"Accept": "application/json"}
            ) as resp:
                try:
                    body = await resp.json(content_type=None)
                except ValueError:
                    body = {}
                return resp.status, body or {}
        except (OSError, TimeoutError) as err:
            raise ApiError(f"BMW niet bereikbaar: {type(err).__name__}") from err

    async def start_device_flow(self) -> dict:
        verifier, challenge = pkce()
        status, body = await self._post(
            "device/code",
            {
                "client_id": self._client_id,
                "response_type": "device_code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "scope": SCOPE,
            },
        )
        if status != 200 or "device_code" not in body:
            raise AuthError(
                "BMW weigerde de client-ID. Controleer ze en of 'CarData API' aangevinkt staat."
            )
        link = body.get("verification_uri_complete") or (
            f"{body['verification_uri']}?user_code={body['user_code']}"
        )
        return {**body, "verifier": verifier, "link": link}

    async def finish_device_flow(self, flow: dict) -> dict:
        status, body = await self._post(
            "token",
            {
                "client_id": self._client_id,
                "device_code": flow["device_code"],
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "code_verifier": flow["verifier"],
            },
        )
        if status != 200 or "access_token" not in body:
            raise AuthError(
                "BMW gaf nog geen toegang. Bevestig eerst via de link en probeer opnieuw. "
                "Bij een nieuwe client geeft BMW soms een paar keer een fout."
            )
        await self._store(body)
        return self.tokens

    async def _store(self, body: dict) -> None:
        self.tokens = {
            "access_token": body["access_token"],
            "refresh_token": body["refresh_token"],
            "expires_at": time.time() + int(body.get("expires_in", 3600)) - 120,
            "refreshed_at": time.time(),
        }
        if self._on_tokens:
            await self._on_tokens(self.tokens)

    async def refresh(self) -> None:
        if not self.tokens.get("refresh_token"):
            raise AuthError("Geen BMW-koppeling aanwezig.")
        status, body = await self._post(
            "token",
            {
                "grant_type": "refresh_token",
                "refresh_token": self.tokens["refresh_token"],
                "client_id": self._client_id,
            },
        )
        if status in (400, 401, 403):
            raise AuthError("De BMW-koppeling is verlopen. Koppel BMW opnieuw.")
        if status != 200 or "access_token" not in body:
            raise ApiError(f"BMW kon het token niet vernieuwen (status {status}).")
        await self._store(body)

    async def _get(self, path: str, params: dict | None = None) -> Any:
        if time.time() >= self.tokens.get("expires_at", 0):
            await self.refresh()
        headers = {
            "Authorization": f"Bearer {self.tokens['access_token']}",
            "x-version": "v1",
            "Accept": "application/json",
        }
        try:
            async with self._session.get(f"{API_URL}{path}", params=params, headers=headers) as resp:
                if resp.status == 200:
                    return await resp.json(content_type=None)
                text = await resp.text()
                if resp.status == 401:
                    raise AuthError("BMW weigert het token.")
                if "CU-429" in text or resp.status == 429:
                    raise ApiError("BMW-daglimiet (50 verzoeken) bereikt. Morgen opnieuw.")
                if "CU-401" in text:
                    raise ApiError("BMW weigert deze periode (de API gaat ongeveer 60 dagen terug).")
                raise ApiError(f"BMW-fout {resp.status}.")
        except (OSError, TimeoutError) as err:
            raise ApiError(f"BMW niet bereikbaar: {type(err).__name__}") from err

    async def vehicles(self) -> list[str]:
        body = await self._get("/customers/vehicles/mappings")
        items = body if isinstance(body, list) else body.get("mappings") or [body]
        return [item["vin"] for item in items if item.get("vin")]

    async def charging_sessions(self, vin: str, start: datetime, end: datetime) -> list[dict]:
        def iso(moment: datetime) -> str:
            return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        params = {"from": iso(start), "to": iso(end)}
        sessions: list[dict] = []
        for _ in range(MAX_PAGES):
            body = await self._get(f"/customers/vehicles/{vin}/chargingHistory", params)
            if "data" not in body:
                raise ApiError("BMW-antwoord zonder laadgegevens.")
            sessions += body["data"]
            token = body.get("next_token")
            if not token:
                return sessions
            params = {**params, "nextToken": token}
        raise ApiError("Te veel pagina's bij BMW: lijst mogelijk onvolledig.")

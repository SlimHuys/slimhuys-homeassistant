"""Async HTTP client for the SlimHuys API."""
from __future__ import annotations

import asyncio
import json as _json
import logging
from typing import Any, AsyncIterator

import aiohttp

from .const import SSE_HEARTBEAT_TIMEOUT, VERSION
from .security import MAX_SSE_FRAME_BYTES, SseFrameBuffer

_LOGGER = logging.getLogger(__name__)


class SlimHuysApiError(Exception):
    """Raised when the API returns a non-2xx response or times out.

    `status` is de HTTP-status als die er was (None bij timeout/transport),
    zodat een push op 404 of 422 anders kan reageren dan op een storing.
    """

    def __init__(self, message: str = "", status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class SlimHuysAuthError(SlimHuysApiError):
    """Raised on 401/403 — the user's API key is invalid or revoked."""


class SlimHuysClient:
    """Lightweight async client for the SlimHuys public + bearer-auth API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        base_url: str,
        api_key: str | None = None,
    ) -> None:
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key

    def _headers(self, *, with_auth: bool = False) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": f"slimhuys-ha/{VERSION}",
        }
        if with_auth and self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict | None = None,
        json: dict | None = None,
        with_auth: bool = False,
    ) -> Any:
        url = f"{self._base_url}{path}"
        try:
            async with asyncio.timeout(15):
                async with self._session.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers=self._headers(with_auth=with_auth),
                ) as resp:
                    text = await resp.text()
                    if resp.status in (401, 403):
                        raise SlimHuysAuthError(
                            f"{resp.status}: {text[:200]}", status=resp.status
                        )
                    if resp.status >= 400:
                        raise SlimHuysApiError(
                            f"HTTP {resp.status}: {text[:200]}", status=resp.status
                        )
                    if not text:
                        return None
                    return await resp.json(content_type=None)
        except (asyncio.TimeoutError, TimeoutError) as err:
            raise SlimHuysApiError("timeout") from err
        except aiohttp.ClientError as err:
            raise SlimHuysApiError(f"transport: {err}") from err

    # ----- Public endpoints (no auth) -----

    async def current_price(
        self, supplier: str, direction: str | None = None
    ) -> dict[str, Any]:
        params: dict[str, str] = {"supplier": supplier}
        if direction:
            params["direction"] = direction
        return await self._request("GET", "/v1/prices/current", params=params)

    async def price_range(
        self,
        supplier: str,
        from_iso: str,
        to_iso: str,
        direction: str | None = None,
    ) -> dict[str, Any]:
        params: dict[str, str] = {
            "supplier": supplier,
            "from": from_iso,
            "to": to_iso,
        }
        if direction:
            params["direction"] = direction
        return await self._request("GET", "/v1/prices/range", params=params)

    async def suppliers(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/v1/suppliers")
        return data.get("suppliers", []) if data else []

    # ----- Auth-required endpoints -----

    async def whoami(self) -> dict[str, Any]:
        """Verify the API key + return profile info. Used by config-flow."""
        return await self._request("GET", "/v1/me", with_auth=True)

    async def push_readings(self, readings: list[dict[str, Any]]) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/me/readings",
            json={"readings": readings},
            with_auth=True,
        )

    async def push_battery_readings(
        self,
        readings: list[dict[str, Any]],
        battery: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /v1/me/battery/readings.

        `battery` is de metadata-envelope waarop de API auto-provisiont
        (`external_id`, `name`, `brand`, `capacity_kwh`, …). Zonder
        `external_id` en met meerdere batterijen in het huis antwoordt de API
        met 422 `errors/ambiguous-battery` in plaats van te gokken.
        """
        payload: dict[str, Any] = {"readings": readings}
        if battery:
            payload["battery"] = battery
        return await self._request(
            "POST", "/v1/me/battery/readings", json=payload, with_auth=True
        )

    async def push_solar_readings(
        self,
        readings: list[dict[str, Any]],
        station: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /v1/me/solar/readings.

        `station` is de metadata-envelope waarop de API auto-provisiont
        (`external_id`, `name`, `capacity_kwp`). Een huis dat z'n omvormer
        al via de cloud gekoppeld heeft krijgt 409
        `errors/solar-source-conflict`: dezelfde panelen via twee bronnen
        tellen op tot het dubbele, dus de API weigert liever dan te
        verdubbelen.
        """
        payload: dict[str, Any] = {"readings": readings}
        if station:
            payload["station"] = station
        return await self._request(
            "POST", "/v1/me/solar/readings", json=payload, with_auth=True
        )

    async def push_charger_readings(
        self,
        readings: list[dict[str, Any]],
        charger: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /v1/me/charger/readings.

        `charger` is de metadata-envelope waarop de API auto-provisiont
        (`external_id`, `name`, `brand`). `status` mag vrije tekst zijn;
        de API vertaalt 'm naar laden/aangesloten/vrij.
        """
        payload: dict[str, Any] = {"readings": readings}
        if charger:
            payload["charger"] = charger
        return await self._request(
            "POST", "/v1/me/charger/readings", json=payload, with_auth=True
        )

    async def push_appliance_readings(self, body: dict[str, Any]) -> dict[str, Any]:
        """POST /v1/me/appliances/readings.

        `body` is één batch uit `appliances.ApplianceBuffer.take_batches`:
        `{"appliances": [{external_id, name, readings: [...]}, ...]}`. De API
        antwoordt 202 met `accepted`, `appliances` en `skipped_new` (apparaten
        die niet zijn aangemaakt omdat het huis aan z'n maximum zit).
        """
        return await self._request(
            "POST", "/v1/me/appliances/readings", json=body, with_auth=True
        )

    async def push_heatpump_readings(
        self,
        readings: list[dict[str, Any]],
        heat_pump: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """POST /v1/me/heatpump/readings.

        `heat_pump` is de metadata-envelope (`external_id`, `name`, `brand`,
        `model`, `kind`, `rated_power_kw`). Met meerdere warmtepompen in het
        huis en zonder `external_id` antwoordt de API met 422
        `errors/ambiguous-heat-pump`. Antwoord 202: `{accepted, heat_pump_id}`.
        """
        payload: dict[str, Any] = {"readings": readings}
        if heat_pump:
            payload["heat_pump"] = heat_pump
        return await self._request(
            "POST", "/v1/me/heatpump/readings", json=payload, with_auth=True
        )

    async def push_heatpump_daily(
        self,
        days: list[dict[str, Any]],
        heat_pump: dict[str, Any] | None = None,
        source: str = "myvaillant",
    ) -> dict[str, Any]:
        """POST /v1/me/heatpump/daily — dagcijfers van de fabrikant.

        `days`: 1–31 items `{date, electric_*_kwh, heat_*_kwh}` (NL-kalender-
        dag, kWh). Zelfde `heat_pump`-envelope en dezelfde regels voor
        `external_id`/ambiguïteit als `/readings`. Antwoord 202:
        `{accepted, heat_pump_id}`.
        """
        payload: dict[str, Any] = {"source": source, "days": days}
        if heat_pump:
            payload["heat_pump"] = heat_pump
        return await self._request(
            "POST", "/v1/me/heatpump/daily", json=payload, with_auth=True
        )

    async def current_usage(self) -> dict[str, Any]:
        """Snapshot — `live` (laatste reading), `today`, `meter`, `solar`.

        Gebruikt voor (a) probe bij setup om te bepalen welke 3-fase-velden
        de meter exposeert, (b) polling-fallback wanneer SSE faalt.
        """
        return await self._request("GET", "/v1/me/usage/current", with_auth=True)

    async def live_events_stream(self) -> AsyncIterator[tuple[str, dict[str, Any]]]:
        """Async generator over `/v1/me/usage/live-events` (Server-Sent Events).

        Yield't `(event_name, parsed_json_data)`-tuples per binnenkomend event.
        Stopt zodra de stream sluit (server cap'd op 5min, of disconnect);
        upstream-coordinator regelt reconnect-strategie.

        Onbekende event-types (bijv. toekomstige `solar-reading`) worden
        gewoon doorgegeven — de coordinator beslist wat ermee te doen. SSE-
        comments/heartbeats (`: ping`) worden stil geconsumeerd; de read-
        timeout op `SSE_HEARTBEAT_TIMEOUT` triggert een reconnect bij stilte.
        """
        url = f"{self._base_url}/v1/me/usage/live-events"
        headers = self._headers(with_auth=True)
        headers["Accept"] = "text/event-stream"
        # Geen overall request-timeout (server houdt 'm 5min open), wel een
        # read-timeout zodat heartbeat-loss een reconnect triggert.
        timeout = aiohttp.ClientTimeout(
            total=None, connect=15, sock_read=SSE_HEARTBEAT_TIMEOUT
        )
        try:
            async with self._session.get(
                url, headers=headers, timeout=timeout
            ) as resp:
                if resp.status in (401, 403):
                    text = await resp.text()
                    raise SlimHuysAuthError(f"{resp.status}: {text[:200]}")
                if resp.status >= 400:
                    text = await resp.text()
                    raise SlimHuysApiError(f"HTTP {resp.status}: {text[:200]}")

                # SSE-spec: frames gescheiden door blank line. Elke frame
                # heeft `event:` (default `message`) + `data:` (multi-line
                # mogelijk, joined met `\n`). `:` start een comment/heartbeat.
                event_name = "message"
                frame = SseFrameBuffer()

                # `resp.content` itereert chunks, niet regels — gebruik
                # readline() in een loop om SSE per-regel te parsen.
                while True:
                    try:
                        raw_line = await resp.content.readline()
                    except ValueError as err:
                        # aiohttp weigert één regel boven z'n buffergrens.
                        raise SlimHuysApiError(f"sse regel te lang: {err}") from err
                    if not raw_line:
                        break  # stream gesloten
                    try:
                        line = raw_line.decode("utf-8").rstrip("\r\n")
                    except UnicodeDecodeError:
                        continue

                    if line == "":
                        # Frame-einde — yield als er data is
                        if frame.overflowed:
                            _LOGGER.warning(
                                "SSE: frame groter dan %d bytes genegeerd",
                                MAX_SSE_FRAME_BYTES,
                            )
                        data_str = frame.take()
                        if data_str is not None:
                            try:
                                payload = _json.loads(data_str)
                            except _json.JSONDecodeError:
                                _LOGGER.debug(
                                    "SSE: ongeldige JSON voor event %r: %r",
                                    event_name, data_str[:120],
                                )
                                payload = None
                            if payload is not None:
                                yield event_name, payload
                        event_name = "message"
                        continue

                    if line.startswith(":"):
                        # Comment / heartbeat — negeer (read-timeout doet het werk)
                        continue
                    if line.startswith("event:"):
                        event_name = line[6:].strip() or "message"
                    elif line.startswith("data:"):
                        frame.add(line[5:].lstrip())
                    # Andere SSE-velden (id:, retry:) negeren we expliciet
        except (asyncio.TimeoutError, TimeoutError) as err:
            raise SlimHuysApiError("sse timeout") from err
        except aiohttp.ClientError as err:
            raise SlimHuysApiError(f"sse transport: {err}") from err

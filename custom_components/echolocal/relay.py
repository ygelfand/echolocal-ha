from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Mapping
from typing import Any

import aiohttp
from homeassistant.components.web_rtc import async_get_ice_servers, async_register_ice_servers
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from webrtc_models import RTCIceServer

from .const import (
    CONF_CLOUDFLARE,
    CONF_CREDENTIAL,
    CONF_KEY_ID,
    CONF_SECRET,
    CONF_TURN,
    CONF_URLS,
    CONF_USERNAME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

CREDENTIALS = "https://rtc.live.cloudflare.com/v1/turn/keys/{key}/credentials/generate-ice-servers"

# Cloudflare's longest credential life.
LIFE = 48 * 3600
REFRESH = 12 * 3600
RETRY = 5 * 60
TIMEOUT = aiohttp.ClientTimeout(total=15)
UNREACHABLE = (aiohttp.ClientError, TimeoutError, KeyError, TypeError, ValueError)

URL = re.compile(r"(stun|turn)s?:[^\s/@]+")
KEY_ID = re.compile(r"[0-9A-Za-z_-]+")


class RefusedKey(Exception):
    pass


def turn_error(turn: Mapping[str, Any]) -> str | None:
    urls = turn.get(CONF_URLS) or []
    if any(not URL.fullmatch(url) for url in urls):
        return "turn_url"
    login = turn.get(CONF_USERNAME), turn.get(CONF_CREDENTIAL)
    if any(url.startswith("turn") for url in urls) and not all(login):
        return "turn_login"
    if not urls and any(login):
        return "turn_missing"
    return None


def turn_servers(turn: Mapping[str, Any]) -> list[RTCIceServer]:
    urls = turn.get(CONF_URLS) or []
    if not urls:
        return []
    return [RTCIceServer(urls, turn.get(CONF_USERNAME), turn.get(CONF_CREDENTIAL))]


async def cloudflare_servers(hass: HomeAssistant, key: str, secret: str) -> list[RTCIceServer]:
    if not KEY_ID.fullmatch(key):
        raise RefusedKey
    async with async_get_clientsession(hass).post(
        CREDENTIALS.format(key=key),
        headers={"Authorization": f"Bearer {secret}"},
        json={"ttl": LIFE},
        timeout=TIMEOUT,
    ) as resp:
        if resp.status in (400, 401, 403, 404):
            raise RefusedKey
        resp.raise_for_status()
        answer = await resp.json()
    return [
        RTCIceServer(server["urls"], server.get("username"), server.get("credential"))
        for server in answer["iceServers"]
    ]


class Cloudflare:
    def __init__(self, hass: HomeAssistant, key: str, secret: str) -> None:
        self._hass = hass
        self._key = key
        self._secret = secret
        self._servers: list[RTCIceServer] = []
        self._until = 0.0

    @callback
    def servers(self) -> list[RTCIceServer]:
        return self._servers if time.monotonic() < self._until else []

    async def refresh(self) -> int:
        asked = time.monotonic()
        try:
            self._servers = await cloudflare_servers(self._hass, self._key, self._secret)
        except RefusedKey:
            _LOGGER.warning("Cloudflare refused the TURN key")
            return REFRESH
        except UNREACHABLE as err:
            _LOGGER.warning("Getting a TURN login from Cloudflare failed: %s", err)
            return RETRY
        self._until = asked + LIFE
        return REFRESH

    async def run(self) -> None:
        while True:
            await asyncio.sleep(await self.refresh())


def stun_urls(servers: list[RTCIceServer]) -> list[str]:
    urls: list[str] = []
    for server in servers:
        urls.extend([server.urls] if isinstance(server.urls, str) else server.urls)
    return list(dict.fromkeys(url for url in urls if url.startswith("stun:")))


def async_setup(hass: HomeAssistant) -> None:
    async def stun_servers(_call: ServiceCall) -> ServiceResponse:
        return {"urls": stun_urls(async_get_ice_servers(hass))}

    hass.services.async_register(
        DOMAIN, "stun_servers", stun_servers, supports_response=SupportsResponse.ONLY
    )


@callback
def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if servers := turn_servers(entry.options.get(CONF_TURN, {})):
        entry.async_on_unload(async_register_ice_servers(hass, lambda: servers))

    cloudflare = entry.options.get(CONF_CLOUDFLARE, {})
    key, secret = cloudflare.get(CONF_KEY_ID), cloudflare.get(CONF_SECRET)
    if key and secret:
        source = Cloudflare(hass, key, secret)
        entry.async_on_unload(async_register_ice_servers(hass, source.servers))
        entry.async_create_background_task(hass, source.run(), "echolocal cloudflare turn")

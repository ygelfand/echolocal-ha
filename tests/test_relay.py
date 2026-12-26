import aiohttp
import pytest
from homeassistant.components.web_rtc import async_get_ice_servers
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry

from custom_components.echolocal import relay
from custom_components.echolocal.config_flow import EchoLocalOptionsFlow
from custom_components.echolocal.const import DOMAIN
from custom_components.echolocal.relay import CREDENTIALS, LIFE, REFRESH, RETRY, turn_error

ENDPOINT = CREDENTIALS.format(key="key1")
ANSWER = {
    "iceServers": [
        {"urls": ["stun:stun.cloudflare.com:3478"]},
        {
            "urls": ["turn:turn.cloudflare.com:3478?transport=udp"],
            "username": "u",
            "credential": "c",
        },
    ]
}
CLOUDFLARE = {"key_id": "key1", "secret": "s3cret"}
TURN = {"urls": ["turn:turn.example.com:3478"], "username": "calls", "credential": "pw"}


@pytest.fixture(autouse=True)
async def web_rtc(hass: HomeAssistant) -> None:
    assert await async_setup_component(hass, "web_rtc", {})


def turn_urls(hass: HomeAssistant) -> list[str]:
    return [
        url
        for server in async_get_ice_servers(hass)
        for url in ([server.urls] if isinstance(server.urls, str) else server.urls)
        if url.startswith("turn")
    ]


@pytest.mark.parametrize(
    ("turn", "error"),
    [
        ({}, None),
        (TURN, None),
        ({"urls": ["stun:stun.example.com:3478"]}, None),
        ({"urls": ["turns:turn.example.com:443?transport=tcp"]}, "turn_login"),
        ({"urls": ["https://turn.example.com"]}, "turn_url"),
        ({"urls": ["turn.example.com:3478"]}, "turn_url"),
        ({"username": "calls", "credential": "pw"}, "turn_missing"),
    ],
)
def test_turn_settings_are_checked(turn, error):
    assert turn_error(turn) == error


async def test_a_turn_server_joins_home_assistants_list_until_unloaded(hass: HomeAssistant):
    entry = MockConfigEntry(domain=DOMAIN, options={"turn": TURN})
    entry.add_to_hass(hass)
    relay.async_setup_entry(hass, entry)
    assert turn_urls(hass) == TURN["urls"]
    server = async_get_ice_servers(hass)[-1]
    assert (server.username, server.credential) == ("calls", "pw")

    await entry._async_process_on_unload(hass)
    assert turn_urls(hass) == []


async def test_cloudflare_servers_join_the_list_until_unloaded(hass: HomeAssistant, aioclient_mock):
    aioclient_mock.post(ENDPOINT, status=201, json=ANSWER)
    entry = MockConfigEntry(domain=DOMAIN, options={"cloudflare": CLOUDFLARE})
    entry.add_to_hass(hass)
    relay.async_setup_entry(hass, entry)
    await hass.async_block_till_done()
    assert turn_urls(hass) == ANSWER["iceServers"][1]["urls"]
    _, _, body, headers = aioclient_mock.mock_calls[0]
    assert body == {"ttl": LIFE}
    assert headers["Authorization"] == "Bearer s3cret"

    await entry._async_process_on_unload(hass)
    assert turn_urls(hass) == []


async def test_a_failed_refresh_keeps_the_login_until_it_expires(
    hass: HomeAssistant, aioclient_mock, monkeypatch: pytest.MonkeyPatch
):
    now = 1000.0
    monkeypatch.setattr(relay.time, "monotonic", lambda: now)
    source = relay.Cloudflare(hass, "key1", "s3cret")
    aioclient_mock.post(ENDPOINT, status=201, json=ANSWER)
    assert await source.refresh() == REFRESH
    assert len(source.servers()) == 2

    aioclient_mock.clear_requests()
    aioclient_mock.post(ENDPOINT, exc=aiohttp.ClientError())
    now += REFRESH
    assert await source.refresh() == RETRY
    assert len(source.servers()) == 2

    now += LIFE
    assert source.servers() == []


async def test_devices_only_get_the_stun_addresses(hass: HomeAssistant):
    relay.async_setup(hass)
    entry = MockConfigEntry(domain=DOMAIN, options={"turn": TURN})
    entry.add_to_hass(hass)
    relay.async_setup_entry(hass, entry)
    answer = await hass.services.async_call(
        DOMAIN, "stun_servers", {}, blocking=True, return_response=True
    )
    assert answer["urls"]
    assert all(url.startswith("stun:") for url in answer["urls"])
    assert "pw" not in str(answer)


@pytest.fixture
def options_flow(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> EchoLocalOptionsFlow:
    entry = MockConfigEntry(domain=DOMAIN, options={"sidebar": True})
    entry.add_to_hass(hass)
    flow = EchoLocalOptionsFlow()
    flow.hass = hass
    flow.handler = entry.entry_id
    return flow


@pytest.mark.parametrize(
    ("status", "cloudflare", "error"),
    [
        (201, CLOUDFLARE, None),
        (401, CLOUDFLARE, "cloudflare_refused"),
        (503, CLOUDFLARE, "cloudflare_unreachable"),
        (201, {"key_id": "key1"}, "cloudflare_missing"),
        (201, {"key_id": "../x", "secret": "s"}, "cloudflare_refused"),
        (201, {}, None),
    ],
)
async def test_the_options_check_the_cloudflare_key(
    hass: HomeAssistant, aioclient_mock, options_flow, status, cloudflare, error
):
    aioclient_mock.post(ENDPOINT, status=status, json=ANSWER)
    shown = await options_flow.async_step_init()
    assert shown["type"] is FlowResultType.FORM
    given = shown["data_schema"]({"sidebar": False, "turn": {}, "cloudflare": cloudflare})
    result = await options_flow.async_step_init(given)
    if error is None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"]["cloudflare"] == cloudflare
        return
    assert result["errors"] == {"base": error}
    assert result["data_schema"]({"turn": {}, "cloudflare": {}})["sidebar"] is False

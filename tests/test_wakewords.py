import io
import json
from pathlib import Path

import pytest
from homeassistant.components.esphome.assist_satellite import async_get_custom_wake_words
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.echolocal import wakewords


@pytest.fixture
async def client(hass: HomeAssistant, hass_ws_client):
    assert await async_setup_component(hass, "http", {})
    assert await async_setup_component(hass, "websocket_api", {})
    hass.config.internal_url = "http://192.168.1.2:8123"
    wakewords.async_invalidate(hass)
    await wakewords.async_setup(hass)
    yield await hass_ws_client(hass)
    wakewords.async_invalidate(hass)


async def offered(hass: HomeAssistant) -> dict[str, str]:
    return {k: v.wake_word for k, v in (await async_get_custom_wake_words(hass)).items()}


def place(hass: HomeAssistant, wake_id: str, spoken: str) -> None:
    store = Path(hass.config.path("custom_wake_words"))
    store.mkdir(exist_ok=True)
    (store / f"{wake_id}.tflite").write_bytes(b"model")
    (store / f"{wake_id}.json").write_text(json.dumps({"type": "micro", "wake_word": spoken}))


async def test_an_upload_is_offered_without_a_restart(hass: HomeAssistant, client, hass_client):
    assert await offered(hass) == {}
    model = io.BytesIO(b"model")
    model.name = "hey_test.tflite"
    http = await hass_client()
    answer = await http.post("/api/echolocal/wake_words", data={"file": model})
    assert answer.status == 200
    assert await offered(hass) == {"hey_test": "hey test"}


async def test_edits_and_removals_are_offered_without_a_restart(hass: HomeAssistant, client):
    await hass.async_add_executor_job(place, hass, "hey_test", "Hey Test")
    assert await offered(hass) == {"hey_test": "Hey Test"}

    await client.send_json_auto_id(
        {
            "type": "echolocal/wake_words/update",
            "wake_word_id": "hey_test",
            "wake_word": "New Name",
        }
    )
    assert (await client.receive_json())["success"]
    assert await offered(hass) == {"hey_test": "New Name"}

    await client.send_json_auto_id(
        {"type": "echolocal/wake_words/delete", "wake_word_id": "hey_test"}
    )
    assert (await client.receive_json())["success"]
    assert await offered(hass) == {}

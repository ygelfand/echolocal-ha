from __future__ import annotations

import json
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import voluptuous as vol
from homeassistant.components import assist_pipeline, media_source, tts, websocket_api
from homeassistant.components.conversation import ConversationInput
from homeassistant.components.conversation.agent_manager import get_agent_manager
from homeassistant.components.esphome import DOMAIN as ESPHOME_DOMAIN
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.network import NoURLAvailableError, get_url

from . import personal
from .const import ACTIONS_EVENT, MANUFACTURERS

_LOGGER = logging.getLogger(__name__)

DATA = "echolocal_triggers"
CHANGED = "echolocal_actions_changed"

HISTORY = 50

SPEECH = "speech"

NOT_HERE = "That isn't available on this device"
FAILED = "That didn't work"


@dataclass
class Declared:
    actions: dict[str, dict[str, Any]]
    at: float
    entries: set[str] = field(default_factory=set)


@dataclass
class Match:
    at: float
    sentence: str
    action: str
    device_id: str | None
    reply: str


@dataclass
class Triggers:
    hass: HomeAssistant
    devices: dict[str, Declared] = field(default_factory=dict)
    registered: dict[tuple[str, str, str], Callable[[], None]] = field(default_factory=dict)
    history: deque[Match] = field(default_factory=lambda: deque(maxlen=HISTORY))

    @callback
    def declared(self, event: Event) -> None:
        device_id = event.data.get("device_id")
        if not device_id:
            return
        try:
            body = json.loads(event.data.get("actions", "{}"))
        except ValueError:
            _LOGGER.warning("%s declared actions that are not JSON", device_id)
            return
        actions = {a["name"]: a for a in body.get("actions", []) if a.get("name")}
        device = dr.async_get(self.hass).async_get(device_id)
        entries = set(device.config_entries) if device is not None else set()
        self.devices[device_id] = Declared(actions=actions, at=time.time(), entries=entries)
        self._sync()

    @callback
    def entry_changed(self, change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain != ESPHOME_DOMAIN:
            return
        if change != ConfigEntryChange.REMOVED and entry.state is ConfigEntryState.LOADED:
            return
        self.forget(
            [d for d, declared in self.devices.items() if entry.entry_id in declared.entries]
        )

    @callback
    def device_changed(self, event: Event[dr.EventDeviceRegistryUpdatedData]) -> None:
        device_id = event.data["device_id"]
        if device_id not in self.devices:
            return
        device = dr.async_get(self.hass).async_get(device_id)
        if event.data["action"] == "remove" or device is None or device.disabled:
            self.forget([device_id])

    @callback
    def forget(self, device_ids: list[str]) -> None:
        if not device_ids:
            return
        for device_id in device_ids:
            self.devices.pop(device_id, None)
        self._sync()

    @callback
    def stop(self) -> None:
        for unregister in self.registered.values():
            unregister()
        self.registered.clear()
        async_dispatcher_send(self.hass, CHANGED)

    @callback
    def _sync(self) -> None:
        wanted: dict[tuple[str, str, str], None] = {}
        for declared in self.devices.values():
            for name, action in declared.actions.items():
                for trigger in action.get("triggers") or []:
                    sentence = trigger.get("sentence")
                    if sentence:
                        args = json.dumps(trigger.get("args") or {}, sort_keys=True)
                        wanted[(name, sentence, args)] = None

        for key in list(self.registered):
            if key not in wanted:
                self.registered.pop(key)()

        manager = get_agent_manager(self.hass)
        for key in wanted:
            if key in self.registered:
                continue
            name, sentence, args = key
            self.registered[key] = manager.register_trigger(
                sentences=[sentence],
                trigger_callback=self._handler(name, sentence, json.loads(args)),
            )
        _LOGGER.debug("voice triggers: %s", sorted(self.registered))
        async_dispatcher_send(self.hass, CHANGED)

    def _handler(self, name: str, sentence: str, fixed: dict[str, str]):
        async def matched(user_input: ConversationInput, result: Any) -> str | None:
            device_id = self._hearer(user_input)
            trigger = self._trigger(device_id, name, sentence, fixed)
            if trigger is None or _excluded(user_input.text, trigger.get("except")):
                return None
            slots = {
                slot: entity.value.strip() if isinstance(entity.value, str) else entity.value
                for slot, entity in result.entities.items()
            }
            reply = await self._run(device_id, name, {**fixed, **slots}, user_input.language)
            self.history.appendleft(Match(time.time(), user_input.text, name, device_id, reply))
            async_dispatcher_send(self.hass, CHANGED)
            return reply or None

        return matched

    def _trigger(
        self, device_id: str | None, name: str, sentence: str, fixed: dict[str, str]
    ) -> dict[str, Any] | None:
        declared = self.devices.get(device_id or "")
        action = declared.actions.get(name) if declared else None
        if action is None:
            return None
        for t in action.get("triggers") or []:
            if t.get("sentence") == sentence and (t.get("args") or {}) == fixed:
                return t
        return None

    def _hearer(self, user_input: ConversationInput) -> str | None:
        if user_input.satellite_id:
            entry = er.async_get(self.hass).async_get(user_input.satellite_id)
            if entry is not None and entry.device_id:
                return entry.device_id
        return user_input.device_id

    async def _run(
        self, device_id: str | None, name: str, values: dict[str, Any], language: str | None
    ) -> str:
        declared = self.devices.get(device_id or "")
        action = declared.actions.get(name) if declared else None
        node = _node(self.hass, device_id) if action else None
        if action is None or node is None:
            return NOT_HERE

        data = {
            arg["name"]: _typed(arg.get("type"), values[arg["name"]])
            for arg in action.get("args", [])
            if arg.get("name") in values
        }
        for arg in action.get("args", []):
            data.setdefault(arg["name"], _typed(arg.get("type"), None))
            if arg.get("type") == SPEECH and data[arg["name"]]:
                try:
                    data[arg["name"]] = await _speech(
                        self.hass, device_id, data[arg["name"]], language
                    )
                except HomeAssistantError as err:
                    _LOGGER.warning("speaking %s for %s failed: %s", arg["name"], name, err)
                    return FAILED
        try:
            response = await self.hass.services.async_call(
                ESPHOME_DOMAIN,
                f"{node}_{name}",
                data,
                blocking=True,
                return_response=True,
            )
        except HomeAssistantError as err:
            _LOGGER.warning("%s on %s failed: %s", name, node, err)
            return FAILED
        answer = _field(response, "answer")
        if name == personal.ACTION and isinstance(answer, dict):
            reply = await self._personal(device_id, node, action, answer, values)
        else:
            reply = _reply(response)
        return FAILED if reply is None else reply

    async def _personal(
        self,
        device_id: str | None,
        node: str,
        action: dict[str, Any],
        answer: dict[str, Any],
        values: dict[str, Any],
    ) -> str | None:
        replies = answer.get("replies") or {}
        slots = answer.get("slots")
        if isinstance(slots, dict):
            values = {**values, **slots}
        outcome = await personal.answer(self.hass, device_id, answer.get("speaker"), values)
        if outcome is not None and outcome.key in replies:
            return replies[outcome.key]
        if outcome is not None and outcome.data is not None:
            data = {arg["name"]: _typed(arg.get("type"), None) for arg in action.get("args", [])}
            data.update(operation=personal.REPLY, key=outcome.key, data=json.dumps(outcome.data))
            try:
                response = await self.hass.services.async_call(
                    ESPHOME_DOMAIN,
                    f"{node}_{personal.ACTION}",
                    data,
                    blocking=True,
                    return_response=True,
                )
            except HomeAssistantError as err:
                _LOGGER.warning("phrasing %s on %s failed: %s", outcome.key, node, err)
                response = None
            phrased = _field(_field(response, "answer"), "reply")
            if isinstance(phrased, str) and phrased:
                return phrased
        return replies.get(personal.FAILED)

    def as_dict(self) -> dict[str, Any]:
        return {
            "devices": {
                device_id: {
                    "at": d.at,
                    "actions": [
                        {**a, "entity": _switch(self.hass, device_id, a.get("switch"))}
                        for a in d.actions.values()
                    ],
                }
                for device_id, d in self.devices.items()
            },
            "history": [m.__dict__ for m in self.history],
        }


def _switch(hass: HomeAssistant, device_id: str, name: str | None) -> str | None:
    if not name:
        return None
    devices = dr.async_get(hass)
    owned = {device_id} | {d.id for d in devices.devices.values() if d.via_device_id == device_id}
    suffix = f"/switch/{name}"
    for entry in er.async_get(hass).entities.values():
        if (
            entry.domain == "switch"
            and entry.platform == ESPHOME_DOMAIN
            and entry.device_id in owned
            and entry.unique_id.endswith(suffix)
        ):
            return entry.entity_id
    return None


def _typed(kind: str | None, value: Any) -> Any:
    if kind == "bool":
        return str(value).lower() in ("true", "1", "yes", "on") if value is not None else False
    if kind == "int":
        try:
            return int(value)
        except (TypeError, ValueError):
            return 0
    if kind == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0
    return "" if value is None else str(value)


async def _speech(
    hass: HomeAssistant, device_id: str | None, text: str, language: str | None
) -> str:
    pipeline = _pipeline(hass, device_id)
    options = {tts.ATTR_VOICE: pipeline.tts_voice} if pipeline.tts_voice else None
    media_id = tts.generate_media_source_id(
        hass,
        text,
        engine=pipeline.tts_engine,
        language=pipeline.tts_language or language,
        options=options,
    )
    resolved = await media_source.async_resolve_media(hass, media_id, None)
    url = resolved.url
    if url.startswith("/"):
        try:
            url = get_url(hass, prefer_external=False) + url
        except NoURLAvailableError as err:
            raise HomeAssistantError("Home Assistant has no address the device can reach") from err
    return url


def _pipeline(hass: HomeAssistant, device_id: str | None) -> Any:
    chosen = None
    if device_id:
        for entry in er.async_entries_for_device(er.async_get(hass), device_id):
            if entry.domain == "select" and entry.unique_id.endswith("-pipeline"):
                state = hass.states.get(entry.entity_id)
                chosen = state.state if state else None
    for pipeline in assist_pipeline.async_get_pipelines(hass):
        if chosen and pipeline.name == chosen:
            return pipeline
    return assist_pipeline.async_get_pipeline(hass)


def _field(response: Any, key: str) -> Any:
    if not isinstance(response, dict):
        return None
    if key in response:
        return response[key]
    inner = response.get("response")
    if isinstance(inner, dict):
        return inner.get(key)
    return None


def _excluded(text: str, endings: Any) -> bool:
    said = _plain(text)
    for ending in endings or []:
        tail = _plain(ending) if isinstance(ending, str) else ""
        if tail and (said == tail or said.endswith(" " + tail)):
            return True
    return False


def _plain(text: str) -> str:
    return " ".join(text.lower().split()).rstrip(".!?,;:")


def _reply(response: Any) -> str | None:
    reply = _field(response, "reply")
    return reply if isinstance(reply, str) else None


def _node(hass: HomeAssistant, device_id: str | None) -> str | None:
    if not device_id:
        return None
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return None
    entry = hass.config_entries.async_get_entry(device.config_entry_id)
    if entry is None or entry.domain != ESPHOME_DOMAIN:
        return None
    info = getattr(getattr(entry, "runtime_data", None), "device_info", None)
    if info is not None and info.manufacturer in MANUFACTURERS:
        return info.name.replace("-", "_")
    return None


async def async_setup(hass: HomeAssistant) -> None:
    hass.data[DATA] = Triggers(hass)
    websocket_api.async_register_command(hass, ws_actions)


@callback
def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    triggers: Triggers = hass.data[DATA]
    entry.async_on_unload(hass.bus.async_listen(ACTIONS_EVENT, triggers.declared))
    entry.async_on_unload(
        async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, triggers.entry_changed)
    )
    entry.async_on_unload(
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, triggers.device_changed)
    )
    entry.async_on_unload(triggers.stop)
    triggers._sync()


@websocket_api.websocket_command({vol.Required("type"): "echolocal/actions"})
@callback
def ws_actions(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    @callback
    def send() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], hass.data[DATA].as_dict()))

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, CHANGED, send)
    connection.send_result(msg["id"])
    send()

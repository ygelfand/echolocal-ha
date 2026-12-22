"""Trigger sentences a device declares it does not take."""

from types import SimpleNamespace

from homeassistant.config_entries import ConfigEntryChange, ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.echolocal import triggers
from custom_components.echolocal.triggers import _excluded

SENTENCE = "(schaue|zeige|spiele) {channel} auf [dem] {device}"

DECLARED = {
    "youtube_tv": {
        "name": "youtube_tv",
        "triggers": [{"sentence": SENTENCE, "args": {"operation": "watch"}}],
    }
}


class Manager:
    def __init__(self) -> None:
        self.live: set[str] = set()

    def register_trigger(self, sentences, trigger_callback):
        sentence = sentences[0]
        self.live.add(sentence)
        return lambda: self.live.discard(sentence)


def listening(hass: HomeAssistant, monkeypatch) -> tuple[triggers.Triggers, Manager]:
    manager = Manager()
    monkeypatch.setattr(triggers, "get_agent_manager", lambda hass: manager)
    t = triggers.Triggers(hass)
    t.devices["display"] = triggers.Declared(actions=DECLARED, at=0, entries={"esphome_display"})
    t._sync()
    assert manager.live == {SENTENCE}
    return t, manager


def entry(state: ConfigEntryState, domain: str = "esphome") -> SimpleNamespace:
    return SimpleNamespace(domain=domain, state=state, entry_id="esphome_display")


async def test_turning_off_the_devices_entry_drops_its_sentences(
    hass: HomeAssistant, monkeypatch
) -> None:
    t, manager = listening(hass, monkeypatch)
    t.entry_changed(ConfigEntryChange.UPDATED, entry(ConfigEntryState.LOADED))
    t.entry_changed(ConfigEntryChange.UPDATED, entry(ConfigEntryState.NOT_LOADED, "cast"))
    assert manager.live == {SENTENCE}

    t.entry_changed(ConfigEntryChange.UPDATED, entry(ConfigEntryState.NOT_LOADED))
    assert manager.live == set() and "display" not in t.devices


async def test_deleting_the_devices_entry_drops_its_sentences(
    hass: HomeAssistant, monkeypatch
) -> None:
    t, manager = listening(hass, monkeypatch)
    t.entry_changed(ConfigEntryChange.REMOVED, entry(ConfigEntryState.LOADED))
    assert manager.live == set()


async def test_removing_the_device_drops_its_sentences(hass: HomeAssistant, monkeypatch) -> None:
    t, manager = listening(hass, monkeypatch)
    t.device_changed(SimpleNamespace(data={"action": "remove", "device_id": "display"}))
    assert manager.live == set()


async def test_a_device_that_answers_nothing_leaves_the_sentence_to_others(
    hass: HomeAssistant, monkeypatch
) -> None:
    t = triggers.Triggers(hass)
    t.devices["display"] = triggers.Declared(actions=DECLARED, at=0)
    replies = iter(["", "Watching NDR 2 on Den"])

    async def run(*_):
        return next(replies)

    monkeypatch.setattr(t, "_run", run)
    matched = t._handler("youtube_tv", SENTENCE, {"operation": "watch"})
    said = SimpleNamespace(
        satellite_id=None, device_id="display", text="Spiele NDR 2 auf dem Radio", language="de"
    )
    result = SimpleNamespace(entities={})
    assert await matched(said, result) is None
    assert await matched(said, result) == "Watching NDR 2 on Den"


async def test_unloading_echolocal_unregisters_everything_and_setup_brings_it_back(
    hass: HomeAssistant, monkeypatch
) -> None:
    t, manager = listening(hass, monkeypatch)
    t.stop()
    assert manager.live == set() and not t.registered
    t._sync()
    assert manager.live == {SENTENCE}


async def test_a_sentence_heard_where_it_was_not_declared_falls_through(
    hass: HomeAssistant,
) -> None:
    t = triggers.Triggers(hass)
    t.devices["display"] = triggers.Declared(
        actions={
            "youtube_tv": {
                "name": "youtube_tv",
                "triggers": [{"sentence": SENTENCE, "args": {"operation": "watch"}}],
            }
        },
        at=0,
    )
    matched = t._handler("youtube_tv", SENTENCE, {"operation": "watch"})
    result = SimpleNamespace(entities={})

    for hearer in ("kitchen_satellite", None):
        said = SimpleNamespace(
            satellite_id=None,
            device_id=hearer,
            text="Spiele NDR 2 auf dem Radio",
            language="de",
        )
        assert await matched(said, result) is None
    assert not t.history


def test_an_utterance_ending_in_an_excluded_phrase_is_left_alone() -> None:
    assert _excluded("Watch ESPN on IPTV.", ["on iptv"])
    assert _excluded("put on  bbc one   on iptv", ["on youtube tv", "on iptv"])


def test_other_utterances_are_taken() -> None:
    assert not _excluded("watch ESPN", ["on iptv"])
    assert not _excluded("watch ESPN on the kitchen tv", ["on iptv"])
    assert not _excluded("watch tiptv", ["iptv"])
    assert not _excluded("watch ESPN on iptv", None)
    assert not _excluded("watch ESPN on iptv", [""])

import sys
from types import SimpleNamespace as NS

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.echolocal import music
from custom_components.echolocal.music import (
    contents,
    favorite,
    media,
    owner,
    playable,
    recommended,
    row,
    searched,
    shelf,
    speakers,
    waveform,
)

UNIVERSAL = NS(
    player_id="up1a2b3c4d",
    output_protocols=[
        NS(output_protocol_id="AA:BB:CC:00:11:22"),
        NS(output_protocol_id="ap1234"),
    ],
)
NATIVE = NS(player_id="ddeeff334455", output_protocols=[])
OWN_PROTOCOL = NS(
    player_id="up49c3b929",
    output_protocols=[
        NS(output_protocol_id="native"),
        NS(output_protocol_id="509b1323-50ac-3c48-18b8-3506c72e5704"),
    ],
    protocols=[
        NS(protocol_id="80:30:49:CD:E4:ED"),
        NS(protocol_id="509b1323-50ac-3c48-18b8-3506c72e5704"),
    ],
    legacy_ids=[],
)
MERGED = NS(
    player_id="up72b9f844", output_protocols=[], protocols=None, legacy_ids=["4cefc0f1af40"]
)
DEVICE_MAC = NS(
    player_id="up1f50665b",
    output_protocols=[NS(output_protocol_id="native")],
    device_info=NS(identifiers={"mac_address": "10:96:93:8B:40:66", "ip_address": "10.0.0.9"}),
)


@pytest.mark.parametrize(
    ("player", "want"),
    [
        ("aabbcc001122", UNIVERSAL),
        ("aa:bb:cc:00:11:22", UNIVERSAL),
        ("DD:EE:FF:33:44:55", NATIVE),
        ("80:30:49:cd:e4:ed", OWN_PROTOCOL),
        ("4c:ef:c0:f1:af:40", MERGED),
        ("10:96:93:8b:40:66", DEVICE_MAC),
        ("10.0.0.9", None),
        ("010203040506", None),
    ],
)
def test_owner_is_the_player_holding_our_sendspin_output(player, want):
    assert owner([UNIVERSAL, NATIVE, OWN_PROTOCOL, MERGED, DEVICE_MAC], player) is want


def test_known_ids_tolerate_missing_and_odd_fields():
    bare = NS(player_id="up1")
    odd = NS(
        player_id="up2",
        output_protocols=None,
        protocols=[NS(), NS(protocol_id=None), NS(protocol_id="AA-BB")],
        legacy_ids=None,
        device_info=NS(identifiers=None),
    )
    no_identifiers = NS(player_id="up3", device_info=NS())
    assert music.known_ids(bare) == ["up1"]
    assert music.known_ids(odd) == ["up2", "aabb"]
    assert music.known_ids(no_identifiers) == ["up3"]
    assert music.known_ids(DEVICE_MAC) == ["up1f50665b", "native", "1096938b4066"]
    assert music.known_ids(OWN_PROTOCOL) == [
        "up49c3b929",
        "native",
        "509b132350ac3c4818b83506c72e5704",
        "803049cde4ed",
    ]


def test_speakers_list_entities_and_mark_ours():
    registry = NS(
        async_get_entity_id=lambda domain, platform, uid: {
            "up1a2b3c4d": "media_player.athena_2",
            "ddeeff334455": "media_player.kitchen",
        }.get(uid)
    )
    hidden = NS(player_id="nohaentity", output_protocols=[])
    players = [
        NS(name="athena", **vars(UNIVERSAL)),
        NS(name="Kitchen", **vars(NATIVE)),
        NS(name="ghost", **vars(hidden)),
    ]
    assert speakers(registry, players, "aabbcc001122") == [
        {
            "entity_id": "media_player.athena_2",
            "name": "athena",
            "mine": True,
            "ids": ["up1a2b3c4d", "aabbcc001122", "ap1234"],
        },
        {
            "entity_id": "media_player.kitchen",
            "name": "Kitchen",
            "mine": False,
            "ids": ["ddeeff334455"],
        },
    ]
    assert not any(s["mine"] for s in speakers(registry, players, ""))


def test_speakers_skip_players_music_assistant_hides_except_ours():
    registry = NS(async_get_entity_id=lambda domain, platform, uid: f"media_player.{uid}")
    players = [
        NS(name="athena", hide_in_ui=True, **vars(UNIVERSAL)),
        NS(name="Kitchen", **vars(NATIVE)),
        NS(name="group", player_id="grp", output_protocols=[], hide_in_ui=True),
        NS(name="web client", player_id="web", output_protocols=[], private=True),
    ]
    assert [s["name"] for s in speakers(registry, players, "aabbcc001122")] == [
        "athena",
        "Kitchen",
    ]
    assert [s["name"] for s in speakers(registry, players, "")] == ["Kitchen"]


def test_row_names_artists_and_falls_back_to_the_item_name():
    mass = NS(get_media_item_image_url=lambda item: "http://ma/img" if item.media_item else None)
    track = NS(
        queue_item_id="q1",
        name="ignored",
        duration=187,
        media_item=NS(name="Iris", artists=[NS(name="Goo Goo Dolls"), NS(name="Guest")]),
    )
    stream = NS(queue_item_id="q2", name="Radio", duration=None, media_item=None)
    assert row(mass, track) == {
        "id": "q1",
        "title": "Iris",
        "artist": "Goo Goo Dolls, Guest",
        "duration": 187,
        "image": "http://ma/img",
    }
    assert row(mass, stream) == {
        "id": "q2",
        "title": "Radio",
        "artist": "",
        "duration": 0,
        "image": "",
    }


def kind(value):
    return NS(value=value)


def test_media_rows_keep_playable_items_only():
    mass = NS(get_media_item_image_url=lambda item: "http://ma/" + item.name)
    album = NS(
        uri="spotify://album/1",
        media_type=kind("album"),
        name="Recovery",
        artists=[NS(name="Eminem")],
    )
    station = NS(uri="radio://2", media_type=kind("radio"), name="KEXP")
    folder = NS(uri="folder://3", media_type=kind("folder"), name="More")
    nameless = NS(uri="", media_type=kind("track"), name="Broken")
    assert playable([album, folder, station, nameless]) == [album, station]
    assert media(mass, album) == {
        "uri": "spotify://album/1",
        "type": "album",
        "name": "Recovery",
        "artist": "Eminem",
        "image": "http://ma/Recovery",
    }
    assert media(mass, station)["artist"] == ""


class FakeRecommendations:
    def __init__(self, folders, rows):
        self.music = NS(recommendations=self.listing)
        self.folders, self.rows, self.asked = folders, rows, []

    async def listing(self):
        return self.folders

    async def send_command(self, command, provider, item_id):
        self.asked.append((command, provider, item_id))
        return self.rows[item_id]

    def get_media_item_image_url(self, item):
        return ""


def parse(d):
    if d["name"] == "broken":
        raise ValueError(d)
    return NS(uri=d["uri"], media_type=kind(d["media_type"]), name=d["name"])


async def test_recommendations_fetch_each_empty_folders_items():
    held = NS(uri="t://9", media_type=kind("track"), name="Kept")
    folders = [
        NS(name="Mixes", icon="mdi-playlist", provider="spotify", item_id="mix", items=[]),
        NS(name="Held", icon=None, provider="library", item_id="held", items=[held]),
        NS(name="Empty", icon="", provider="library", item_id="none", items=[]),
    ]
    rows = {
        "mix": [
            {"uri": "p://1", "media_type": "playlist", "name": "Daily Mix"},
            {"uri": "f://2", "media_type": "folder", "name": "More"},
            {"uri": "p://3", "media_type": "playlist", "name": "broken"},
            {"uri": "", "media_type": "track", "name": "Nameless"},
        ],
        "none": [],
    }
    mass = FakeRecommendations(folders, rows)
    got = await recommended(mass, 5, parse)
    assert [(f["name"], [i["name"] for i in f["items"]]) for f in got["folders"]] == [
        ("Mixes", ["Daily Mix"]),
        ("Held", ["Kept"]),
    ]
    assert mass.asked == [
        ("music/recommendations/items", "spotify", "mix"),
        ("music/recommendations/items", "library", "none"),
    ]


async def test_search_flattens_kinds_and_shelf_lists_one_kind():
    track = NS(uri="t://1", media_type=kind("track"), name="Lose Yourself")
    artist = NS(uri="a://1", media_type=kind("artist"), name="Eminem")
    mix = NS(uri="p://1", media_type=kind("playlist"), name="Supermix")
    asked = []

    async def search(query, kinds, limit):
        asked.append((query, kinds, limit))
        return NS(artists=[artist], albums=[], tracks=[track], playlists=[mix], radio=[])

    async def playlists(limit, order_by):
        asked.append(("playlists", limit, order_by))
        return [mix]

    mass = NS(
        music=NS(search=search, get_library_playlists=playlists),
        get_media_item_image_url=lambda item: None,
    )
    got = await searched(mass, "eminem", 5, ["artist"])
    assert [i["name"] for i in got["items"]] == ["Eminem", "Lose Yourself", "Supermix"]
    assert (await shelf(mass, "playlist", 7))["items"][0]["name"] == "Supermix"
    assert asked == [("eminem", ["artist"], 5), ("playlists", 7, "sort_name")]


class FakeLibrary:
    def __init__(self, kind):
        self.kind = kind
        self.asked = []

    async def get_item_by_uri(self, uri):
        return NS(item_id="7", provider="spotify", name="Recovery", media_type=kind(self.kind))

    async def get_album_tracks(self, item_id, provider):
        self.asked.append(("album", item_id, provider))
        return [NS(uri="t://1", media_type=kind("track"), name="Talkin' 2 Myself")]

    async def get_playlist_tracks(self, item_id, provider):
        self.asked.append(("playlist", item_id, provider))
        return [NS(uri="t://2", media_type=kind("track"), name="Lose Yourself")] * 3

    async def get_artist_albums(self, item_id, provider):
        return [NS(uri="a://1", media_type=kind("album"), name="Relapse")]

    async def get_artist_tracks(self, item_id, provider):
        return [NS(uri="t://3", media_type=kind("track"), name="Beautiful")]


@pytest.mark.parametrize(
    ("what", "names", "asked"),
    [
        ("album", ["Talkin' 2 Myself"], [("album", "7", "spotify")]),
        ("playlist", ["Lose Yourself", "Lose Yourself"], [("playlist", "7", "spotify")]),
        ("artist", ["Relapse", "Beautiful"], []),
        ("track", [], []),
    ],
)
async def test_contents_list_what_an_item_holds(what, names, asked):
    library = FakeLibrary(what)
    mass = NS(music=library, get_media_item_image_url=lambda item: "")
    got = await contents(mass, "spotify://x/7", 2)
    assert got["name"] == "Recovery" and got["type"] == what
    assert [i["name"] for i in got["items"]] == names
    assert library.asked == asked


class FakeFavorites:
    def __init__(self, library):
        self.library = library
        self.done = []

    async def get_library_item_by_prov_id(self, media_type, item_id, provider):
        return self.library.get((provider, item_id))

    async def add_item_to_favorites(self, item):
        self.done.append(("add", item.name))
        held = self.library.setdefault((item.provider, item.item_id), NS(**vars(item)))
        held.favorite = True

    async def remove_item_from_favorites(self, media_type, item_id):
        self.done.append(("remove", item_id))
        for held in self.library.values():
            if held.item_id == item_id:
                held.favorite = False


def playing(item):
    return NS(current_item=NS(media_item=item) if item else None)


async def test_a_provider_track_is_found_through_the_library():
    track = NS(provider="ytmusic", item_id="yt1", media_type="track", name="Song", favorite=False)
    held = NS(provider="library", item_id="42", media_type="track", name="Song", favorite=True)
    music = FakeFavorites({("ytmusic", "yt1"): held})
    got = await favorite(NS(music=music), playing(track), None)
    assert got == {"known": True, "favorite": True, "title": "Song"}
    got = await favorite(NS(music=music), playing(track), False)
    assert got["favorite"] is False and music.done == [("remove", "42")]


async def test_liking_a_track_not_in_the_library_adds_it():
    track = NS(provider="ytmusic", item_id="yt2", media_type="track", name="New", favorite=False)
    music = FakeFavorites({})
    assert (await favorite(NS(music=music), playing(track), None))["favorite"] is False
    got = await favorite(NS(music=music), playing(track), True)
    assert got["favorite"] is True and music.done == [("add", "New")]


async def test_nothing_playing_is_unknown():
    got = await favorite(NS(music=FakeFavorites({})), playing(None), True)
    assert got == {"known": False, "favorite": False, "title": ""}


class FakeAnalysis:
    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    async def send_command(self, command, **args):
        self.asked.append((command, args))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


STREAMING = NS(
    current_item=NS(queue_item_id="q1", streamdetails=NS(provider="spotify--x", item_id="7"))
)


@pytest.mark.parametrize(
    ("answer", "bins"),
    [([0.0, 0.123456789, 1.0], [0.0, 0.123, 1.0]), (None, [])],
)
async def test_waveform_asks_for_the_stream_playing(answer, bins):
    mass = FakeAnalysis(answer)
    assert await waveform(mass, STREAMING) == {"queue_item_id": "q1", "bins": bins}
    assert mass.asked == [
        (
            "audio_analysis/wave_form",
            {"item_id": "7", "provider_instance_id_or_domain": "spotify--x"},
        )
    ]


@pytest.mark.parametrize(
    ("current", "item"),
    [(None, ""), (NS(queue_item_id="q1", streamdetails=None), "q1")],
)
async def test_waveform_is_empty_without_a_stream(current, item):
    mass = FakeAnalysis([1.0])
    assert await waveform(mass, NS(current_item=current)) == {"queue_item_id": item, "bins": []}
    assert mass.asked == []


async def test_waveform_reports_a_music_assistant_error(hass: HomeAssistant, monkeypatch):
    class MusicAssistantError(Exception):
        pass

    async def queue_of(hass, player):
        return FakeAnalysis(MusicAssistantError("Invalid command")), STREAMING

    errors = NS(MusicAssistantError=MusicAssistantError)
    monkeypatch.setitem(sys.modules, "music_assistant_models", NS(errors=errors))
    monkeypatch.setitem(sys.modules, "music_assistant_models.errors", errors)
    monkeypatch.setattr(music, "queue_of", queue_of)
    music.async_setup(hass)
    with pytest.raises(HomeAssistantError, match="Invalid command"):
        await hass.services.async_call(
            "echolocal", "music_waveform", {"player": "x"}, blocking=True, return_response=True
        )


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("music_search", {"query": "x"}),
        ("music_recommendations", {}),
        ("music_library", {"media_type": "album"}),
    ],
)
async def test_without_music_assistant_the_services_say_so(hass: HomeAssistant, service, data):
    music.async_setup(hass)
    with pytest.raises(ServiceValidationError, match="Music Assistant is not set up"):
        await hass.services.async_call(
            "echolocal", service, data, blocking=True, return_response=True
        )

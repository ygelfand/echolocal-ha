"""Trigger sentences a device declares it does not take."""

from custom_components.echolocal.triggers import _excluded


def test_an_utterance_ending_in_an_excluded_phrase_is_left_alone() -> None:
    assert _excluded("Watch ESPN on IPTV.", ["on iptv"])
    assert _excluded("put on  bbc one   on iptv", ["on youtube tv", "on iptv"])


def test_other_utterances_are_taken() -> None:
    assert not _excluded("watch ESPN", ["on iptv"])
    assert not _excluded("watch ESPN on the kitchen tv", ["on iptv"])
    assert not _excluded("watch tiptv", ["iptv"])
    assert not _excluded("watch ESPN on iptv", None)
    assert not _excluded("watch ESPN on iptv", [""])

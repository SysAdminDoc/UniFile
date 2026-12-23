"""The music tagger and the media lookup share one MusicBrainz client."""
from types import SimpleNamespace

import pytest

from unifile import musicbrainz_tagger as tagger
from unifile.media import providers

acoustid = pytest.importorskip("acoustid")

RECORDING = {
    "id": "rec-1",
    "title": "Under Pressure",
    "artist-credit": [
        {"name": "Queen", "joinphrase": " & ", "artist": {"name": "Queen"}},
        {"name": "David Bowie", "joinphrase": "", "artist": {"name": "David Bowie"}},
    ],
    "first-release-date": "1981-10-26",
    "releases": [{"id": "rel-1", "title": "Hot Space"}],
}


class Clock:
    """Time that only moves when someone sleeps."""

    def __init__(self):
        self.now = 1000.0
        self.time = lambda: self.now
        self.monotonic = self.time

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def musicbrainz(monkeypatch):
    clock, asked = Clock(), []
    server = SimpleNamespace(clock=clock, asked=asked, down=False)

    def answer(url, params=None, headers=None):
        asked.append((clock.now, url, headers["User-Agent"]))
        if server.down:
            raise providers.ProviderError("HTTP 503")
        return {"recordings": [RECORDING]} if url.endswith("/recording") else RECORDING

    monkeypatch.setattr(providers, "time", clock)
    monkeypatch.setattr(providers, "_MUSICBRAINZ_LAST_REQUEST", 0.0)
    monkeypatch.setattr(providers, "_get_json", answer)
    monkeypatch.setattr(tagger, "_load_acoustid_key", lambda: "key")
    monkeypatch.setattr(acoustid, "fingerprint_file", lambda path: (248, b"print"))
    match = {"status": "ok", "results": [{"score": 0.9, "recordings": [{"id": "rec-1"}]}]}
    monkeypatch.setattr(acoustid, "lookup", lambda *args, **kwargs: match)
    return server


def identify(*paths):
    answers = []
    worker = tagger._MBWorker(list(paths))
    worker.result.connect(lambda row, tags: answers.append(tags))
    worker.run()
    return answers


def test_both_clients_send_one_contact_and_share_one_limit(musicbrainz):
    identify("a.mp3", "b.mp3")
    providers.musicbrainz_search_recordings("Under Pressure")
    providers.musicbrainz_recording_details("rec-1")

    times, _urls, agents = zip(*musicbrainz.asked, strict=True)
    assert len(times) == 4
    assert all(later - earlier >= 1.0 for earlier, later in zip(times, times[1:], strict=False))
    assert set(agents) == {f"UniFile/{providers.__version__} (https://github.com/SysAdminDoc/UniFile)"}


def test_a_refused_request_counts_toward_the_limit(musicbrainz):
    musicbrainz.down = True
    providers.musicbrainz_recording_details("rec-1")
    musicbrainz.down = False
    providers.musicbrainz_recording_details("rec-1")

    (first, *_), (second, *_) = musicbrainz.asked
    assert second - first >= 1.0


def test_the_tagger_fills_every_field_and_keeps_both_artists(musicbrainz):
    [tags] = identify("song.mp3")

    assert tags["title"] == "Under Pressure"
    assert tags["artist"] == "Queen & David Bowie"
    assert (tags["album"], tags["year"]) == ("Hot Space", "1981")
    assert tags["error"] == ""


@pytest.mark.parametrize("problem, shown", [
    (acoustid.NoBackendError("fpcalc not found"), "Needs Chromaprint (fpcalc)"),
    (acoustid.WebServiceError("status: error"), "AcoustID lookup failed"),
    (acoustid.FingerprintGenerationError("audio could not be decoded"), "Couldn't read this file"),
])
def test_a_failed_lookup_says_what_went_wrong(musicbrainz, monkeypatch, problem, shown):
    def fail(path):
        raise problem

    monkeypatch.setattr(acoustid, "fingerprint_file", fail)
    [tags] = identify("song.mp3")
    assert tags["error"] == shown


def test_the_table_tells_a_failed_lookup_from_no_match(musicbrainz, qapp):
    musicbrainz.down = True
    window = tagger.MusicBrainzTaggerDialog(["one.mp3", "two.mp3", "three.mp3"])
    try:
        [failed] = identify("one.mp3")
        window._on_result(0, failed)
        window._on_result(1, {**failed, "title": "Under Pressure"})
        window._on_result(2, {**failed, "error": ""})
        shown = [window._table.item(row, tagger._COL_STATUS).text() for row in range(3)]
        assert shown == ["MusicBrainz didn't answer", "Found. MusicBrainz didn't answer", "No match"]
    finally:
        window.close()

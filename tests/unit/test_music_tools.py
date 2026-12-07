"""Milestone-2 tools: offline API contracts, no duplicate tools, safe local writes."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/code"))
from brainz import BrainzTools, tool_definitions as brainz_definitions
from execution import PolicyHalt
from music_tools import MusicTools, SPECS, tool_definitions
from tool_result import ToolFailure, bounded_result

ARTIST = "11111111-1111-4111-8111-111111111111"
R1 = "22222222-2222-4222-8222-222222222222"
R2 = "33333333-3333-4333-8333-333333333333"
PLAYLIST = "44444444-4444-4444-8444-444444444444"


class FakeBrainz:
    def __init__(self):
        self.reads, self.writes, self.lookups = [], [], []
        self.responses = {}
        self.records = {R1: {"mbid": R1, "title": "Fixture A", "artist_mbids": [ARTIST]},
                        R2: {"mbid": R2, "title": "Fixture B", "artist_mbids": [ARTIST]}}
        self.write_error = None

    def _get(self, service, path, params=None):
        assert service == "ListenBrainz"
        self.reads.append((path, params))
        return deepcopy(self.responses[path])

    def execute_tool(self, name, arguments):
        assert name == "musicbrainz_lookup_recording"
        self.lookups.append(arguments["mbid"])
        if arguments["mbid"] not in self.records:
            return {"ok": False, "error": "Missing", "error_category": "resource"}
        return {"ok": True, "data": deepcopy(self.records[arguments["mbid"]])}

    def listenbrainz_post(self, path, payload, params=None):
        self.writes.append((path, payload, params))
        if self.write_error:
            raise self.write_error
        return {"playlist_mbid": PLAYLIST, "status": "ok"}


@pytest.fixture
def tools(tmp_path, monkeypatch):
    monkeypatch.setenv("LISTENBRAINZ_USER", "fixture-user")
    brainz = FakeBrainz()
    tools = MusicTools(brainz, memory_path=tmp_path / "memory.sqlite3", user_id="fixture-user")
    yield tools, brainz
    tools.close()


def test_schemas_register_only_missing_capabilities():
    existing = {spec["name"] for spec in brainz_definitions()}
    new = [spec["name"] for spec in tool_definitions()]
    assert len(new) == len(set(new)) == 15
    assert not existing.intersection(new)
    assert "get_recent_listens" not in new  # Existing listenbrainz_recent_listens is reused.
    assert "search_recordings" not in new
    assert "lookup_artist" not in new
    for spec in tool_definitions() + brainz_definitions():
        assert "Do not use" in spec["description"]
        assert spec["parameters"]["additionalProperties"] is False
        assert all(field["type"] != "object" for field in spec["parameters"]["properties"].values())


def test_feedback_uses_existing_config_and_transport(tools):
    api, brainz = tools
    brainz.responses["feedback/user/fixture-user/get-feedback"] = {"feedback": [{"score": 1}], "total_count": 1}
    assert api.get_feedback()["feedback"] == [{"score": 1}]
    assert brainz.reads[-1][0] == "feedback/user/fixture-user/get-feedback"


def test_popularity_is_not_unranked_artist_search_and_verifies_credits(tools):
    api, brainz = tools
    brainz.responses[f"popularity/top-recordings-for-artist/{ARTIST}"] = [
        {"recording_mbid": R2, "total_listen_count": 20},
        {"recording_mbid": R1, "total_listen_count": 10},
    ]
    brainz.records[R2]["artist_mbids"] = ["wrong-artist"]
    result = api.get_top_recordings_for_artist(ARTIST)
    assert brainz.lookups == [R2, R1]
    assert [record["mbid"] for record in result["recordings"]] == [R1]
    assert result["recordings"][0]["total_listen_count"] == 10


def test_verification_reuses_lookup_and_reports_missing(tools):
    api, brainz = tools
    del brainz.records[R2]
    result = api.verify_recordings([R1, R2])
    assert not result["all_verified"]
    assert result["missing_mbids"] == [R2]
    assert api.verified_recordings == {R1}


def test_popularity_deduplicates_recordings_without_changing_rank(tools):
    api, brainz = tools
    brainz.responses[f"popularity/top-recordings-for-artist/{ARTIST}"] = [
        {"recording_mbid": R1}, {"recording_mbid": R1}, {"recording_mbid": R2}]
    result = api.get_top_recordings_for_artist(ARTIST, limit=2)
    assert [row["mbid"] for row in result["recordings"]] == [R1, R2]
    assert brainz.lookups == [R1, R2]


def test_transient_verification_is_not_reported_as_missing(tools, monkeypatch):
    api, brainz = tools
    monkeypatch.setattr(brainz, "execute_tool", lambda name, args:
                        {"ok": False, "error": "Disconnected", "error_category": "transient"})
    result = api.execute_tool("verify_recordings", {"recording_mbids": [R1]})
    assert not result["ok"]
    assert result["error_category"] == "transient"


def test_fresh_releases_date_and_user_modes(tools):
    api, brainz = tools
    release = {"release_name": "Fixture release", "artist_credit_name": "Fixture artist",
               "release_date": "2026-11-20", "release_mbid": R1}
    brainz.responses["explore/fresh-releases/"] = [release, release,
        {**release, "release_mbid": R2}, {**release, "release_mbid": PLAYLIST}]
    result = api.get_fresh_releases(scope="sitewide", release_date="2026-11-21", limit=2)
    assert result["returned"] == 2
    assert result["scope"] == "sitewide"
    assert [row["release_mbid"] for row in result["releases"]] == [R1, R2]
    assert result["truncated"]
    assert brainz.reads[-1][0] == "explore/fresh-releases/"
    assert brainz.reads[-1][1]["release_date"] == "2026-11-21"
    brainz.responses["user/fixture-user/fresh_releases"] = []
    assert api.get_fresh_releases(username="fixture-user")["releases"] == []
    assert api.get_fresh_releases()["scope"] == "personal"
    assert brainz.reads[-1][0] == "user/fixture-user/fresh_releases"
    before = len(brainz.reads)
    with pytest.raises(ValueError):
        api.get_fresh_releases(username="fixture-user", release_date="2026-11-21")
    with pytest.raises(ValueError):
        api.get_fresh_releases(release_date="2026-11-21")
    with pytest.raises(ValueError):
        api.get_fresh_releases(scope="sitewide", username="fixture-user")
    assert len(brainz.reads) == before


@pytest.mark.parametrize("mode", ["easy", "medium", "hard"])
def test_radio_generates_but_does_not_save(tools, mode):
    api, brainz = tools
    brainz.responses["explore/lb-radio"] = {"payload": {"jspf": {"playlist": {
        "title": "Fixture radio", "track": [{"title": "Fixture"}] * 4}}}}
    result = api.lb_radio("jazz", mode, limit=2)
    assert len(result["tracks"]) == 2
    assert not result["saved"]
    assert brainz.writes == []


@pytest.mark.parametrize("name,args", [
    ("lb_radio", {"prompt": "jazz", "mode": "impossible"}),
    ("set_feedback", {"recording_mbid": R1, "score": True}),
    ("set_feedback", {"recording_mbid": R1, "score": 9}),
    ("export_playlist", {"playlist_mbid": PLAYLIST, "service": "unknown"}),
    ("verify_recordings", {"recording_mbids": "not-an-array"}),
    ("get_feedback", {"count": 26}),
    ("create_playlist", {"title": "Fixture", "hidden_argument": "no"}),
    ("get_fresh_releases", {"days": 91}),
])
def test_malformed_inputs_rejected_without_network(tools, name, args):
    api, brainz = tools
    result = api.execute_tool(name, args)
    assert not result["ok"]
    assert result["error_category"] == "input"
    assert brainz.reads == brainz.writes == []


def test_find_playlists_filters_existing_metadata(tools):
    api, brainz = tools
    brainz.responses["user/fixture-user/playlists"] = {"playlists": [
        {"playlist": {"title": "Jazz fixture"}}, {"playlist": {"title": "Other fixture"}}]}
    assert api.find_playlists(query="Jazz")["returned"] == 1


def test_unverified_recordings_cannot_be_written(tools):
    api, brainz = tools
    result = api.execute_tool("create_playlist", {"title": "Fixture", "recording_mbids": [R1]})
    assert not result["ok"]
    assert result["error_category"] == "resource"
    assert brainz.writes == []


def test_only_musicbrainz_recording_evidence_authorizes_playlist_ids(tools):
    api, brainz = tools
    api.observe("musicbrainz_lookup_artist", {"ok": True, "data": {"mbid": ARTIST, "name": "Fixture"}})
    api.observe("lb_radio", {"ok": True, "data": {"recordings": [brainz.records[R1]]}})
    api.observe("musicbrainz_search_recordings", {"ok": False, "data": {"recordings": [brainz.records[R1]]}})
    assert not api.verified_recordings
    api.observe("musicbrainz_search_recordings", {"ok": True, "data": {
        "recordings": [brainz.records[R1], {"mbid": "not-a-uuid", "title": "Fixture"}]}})
    assert api.verified_recordings == {R1}
    api.create_playlist("Fixture", [R1])
    assert len(brainz.writes) == 1


def test_create_marks_playlist_and_reuses_successful_creation(tools):
    api, brainz = tools
    api.verify_recordings([R1])
    first = api.create_playlist("Fixture", [R1])
    second = api.create_playlist("Fixture", [R1])
    assert first["playlist_mbid"] == second["playlist_mbid"] == PLAYLIST
    assert second["reused"]
    assert len(brainz.writes) == 1
    assert brainz.writes[0][1]["playlist"]["title"] == "[Encore] Fixture"
    assert brainz.writes[0][1]["playlist"]["extension"][
        "https://musicbrainz.org/doc/jspf#playlist"]["public"] is False
    assert brainz.writes[0][1]["playlist"]["track"][0]["identifier"] == [
        f"https://musicbrainz.org/recording/{R1}"]


def test_uncertain_create_is_never_blindly_replayed(tools):
    api, brainz = tools
    brainz.write_error = ToolFailure("Uncertain outcome", "transient")
    assert not api.execute_tool("create_playlist", {"title": "Fixture"})["ok"]
    result = api.execute_tool("create_playlist", {"title": "Fixture"})
    assert not result["ok"]
    assert result["error_category"] == "resource"
    assert len(brainz.writes) == 1


def test_add_deduplicates_and_remove_resolves_current_indices(tools):
    api, brainz = tools
    api.verify_recordings([R1, R2])
    brainz.responses[f"playlist/{PLAYLIST}"] = {"playlist": {"track": [
        {"identifier": [f"https://musicbrainz.org/recording/{R1}"]}]}}
    assert api.add_playlist_items(PLAYLIST, [R1, R2])["added"] == [R2]
    brainz.responses[f"playlist/{PLAYLIST}"]["playlist"]["track"] *= 3
    assert api.remove_playlist_items(PLAYLIST, [R1])["removed"] == 3
    deletes = [payload for path, payload, _ in brainz.writes if path.endswith("item/delete")]
    assert [payload["index"] for payload in deletes] == [2, 1, 0]


@pytest.mark.parametrize("score", [-1, 0, 1])
def test_feedback_payload(tools, score):
    api, brainz = tools
    api.set_feedback(R1, score)
    assert brainz.writes[-1][:2] == ("feedback/recording-feedback", {"recording_mbid": R1, "score": score})


def test_export_service_and_visibility(tools):
    api, brainz = tools
    api.export_playlist(PLAYLIST, "apple_music")
    assert brainz.writes[-1] == (f"playlist/{PLAYLIST}/export/apple_music", {}, {"is_public": "false"})


def test_delete_requires_local_creation_ownership(tools):
    api, brainz = tools
    with pytest.raises(PolicyHalt):
        api.delete_playlist(PLAYLIST)
    assert brainz.writes == []
    api.create_playlist("Fixture")
    assert api.delete_playlist(PLAYLIST)["deleted"]
    assert brainz.writes[-1][0] == f"playlist/{PLAYLIST}/delete"


def test_local_memory_is_persistent_and_user_scoped(tools):
    api, brainz = tools
    api.save_entry("session", "Prefers acoustic jazz", "fixture-session")
    api.save_entry("knowledge", "Jazz glossary entry", "fixture-source")
    api.note_preference("genre", "jazz")
    api.note_preference("genre", "swing")
    assert len(api.search_past_sessions("jazz")["matches"]) == 1
    assert api.search_music_knowledge("jazz")["matches"][0]["source"] == "fixture-source"
    assert api.db.execute("SELECT value FROM preferences").fetchone()[0] == "swing"
    path = api.memory_path
    api.close()
    reopened = MusicTools(brainz, memory_path=path, user_id="fixture-user")
    assert reopened.search_past_sessions("jazz")["matches"]
    other = MusicTools(brainz, memory_path=path, user_id="other-user")
    assert other.search_past_sessions("jazz")["matches"] == []
    assert other.db.execute("SELECT * FROM preferences WHERE user_id=?", ("other-user",)).fetchall() == []
    reopened.close()
    other.close()


def test_large_results_are_structurally_bounded():
    result = bounded_result({"ok": True, "data": {"tracks": [
        {"title": "long " * 2000} for _ in range(100)]}})
    assert len(json.dumps(result)) <= 16000
    assert result["truncated"]
    assert "Request fewer" in result["message"]


def test_large_error_is_bounded_too():
    result = bounded_result({"ok": False, "error": "error " * 10000,
                             "data": ["large " * 10000] * 100})
    assert len(json.dumps(result)) <= 16000
    assert result["truncated"]
    assert not result["ok"]


def test_existing_artist_lookup_includes_relationships(monkeypatch):
    brainz = object.__new__(BrainzTools)

    def get(service, path, params):
        assert "artist-rels" in params["inc"]
        return {"id": ARTIST, "name": "Fixture", "relations": [{"type": "member of band"}]}

    monkeypatch.setattr(brainz, "_get", get)
    assert brainz.musicbrainz_lookup_artist(ARTIST)["relations"] == [{"type": "member of band"}]


def test_write_transport_sends_once_on_timeout(monkeypatch):
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "fixture@example.invalid")
    monkeypatch.setenv("LISTENBRAINZ_TOKEN", "fixture-token")
    requests = []

    def timeout(request):
        requests.append(request)
        raise httpx.ReadTimeout("fixture timeout")

    with BrainzTools() as brainz:
        brainz._lb.close()
        brainz._lb = httpx.Client(base_url="https://api.listenbrainz.org/1/",
                                  transport=httpx.MockTransport(timeout))
        with pytest.raises(ToolFailure, match="outcome is unknown"):
            brainz.listenbrainz_post("playlist/create", {"playlist": {"title": "Fixture"}})
    assert len(requests) == 1

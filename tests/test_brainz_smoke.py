
"""MusicBrainz / ListenBrainz smoke tests; live calls, plus one offline regression."""
import os
import sys
from pathlib import Path

import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=True)
sys.path.insert(0, str(ROOT / "src" / "code"))

from brainz import BrainzTools, tool_definitions  # noqa: E402

ARTIST_ID = "b7ffd2af-418f-4be2-bdd1-22f8b48613da"  # Sample valid-format MBID


def test_tool_schemas():
    definitions = tool_definitions()
    names = [item["name"] for item in definitions]
    assert len(names) == len(set(names)) == 14
    assert "listenbrainz_get_listen_count" in names
    assert "listenbrainz_get_playing_now" in names
    assert "musicbrainz_find_recordings" in names
    assert "musicbrainz_get_artist_recordings" in names


def test_artist_recordings_reject_title_hits_and_duplicate_songs(monkeypatch):
    tool = object.__new__(BrainzTools)
    artist_id = "11111111-1111-4111-8111-111111111111"
    other_id = "22222222-2222-4222-8222-222222222222"

    def row(mbid, title, credit):
        return {"id": mbid, "title": title, "artist-credit": [
            {"name": "Fixture performer", "artist": {"id": credit, "name": "Fixture performer"}}
        ]}

    rows = [row("wrong", "Benny Goodman", other_id), row("one", "Fixture tune A", artist_id),
            row("one", "Fixture tune A", artist_id), row("another-version", " fixture TUNE a ", artist_id),
            row("two", "Fixture tune B", artist_id)]

    def get(service, path, params):
        assert params["query"] == f"arid:{artist_id}"
        assert path == "recording"
        return {"count": len(rows), "recordings": rows}

    monkeypatch.setattr(tool, "_get", get)
    result = tool.musicbrainz_get_artist_recordings(artist_id, limit=5)
    assert result["returned"] == 2
    assert [row["mbid"] for row in result["recordings"]] == ["one", "two"]
    assert all(artist_id in row["artist_mbids"] for row in result["recordings"])
    assert result["warning"]


def test_artist_recordings_pages_past_irrelevant_hits(monkeypatch):
    tool = object.__new__(BrainzTools)
    artist_id = "11111111-1111-4111-8111-111111111111"
    offsets = []

    def get(service, path, params):
        offsets.append(params["offset"])
        if params["offset"] == 0:
            return {"count": 2, "recordings": [{"id": "wrong", "title": "Unrelated", "artist-credit": []}]}
        return {"count": 2, "recordings": [{"id": "right", "title": "Fixture tune",
            "artist-credit": [{"name": "Fixture performer", "artist": {"id": artist_id}}]}]}

    monkeypatch.setattr(tool, "_get", get)
    assert tool.musicbrainz_get_artist_recordings(artist_id, limit=1)["returned"] == 1
    assert offsets == [0, 1]


def test_artist_recordings_require_valid_artist_mbid():
    tool = object.__new__(BrainzTools)
    result = tool.execute_tool("musicbrainz_get_artist_recordings", {"artist_mbid": "Benny Goodman"})
    assert not result["ok"]
    assert result["error_category"] == "input"




def test_strict_search_filters_unrelated_results(monkeypatch):
    """Reject wrong titles and wrong recording artists."""

    tool = object.__new__(BrainzTools)

    django_id = "650bf385-6f6d-4992-a3b9-779d144920a4"

    bad_title = {
        "id": "a",
        "title": "Swing 42",
        "artist-credit": [
            {
                "name": "Django Reinhardt",
                "artist": {
                    "id": django_id,
                    "name": "Django Reinhardt",
                },
            }
        ],
    }

    bad_artist = {
        "id": "b",
        "title": "Minor Swing",
        "artist-credit": [
            {
                "name": "Another Artist",
                "artist": {
                    "id": "wrong-id",
                    "name": "Another Artist",
                },
            }
        ],
    }

    correct = {
        "id": "c",
        "title": "Minor Swing",
        "artist-credit": [
            {
                "name": "Django Reinhardt",
                "artist": {
                    "id": django_id,
                    "name": "Django Reinhardt",
                },
            }
        ],
    }

    def fake_get(service, path, params):
        assert service == "MusicBrainz"
        assert path == "recording"
        assert 'recording:"Minor Swing"' in params["query"]
        assert 'artistname:"Django Reinhardt"' in params["query"]

        return {
            "count": 3,
            "recordings": [
                bad_title,
                bad_artist,
                correct,
            ],
        }

    monkeypatch.setattr(tool, "_get", fake_get)

    result = tool.musicbrainz_find_recordings(
        title="Minor Swing",
        artist="Django Reinhardt",
        limit=5,
    )

    assert result["returned"] == 1
    assert len(result["recordings"]) == 1
    assert result["recordings"][0]["mbid"] == "c"
    assert result["artist"]["mbid"] == django_id
    assert result["warning"] is not None

@pytest.mark.skipif(
    os.getenv("RUN_MUSICBRAINZ_LIVE") != "1"
    or not os.getenv("MUSICBRAINZ_CONTACT"),
    reason=(
        "Set RUN_MUSICBRAINZ_LIVE=1 and MUSICBRAINZ_CONTACT "
        "for live API tests"
    ),
)
def test_musicbrainz_exact_recording_live():
    with BrainzTools() as brainz:
        result = brainz.execute_tool("musicbrainz_find_recordings", {
            "title": "Minor Swing", "artist": "Django Reinhardt", "limit": 5,
        })
    assert result["ok"], result
    data = result["data"]
    assert data["recordings"], data
    assert 1 <= data["returned"] <= 5
    assert len({r["mbid"] for r in data["recordings"]}) == data["returned"]
    assert all(r["title"].casefold() == "minor swing" for r in data["recordings"])
    print("\nVerified recordings:")
    for r in data["recordings"]:
        print(r["title"], "|", r["artist"], "|", r["mbid"])


@pytest.mark.skipif(
    os.getenv("RUN_MUSICBRAINZ_LIVE") != "1"
    or not os.getenv("MUSICBRAINZ_CONTACT"),
    reason=(
        "Set RUN_MUSICBRAINZ_LIVE=1 and MUSICBRAINZ_CONTACT "
        "for live API tests"
    ),
)
def test_musicbrainz_artist_search():
    with BrainzTools() as brainz:
        result = brainz.execute_tool("musicbrainz_search_artists", {
            "query": "Django Reinhardt", "limit": 3,
        })
    assert result["ok"], result
    assert any("Reinhardt" in artist["name"] for artist in result["data"]["artists"])


@pytest.mark.skipif(
    os.getenv("RUN_LISTENBRAINZ_LIVE") != "1"
    or not os.getenv("MUSICBRAINZ_CONTACT"),
    reason=(
        "Set RUN_LISTENBRAINZ_LIVE=1 and MUSICBRAINZ_CONTACT "
        "for live API tests"
    ),
)
def test_listenbrainz_sitewide_statistics():
    with BrainzTools() as brainz:
        result = brainz.execute_tool("listenbrainz_sitewide_top_artists", {"count": 3})
    assert result["ok"], result
    assert isinstance(result["data"]["artists"], list)


@pytest.mark.skipif(
    os.getenv("RUN_LISTENBRAINZ_LIVE") != "1"
    or not os.getenv("LISTENBRAINZ_USER")
    or not os.getenv("MUSICBRAINZ_CONTACT"),
    reason=(
        "Set RUN_LISTENBRAINZ_LIVE=1, LISTENBRAINZ_USER, and "
        "MUSICBRAINZ_CONTACT for live API tests"
    ),
)
def test_listenbrainz_recent_listens():
    with BrainzTools() as brainz:
        result = brainz.execute_tool("listenbrainz_recent_listens", {
            "username": os.environ["LISTENBRAINZ_USER"], "count": 3,
        })
    assert result["ok"], result
    assert isinstance(result["data"]["listens"], list)


@pytest.mark.skipif(
    os.getenv("RUN_LISTENBRAINZ_LIVE") != "1"
    or not os.getenv("LISTENBRAINZ_TOKEN")
    or not os.getenv("MUSICBRAINZ_CONTACT"),
    reason=(
        "Set RUN_LISTENBRAINZ_LIVE=1, LISTENBRAINZ_TOKEN, and "
        "MUSICBRAINZ_CONTACT for live API tests"
    ),
)
def test_listenbrainz_token():
    with BrainzTools() as brainz:
        result = brainz.validate_listenbrainz_token()
    assert result["valid"] is True

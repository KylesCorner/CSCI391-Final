"""Readable public catalog traces without configured credentials or private listens."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/code"))
from tracing import Trace, sanitized_arguments, result_summary


def test_public_catalog_arguments_readable_but_credentials_scrubbed(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-private-key-value")
    result = sanitized_arguments({
        "query": "Benny Goodman", "artist": "Benny Goodman", "artist_mbid": "fixture-id",
        "limit": 5, "token": "not an allowed argument",
    }, tool="musicbrainz_get_artist_recordings")
    assert result == {"query": "Benny Goodman", "artist": "Benny Goodman",
                      "artist_mbid": "fixture-id", "limit": 5}
    assert sanitized_arguments({"query": "test-private-key-value"},
        tool="musicbrainz_search_artists")["query"] == "[redacted]"


def test_private_listening_arguments_and_results_are_not_logged():
    assert sanitized_arguments({"username": "private-person", "query": "private query"},
                               tool="listenbrainz_recent_listens") == {"query": "[redacted]"}
    result = result_summary("listenbrainz_recent_listens", {
        "ok": True, "data": {"username": "private-person", "listens": [{"title": "private song"}]},
    })
    assert result == {"ok": True}


def test_trace_contains_public_results_and_error_explanation(tmp_path, monkeypatch):
    monkeypatch.setenv("LISTENBRAINZ_TOKEN", "test-private-token-value")
    trace = Trace(tmp_path)
    summary = result_summary("musicbrainz_search_recordings", {
        "ok": True, "data": {"recordings": [
            {"mbid": str(i), "title": "Benny Goodman", "artist": "Not the requested performer",
             "artist_mbids": ["wrong"]} for i in range(8)]},
    })
    trace.emit("tool_call", result_summary=summary, authorization="unconfigured-secret",
               error="Invalid request containing test-private-token-value")
    text = trace.path.read_text()
    assert "test-private-token-value" not in text
    assert "unconfigured-secret" not in text
    event = json.loads(text)
    assert event["result_summary"]["recordings_count"] == 8
    assert len(event["result_summary"]["recordings_preview"]) == 5
    assert event["result_summary"]["recordings_preview"][0]["artist"] == "Not the requested performer"
    assert "Invalid request" in event["error"]

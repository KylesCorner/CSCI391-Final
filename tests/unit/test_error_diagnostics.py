"""Offline fault injection: precise, private diagnostics across adapter boundaries."""
import json
from pathlib import Path
import sys

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/code"))
from brainz import BrainzTools
from execution import LoopContext, RunStatus
from llm import LLM
from music_tools import MusicTools
from react_loop import ReActLoop
from tool_registry import ToolMetadata, ToolRegistry
from tool_result import ToolFailure, bounded_result, failure, request_failure
from tracing import Trace, result_summary

PRIVATE = "https://example.invalid/user/private-person?token=unconfigured-secret"


@pytest.fixture
def brainz(monkeypatch):
    monkeypatch.setenv("MUSICBRAINZ_CONTACT", "fixture@example.invalid")
    monkeypatch.setenv("LISTENBRAINZ_TOKEN", "fixture-configured-secret")
    monkeypatch.setattr(BrainzTools, "_throttle_musicbrainz", staticmethod(lambda: None))
    monkeypatch.setattr("brainz.time.sleep", lambda seconds: None)
    with BrainzTools(timeout=2.5) as client:
        yield client


def transport(client, handler):
    client._lb.close()
    client._mb.close()
    client._lb = httpx.Client(base_url="https://example.invalid/", timeout=2.5,
                             transport=httpx.MockTransport(handler))
    client._mb = httpx.Client(base_url="https://example.invalid/", timeout=2.5,
                             transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("kind,phase", [
    (httpx.ConnectTimeout, "connect"), (httpx.ReadTimeout, "read"),
    (httpx.WriteTimeout, "write"), (httpx.PoolTimeout, "pool"),
])
def test_read_timeout_details_preserve_phase_without_exposing_exception(brainz, kind, phase):
    calls = []

    def timeout(request):
        calls.append(request)
        raise kind(PRIVATE, request=request)

    transport(brainz, timeout)
    result = brainz.execute_tool("listenbrainz_recent_listens", {"username": "private-person"})
    assert result["error_category"] == "transient"
    assert result["error_details"] == {"service": "ListenBrainz", "operation": "read",
        "exception_type": kind.__name__, "timeout_phase": phase, "timeout_seconds": 2.5, "attempt": 3,
        "endpoint": "lb_listens"}
    assert "timed out" in result["error"]
    assert "does not establish a service outage" in result["error"]
    assert "private-person" not in json.dumps(result)
    assert "unconfigured-secret" not in json.dumps(result)
    assert len(calls) == 3  # Bounded retry policy applies to GET, regardless of timeout phase.


@pytest.mark.parametrize("kind", [httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError])
def test_network_failure_identifies_exception_not_cause(brainz, kind):
    def fail(request):
        raise kind(PRIVATE, request=request)

    transport(brainz, fail)
    result = brainz.execute_tool("musicbrainz_search_artists", {"query": "Fixture"})
    assert result["error_category"] == "transient"
    assert result["error_details"]["service"] == "MusicBrainz"
    assert result["error_details"]["exception_type"] == kind.__name__
    assert "timeout_phase" not in result["error_details"]
    assert PRIVATE not in json.dumps(result)


@pytest.mark.parametrize("status,category,attempts", [
    (400, "input", 1), (401, "fatal", 1), (403, "fatal", 1),
    (404, "resource", 1), (408, "transient", 3), (429, "transient", 3),
    (500, "transient", 3), (503, "transient", 3),
])
def test_http_status_details_and_existing_retry_count(brainz, status, category, attempts):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, text=PRIVATE)

    transport(brainz, respond)
    result = brainz.execute_tool("musicbrainz_search_artists", {"query": "Fixture"})
    assert result["error_category"] == category
    assert result["error_details"]["status_code"] == status
    assert result["error_details"]["attempt"] == len(calls) == attempts
    assert PRIVATE not in json.dumps(result)


def test_existing_and_new_tools_have_same_timeout_contract_through_registry(brainz, tmp_path):
    def fail(request):
        raise httpx.ReadTimeout(PRIVATE, request=request)

    transport(brainz, fail)
    music = MusicTools(brainz, memory_path=tmp_path / "memory.sqlite3", user_id="fixture")
    registry = ToolRegistry()
    old = {"name": "listenbrainz_recent_listens", "parameters": {"type": "object"}}
    new = {"name": "find_playlists", "parameters": {"type": "object"}}
    registry.register_group([old], brainz.execute_tool, metadata=ToolMetadata(source="ListenBrainz"))
    registry.register_group([new], music.execute_tool, metadata=ToolMetadata(source="ListenBrainz"))
    try:
        first = registry.execute_tool(old["name"], {"username": "private-person"})
        second = registry.execute_tool(new["name"], {"username": "private-person", "query": "jazz"})
        assert first["error_category"] == second["error_category"] == "transient"
        expected = {"service": "ListenBrainz", "operation": "read",
                    "exception_type": "ReadTimeout", "timeout_phase": "read",
                    "timeout_seconds": 2.5, "attempt": 3}
        assert first["error_details"] == {**expected, "endpoint": "lb_listens"}
        assert second["error_details"] == {**expected, "endpoint": "lb_user_other"}
        for result in (first, second):
            assert "private-person" not in json.dumps(result)
            assert "unconfigured-secret" not in json.dumps(result)
    finally:
        music.close()


def test_batch_verification_preserves_original_service_details(brainz, tmp_path):
    def fail(request):
        raise httpx.ReadTimeout(PRIVATE, request=request)

    transport(brainz, fail)
    music = MusicTools(brainz, memory_path=tmp_path / "memory.sqlite3", user_id="fixture")
    try:
        result = music.execute_tool("verify_recordings", {
            "recording_mbids": ["11111111-1111-4111-8111-111111111111"]})
        assert result["error_category"] == "transient"
        assert result["error_details"]["service"] == "MusicBrainz"
        assert result["error_details"]["exception_type"] == "ReadTimeout"
        assert "missing_mbids" not in result.get("data", {})
    finally:
        music.close()


@pytest.mark.parametrize("status,uncertain", [(400, False), (401, False), (503, True)])
def test_write_http_error_has_status_and_outcome_without_retries(brainz, status, uncertain):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, text=PRIVATE)

    transport(brainz, respond)
    with pytest.raises(ToolFailure) as caught:
        brainz.listenbrainz_post("playlist/create", {})
    assert caught.value.details["status_code"] == status
    assert caught.value.details["outcome_unknown"] is uncertain
    assert len(calls) == 1
    assert PRIVATE not in str(caught.value)


def test_write_timeout_is_uncertain_and_sent_once(brainz):
    calls = []

    def fail(request):
        calls.append(request)
        raise httpx.ReadTimeout(PRIVATE, request=request)

    transport(brainz, fail)
    with pytest.raises(ToolFailure) as caught:
        brainz.listenbrainz_post("playlist/create", {"playlist": {"title": "Fixture"}})
    result = failure("create_playlist", caught.value)
    assert len(calls) == 1
    assert result["error_details"]["timeout_seconds"] == 15
    assert result["error_details"]["outcome_unknown"] is True
    assert "inspect remote state" in result["error"]
    assert PRIVATE not in json.dumps(result)


def test_invalid_json_is_not_reported_as_bad_user_input(brainz):
    transport(brainz, lambda request: httpx.Response(200, text=PRIVATE))
    result = brainz.execute_tool("musicbrainz_search_artists", {"query": "Fixture"})
    assert result["error_category"] == "fatal"
    assert "invalid response" in result["error"]
    assert PRIVATE not in json.dumps(result)


def test_ollama_transport_timeout_is_named_and_has_configured_limit(monkeypatch):
    real_client = httpx.Client

    def fail(request):
        raise httpx.ReadTimeout(PRIVATE, request=request)

    monkeypatch.setattr("llm.httpx.Client", lambda **kwargs:
        real_client(transport=httpx.MockTransport(fail), **kwargs))
    with pytest.raises(ToolFailure) as caught:
        LLM("ollama").chat([{"role": "user", "content": "Fixture"}])
    error = caught.value
    assert error.details["service"] == "Ollama"
    assert error.details["operation"] == "generate"
    assert error.details["timeout_seconds"] == 120
    assert error.category == "transient"
    assert PRIVATE not in str(error)


def test_ollama_malformed_response_never_echoes_model_payload(monkeypatch):
    real_client = httpx.Client
    monkeypatch.setattr("llm.httpx.Client", lambda **kwargs:
        real_client(transport=httpx.MockTransport(lambda request:
            httpx.Response(200, json={"private": PRIVATE})), **kwargs))
    with pytest.raises(ToolFailure) as caught:
        LLM("ollama").chat([])
    assert caught.value.category == "fatal"
    assert "invalid response" in str(caught.value)
    assert PRIVATE not in str(caught.value)


def test_model_timeout_trace_distinguishes_successful_catalog_read(tmp_path):
    trace = Trace(tmp_path)
    messages = [{"role": "user", "content": "Find fixture artist"}]
    calls = []

    def chat(history, *, tools):
        calls.append(True)
        if len(calls) == 1:
            return {"message": {"tool_calls": [{"function": {"name": "lookup", "arguments": {}}}]}}
        raise request_failure("Ollama", "generate", httpx.ReadTimeout(PRIVATE), timeout_seconds=120)

    result = ReActLoop().run(LoopContext(messages=messages,
        tools=[{"name": "lookup"}], chat=chat, trace=trace,
        execute_tool=lambda name, args: {"ok": True, "data": {"name": "Fixture artist"}}))
    assert result.status == RunStatus.STUCK
    assert "Ollama generate timed out" in result.answer
    assert "Earlier successful tool results" in result.answer
    assert result.tool_log[0]["result"]["ok"]
    events = [json.loads(line) for line in trace.path.read_text().splitlines()]
    error = next(event for event in events if event["event"] == "llm_call" and event["status"] == "error")
    assert error["error_category"] == "transient"
    assert error["error_details"]["exception_type"] == "ReadTimeout"
    assert error["error_details"]["service"] == "Ollama"
    assert PRIVATE not in trace.path.read_text()
    assert len(calls) == 2  # No silent generation retry.


def test_details_survive_truncation_and_trace_filtering():
    error = failure("find_playlists", request_failure("ListenBrainz", "read",
        httpx.ReadTimeout(PRIVATE), timeout_seconds=20))
    error["data"] = ["large" * 10000] * 100
    error["error_details"]["url"] = PRIVATE
    bounded = bounded_result(error)
    assert bounded["truncated"]
    assert bounded["error_details"]["timeout_phase"] == "read"
    assert bounded["error_category"] == "transient"
    assert "url" not in bounded["error_details"]
    summary = result_summary("find_playlists", error)
    assert summary["error_details"]["service"] == "ListenBrainz"
    assert PRIVATE not in json.dumps(summary)


def test_unexpected_exception_is_fatal_and_does_not_echo_private_message():
    result = failure("fixture", RuntimeError(PRIVATE))
    assert result["error_category"] == "fatal"
    assert "RuntimeError" in result["error"]
    assert PRIVATE not in json.dumps(result)


def test_agent_prompt_limits_service_status_claims_to_evidence():
    from agent import SYSTEM_PROMPT
    assert "NOT proof of an outage" in SYSTEM_PROMPT
    assert "cause/service status is unknown" in SYSTEM_PROMPT
    assert "do not blindly retry" in SYSTEM_PROMPT

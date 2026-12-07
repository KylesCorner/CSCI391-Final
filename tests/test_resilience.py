"""Deterministic HTTP and executor recovery tests. No live service access."""
import json
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
import sys

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "code"))

from artist_fallback import ArtistFallbackGuard, artist_only_name
from brainz import BrainzTools
from cli import build_parser, resolve_features
from execution import LoopContext, PolicyHalt, RunStatus
from fault_injection import FaultController, READ_FAULTS
from provider_retry import RetryCooldown, RetryPolicy, read_json, retry_after_seconds
from react_loop import ReActLoop
from runtime_modes import (ARTIST, ARTIST_ID, TITLE, RECORD, RECORDING_ID, CATALOG_PROMPT,
                           FixtureBrainz, ScriptedFixtureModel, _call)
from tool_result import ToolFailure, failure

OTHER_ID = "33333333-3333-4333-8333-333333333333"


class Events:
    def __init__(self):
        self.events = []

    def emit(self, event, **fields):
        self.events.append({"event": event, **fields})


def read_case(responses, **kwargs):
    calls, delays, trace = [], [], Events()
    responses = iter(responses)

    def handle(request):
        calls.append(request)
        item = next(responses)
        if isinstance(item, Exception):
            raise item
        return item

    with httpx.Client(transport=httpx.MockTransport(handle), trust_env=False) as client:
        try:
            data = read_json(lambda: client.get("https://fixture.invalid/read?private=secret"),
                             provider="MusicBrainz", trace=trace, sleep=delays.append,
                             random_uniform=lambda a, b: 0, **kwargs)
            return data, calls, delays, trace.events
        except ToolFailure as exc:
            return exc, calls, delays, trace.events


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_transient_status_recovered(status):
    data, calls, delays, events = read_case([httpx.Response(status), httpx.Response(200, json={"ok": 1})])
    assert data == {"ok": 1}
    assert len(calls) == 2 and delays == [1.0]
    assert any(e.get("outcome") == "recovered" for e in events)
    assert "secret" not in json.dumps(events)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_permanent_status_is_not_retried(status):
    error, calls, delays, events = read_case([httpx.Response(status)])
    assert isinstance(error, ToolFailure) and error.details["status_code"] == status
    assert len(calls) == 1 and not delays
    assert events[-1]["outcome"] == "not_retryable"


@pytest.mark.parametrize("error_type", [httpx.ConnectTimeout, httpx.ReadTimeout, httpx.ConnectError, httpx.RemoteProtocolError])
def test_transport_recovery(error_type):
    data, calls, delays, _ = read_case([error_type("private transport information"), httpx.Response(200, json=[])])
    assert data == [] and len(calls) == 2 and delays == [1.0]


def test_retry_after_and_cumulative_budget():
    data, calls, delays, _ = read_case([httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={})])
    assert data == {} and len(calls) == 2 and delays == [2.0]
    error, calls, delays, events = read_case([httpx.Response(429, headers={"Retry-After": "60"})])
    assert isinstance(error, ToolFailure) and len(calls) == 1 and not delays
    assert events[-1]["outcome"] == "wait_budget_exceeded"
    error, calls, delays, _ = read_case([httpx.Response(503)] * 3, policy=RetryPolicy(max_wait_s=2))
    assert isinstance(error, ToolFailure) and len(calls) == 2 and delays == [1.0]


def test_retry_after_http_date():
    epoch = 1796600000
    date = format_datetime(datetime.fromtimestamp(epoch + 5, timezone.utc), usegmt=True)
    assert retry_after_seconds(date, lambda: epoch) == 5
    assert retry_after_seconds("nonsense", lambda: epoch) is None
    assert retry_after_seconds("nan", lambda: epoch) is None
    assert retry_after_seconds("-3", lambda: epoch) is None


def test_unslept_retry_after_blocks_next_logical_read():
    t = [0.0]
    cooldown = RetryCooldown(clock=lambda: t[0])
    error, calls, delays, _ = read_case([httpx.Response(429, headers={"Retry-After": "60"})], cooldown=cooldown)
    assert isinstance(error, ToolFailure) and len(calls) == 1 and not delays
    error, calls, _, events = read_case([], cooldown=cooldown)
    assert isinstance(error, ToolFailure) and len(calls) == 0
    assert events[-1]["outcome"] == "cooldown"
    t[0] = 60
    data, calls, _, _ = read_case([httpx.Response(200, json={})], cooldown=cooldown)
    assert data == {} and len(calls) == 1


def test_retry_exhaustion_and_disable():
    error, calls, delays, events = read_case([httpx.Response(503)] * 3)
    assert isinstance(error, ToolFailure) and error.details["attempt"] == 3
    assert len(calls) == 3 and delays == [1.0, 2.0]
    assert events[-1]["outcome"] == "exhausted"
    error, calls, delays, _ = read_case([httpx.Response(503)], policy=RetryPolicy(max_attempts=1))
    assert isinstance(error, ToolFailure) and len(calls) == 1 and not delays


@pytest.mark.parametrize("response", [httpx.Response(200, content=b"not json"), httpx.Response(200, json="bad shape")])
def test_invalid_response_not_retried(response):
    error, calls, delays, _ = read_case([response], expected_type=dict)
    assert isinstance(error, ToolFailure) and error.category == "fatal"
    assert len(calls) == 1 and not delays


def raw_record(mbid, artist_id, title):
    return {"id": mbid, "title": title, "artist-credit": [{"name": ARTIST, "artist": {"id": artist_id}}]}


def make_brainz(handler, monkeypatch, *, policy=None):
    client = object.__new__(BrainzTools)
    client._mb = httpx.Client(base_url="https://fixture.invalid/", transport=httpx.MockTransport(handler), trust_env=False)
    client._lb = httpx.Client(base_url="https://fixture.invalid/", transport=httpx.MockTransport(handler), trust_env=False)
    client.retry_trace = Events()
    client.retry_policy = policy or RetryPolicy()
    client.retry_cooldown = RetryCooldown()
    throttles = []
    monkeypatch.setattr(client, "_throttle_musicbrainz", lambda: throttles.append(1))
    monkeypatch.setattr("provider_retry.time.sleep", lambda _: None)
    return client, throttles


def test_actual_artist_provider_fallback_retains_credit(monkeypatch):
    queries = []

    def handler(request):
        queries.append(dict(request.url.params))
        if "query" in request.url.params:
            return httpx.Response(503)
        assert request.url.params["artist"] == ARTIST_ID
        return httpx.Response(200, json={"recording-count": 3, "recordings": [
            raw_record(OTHER_ID, OTHER_ID, ARTIST), raw_record(RECORDING_ID, ARTIST_ID, TITLE),
            raw_record("44444444-4444-4444-8444-444444444444", ARTIST_ID, TITLE)]})

    client, throttles = make_brainz(handler, monkeypatch)
    with client:
        result = client.musicbrainz_get_artist_recordings(ARTIST_ID, limit=5)
    assert len(queries) == len(throttles) == 4
    assert all(q["query"] == f"arid:{ARTIST_ID}" for q in queries[:3])
    assert result["retrieval"] == "artist_mbid_browse_fallback"
    assert [r["mbid"] for r in result["recordings"]] == [RECORDING_ID]
    assert any(e.get("strategy") == "artist_mbid_browse" for e in client.retry_trace.events)


@pytest.mark.parametrize("status,header,attempts,policy", [
    (429, {}, 3, RetryPolicy()), (503, {"Retry-After": "60"}, 1, RetryPolicy()),
    (503, {}, 1, RetryPolicy(max_attempts=1)), (401, {}, 1, RetryPolicy()),
])
def test_artist_browse_does_not_bypass_rate_limits_or_ablation(monkeypatch, status, header, attempts, policy):
    calls = []

    def handler(request):
        calls.append(request)
        assert "artist" not in request.url.params
        return httpx.Response(status, headers=header)

    client, _ = make_brainz(handler, monkeypatch, policy=policy)
    with client, pytest.raises(ToolFailure):
        client.musicbrainz_get_artist_recordings(ARTIST_ID, 5)
    assert len(calls) == attempts


def test_actual_write_transport_one_attempt(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.method)
        raise httpx.ReadTimeout("synthetic write timeout", request=request)

    monkeypatch.setenv("LISTENBRAINZ_TOKEN", "synthetic-test-token")
    client, _ = make_brainz(handler, monkeypatch)
    with client, pytest.raises(ToolFailure) as error:
        client.listenbrainz_post("playlist/create", {})
    assert calls == ["POST"] and error.value.details["outcome_unknown"] is True


def final(**overrides):
    args = {"status": "answered", "answer": "Verified answer", "confidence": "high", "sources": []}
    args.update(overrides)
    return args


def loop(responses, execute=None, *, tools=(), max_steps=12, max_tool_calls=16):
    trace = Events()
    responses = iter(responses)
    result = ReActLoop().run(LoopContext(messages=[{"role": "user", "content": "test"}],
        tools=[{"name": name, "parameters": {"type": "object"}} for name in tools],
        chat=lambda *_a, **_kw: next(responses), execute_tool=execute or (lambda *_: pytest.fail("unexpected tool")),
        trace=trace, max_steps=max_steps, max_tool_calls=max_tool_calls))
    return result, trace.events


def test_missing_final_status_repaired_without_extra_inference():
    args = final(); args.pop("status")
    result, events = loop([_call("final_answer", args)])
    assert result.status == RunStatus.ANSWERED and result.confidence == "high" and result.steps == 1
    assert any(e.get("method") == "missing_status_default" for e in events)


def test_corrected_final_schema_not_sticky_but_errors_remain_logged():
    result, events = loop([_call("final_answer", final(sources="bad")), _call("final_answer", final())])
    assert result.status == RunStatus.ANSWERED and result.confidence == "high" and result.steps == 2
    assert not result.tool_log[0]["result"]["ok"]
    assert any(e.get("method") == "corrected_call" for e in events)


def test_unrecovered_final_schema_plain_text_stays_low():
    result, _ = loop([_call("final_answer", final(sources="bad")), {"message": {"content": "fallback"}}])
    assert result.status == RunStatus.LOW_CONFIDENCE


def test_missing_status_does_not_erase_provider_error():
    args = final(); args.pop("status")
    result, _ = loop([_call("read", {}), _call("final_answer", args)],
                     lambda name, _: {"ok": False, "tool": name, "error": "provider failure", "error_category": "transient"},
                     tools=["read"])
    assert result.status == RunStatus.LOW_CONFIDENCE


def test_missing_status_preserves_explicit_low_confidence():
    args = final(confidence="low"); args.pop("status")
    result, _ = loop([_call("final_answer", args)])
    assert result.status == RunStatus.LOW_CONFIDENCE


def test_unknown_write_ends_turn_without_replay_or_following_batch_call():
    attempts = []
    def execute(name, _):
        attempts.append(name)
        return {"ok": False, "tool": name, "error": "unknown", "error_category": "transient",
                "error_details": {"outcome_unknown": True, "operation": "write"}}
    calls = [_call("write", {})["message"]["tool_calls"][0], _call("write", {})["message"]["tool_calls"][0]]
    result, events = loop([{"message": {"tool_calls": calls}}], execute, tools=["write"])
    assert attempts == ["write"] and result.steps == 1 and result.status == RunStatus.LOW_CONFIDENCE
    assert "unknown" in result.answer and any(e["event"] == "write_outcome_unknown" for e in events)


def test_policy_and_budget_status_preserved():
    def stop(*_): raise PolicyHalt()
    result, _ = loop([_call("write", {})], stop, tools=["write"])
    assert result.status == RunStatus.POLICY_HALT
    result, _ = loop([_call("read", {})], lambda name, _: {"ok": True, "tool": name, "data": {}}, tools=["read"], max_tool_calls=1)
    assert result.status == RunStatus.BUDGET_EXCEEDED


def make_guard():
    guard = ArtistFallbackGuard(f"Find five recordings by {ARTIST} with their verified recording MBIDs.", Events())
    guard.observe("musicbrainz_search_artists", {"query": ARTIST}, {"ok": True, "data": {"artists": [{"name": ARTIST, "mbid": ARTIST_ID}]}})
    guard.observe("musicbrainz_get_artist_recordings", {"artist_mbid": ARTIST_ID}, {"ok": False})
    return guard


def test_failed_artist_catalog_blocks_unscoped_title_fallback():
    guard = make_guard()
    assert guard.no_safe_results
    assert guard.before("musicbrainz_search_recordings", {"query": ARTIST})["ok"] is False
    assert guard.before("musicbrainz_get_artist_recordings", {"artist_mbid": ARTIST_ID})["ok"] is False
    assert guard.before("musicbrainz_find_recordings", {"artist": "Other"})["ok"] is False
    assert guard.before("verify_recordings", {"recording_mbids": [OTHER_ID]})["ok"] is False


def test_guard_accepts_matching_alternate_and_rejects_wrong_credit():
    guard = make_guard()
    assert guard.before("get_top_recordings_for_artist", {"artist_mbid": ARTIST_ID}) is None
    result = guard.observe("get_top_recordings_for_artist", {}, {"ok": True, "data": {"recordings": [RECORD, {**RECORD, "mbid": OTHER_ID, "artist_mbids": [OTHER_ID]}]}})
    assert not result["ok"] and guard.no_safe_results
    result = guard.observe("get_top_recordings_for_artist", {}, {"ok": True, "data": {"recordings": [RECORD]}})
    assert result["ok"] and not guard.no_safe_results
    assert guard.before("verify_recordings", {"recording_mbids": [RECORDING_ID]}) is None


def test_artist_parser_excludes_exact_title_and_recall():
    assert artist_only_name(CATALOG_PROMPT) is None
    assert artist_only_name("What was my first recording by Benny Goodman?") is None
    assert artist_only_name("Find five unique recordings by Artie Shaw.") == "Artie Shaw"


@pytest.mark.parametrize("fault,success,attempts", [
    ("http-429", True, 2), ("http-503", True, 2), ("timeout", True, 2),
    ("malformed-response", False, 1), ("provider-unavailable", False, 3),
])
def test_fixture_faults_use_real_read_policy(fault, success, attempts):
    controller = FaultController(fault, trace=Events())
    brainz = FixtureBrainz(controller)
    result = brainz.execute_tool("musicbrainz_find_recordings", {"title": TITLE, "artist": ARTIST, "limit": 1})
    assert controller.triggered and result["ok"] is success and controller.attempts == attempts
    assert any(e["event"] == "fault_injected" for e in controller.trace.events)
    if success:
        assert result["data"]["recordings"][0]["mbid"] == RECORDING_ID


def test_fixture_fault_ablation_and_schema_injection():
    controller = FaultController("http-429", retries=False)
    result = FixtureBrainz(controller).execute_tool("musicbrainz_find_recordings", {"title": TITLE, "artist": ARTIST})
    assert not result["ok"] and controller.attempts == 1 and not controller.delays
    controller = FaultController("invalid-tool-arguments", trace=Events())
    response = controller.apply_model(_call("final_answer", final()))
    result, events = loop([response])
    assert controller.triggered and result.status == RunStatus.ANSWERED


def test_cli_fault_is_offline_scripted_only():
    parser = build_parser()
    for argv in (["--fault", "http-429"], ["--mode", "offline", "--offline-model", "ollama", "--fault", "http-429"]):
        with pytest.raises(SystemExit): resolve_features(parser, parser.parse_args(argv), {})
    args = resolve_features(parser, parser.parse_args(["--mode", "offline", "--fault", "http-429", "--disable", "retries"]), {})
    assert not args.retries and args.fault == "http-429"


@pytest.mark.parametrize("fault,expected", [("http-429", RunStatus.ANSWERED), ("http-503", RunStatus.ANSWERED),
    ("timeout", RunStatus.ANSWERED), ("malformed-response", RunStatus.LOW_CONFIDENCE),
    ("provider-unavailable", RunStatus.LOW_CONFIDENCE), ("invalid-tool-arguments", RunStatus.ANSWERED)])
def test_real_offline_agent_faults(fault, expected, monkeypatch, tmp_path):
    if not (ROOT / "src" / "code" / "tool_registry.py").exists():
        pytest.skip("Requires complete Encore checkout")
    from agent import EncoreAgent
    from runtime_modes import runtime_agent
    monkeypatch.chdir(tmp_path)
    import socket
    def forbidden(*_a, **_kw): raise AssertionError("Live networking attempted")
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    with runtime_agent(EncoreAgent, mode="offline", fault=fault) as agent:
        result = agent.ask(CATALOG_PROMPT, allow_cloud=False)
        assert result.status == expected
        assert result.used_openai is False
        events = [json.loads(row) for row in agent.trace.path.read_text().splitlines()]
        assert any(e["event"] == "fault_injected" for e in events)

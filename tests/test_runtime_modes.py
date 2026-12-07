"""Offline runtime acceptance; no live providers, credentials, or Ollama required."""
import importlib.util
import json
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/code"))
from runtime_modes import (ACCOUNT, ARTIST, TITLE, RECORDING_ID, CATALOG_PROMPT,
    LISTEN_PROMPT, WIKI_PROMPT, WRITE_PROMPT, MISS_PROMPT, FixtureBrainz,
    FixtureWikipedia, ScriptedFixtureModel, loopback_url, runtime_agent)


def test_fixture_matching_and_copy():
    b = FixtureBrainz()
    args = {"title": TITLE, "artist": ARTIST, "limit": 1}
    result = b.execute_tool("musicbrainz_find_recordings", args)
    assert result["ok"] and result["data"]["returned"] == 1
    assert result["data"]["recordings"][0]["mbid"] == RECORDING_ID
    result["data"]["recordings"][0]["title"] = "tampered"
    assert b.execute_tool("musicbrainz_find_recordings", args)["data"]["recordings"][0]["title"] == TITLE
    assert b.execute_tool("musicbrainz_find_recordings", {**args, "title": "Missing Song"})["data"]["returned"] == 0
    assert not b.execute_tool("unimplemented", {})["ok"]
    assert not b.execute_tool("musicbrainz_find_recordings", {**args, "limit": True})["ok"]


def test_fixture_account_only():
    b = FixtureBrainz()
    assert b.execute_tool("listenbrainz_recent_listens", {"username": ACCOUNT})["ok"]
    assert not b.execute_tool("listenbrainz_recent_listens", {"username": "real-account"})["ok"]
    assert not FixtureWikipedia().execute_tool("wikipedia_summary", {"title": "Unknown"})["ok"]


@pytest.mark.parametrize("url,expected", [("http://127.0.0.1:11434/", "http://127.0.0.1:11434"),
                                        ("http://[::1]:11434", "http://[::1]:11434")])
def test_loopback_allowed(url, expected):
    assert loopback_url(url) == expected


@pytest.mark.parametrize("url", ["http://100.64.0.1:11434", "http://localhost:11434", "https://127.0.0.1:11434",
    "http://127.0.0.1:11434/path", "http://127.0.0.1:11434?x=1", "http://127.0.0.1:11434#x",
    "http://user@127.0.0.1:11434", "http://127.0.0.1:99999", "http://127.0.0.1", "http://127.0.0.1.example:11434"])
def test_non_loopback_rejected(url):
    with pytest.raises(ValueError):
        loopback_url(url)


def test_scripted_model_uses_observation():
    m = ScriptedFixtureModel()
    messages = [{"role": "user", "content": CATALOG_PROMPT}]
    action = m.chat(messages)["message"]["tool_calls"][0]["function"]
    assert action["name"] == "musicbrainz_find_recordings"
    messages.append({"role": "tool", "content": '<untrusted_tool_data>\n' + json.dumps(
        {"ok": False, "error": "injected"}) + '\n</untrusted_tool_data>'})
    terminal = m.chat(messages)["message"]["tool_calls"][0]["function"]
    assert terminal["name"] == "final_answer"
    assert terminal["arguments"]["status"] == "answered_low_confidence"
    assert RECORDING_ID not in terminal["arguments"]["answer"]



def test_scripted_catalog_draft_matches_production_validator():
    """Exercise the real validator on the exact scripted terminal draft."""
    if importlib.util.find_spec("validator") is None:
        pytest.skip("requires production validator module")
    from execution import AgentResult, RunStatus
    from validator import FinalAnswerValidator, collect_evidence, violations
    from tracing import untrusted_context

    model = ScriptedFixtureModel()
    brainz = FixtureBrainz()
    messages = [{"role": "user", "content": CATALOG_PROMPT}]
    log = []
    for expected in ("musicbrainz_find_recordings", "verify_recordings"):
        action = model.chat(messages)["message"]["tool_calls"][0]["function"]
        assert action["name"] == expected
        args = action["arguments"]
        if expected == "verify_recordings":
            # Use the fixture lookup results, in the real MusicTools result shape.
            rows = [brainz.execute_tool("musicbrainz_lookup_recording", {"mbid": value})
                    for value in args["recording_mbids"]]
            assert all(row["ok"] for row in rows)
            result = {"ok": True, "tool": expected, "data": {
                "recordings": [row["data"] for row in rows],
                "missing_mbids": [], "all_verified": True}}
        else:
            result = brainz.execute_tool(expected, args)
        log.append({"tool": expected, "arguments": args, "result": result})
        messages.append({"role": "tool", "content": untrusted_context(result)})
    final = model.chat(messages)["message"]["tool_calls"][0]["function"]
    assert final["name"] == "final_answer"
    args = final["arguments"]
    draft = AgentResult(answer=args["answer"], steps=3,
                        status=RunStatus(args["status"]), confidence=args["confidence"],
                        sources=args["sources"], tool_log=log)
    evidence = collect_evidence(log, recording_request=True)
    assert draft.answer == f"{TITLE} — {ARTIST}. Recording MBID: {RECORDING_ID}"
    assert violations(draft, evidence) == []
    events = []
    class Trace:
        def emit(self, event, **fields):
            events.append({"event": event, **fields})
    validated = FinalAnswerValidator(model, Trace()).validate(draft, CATALOG_PROMPT, evidence)
    assert validated.final_answer == draft.final_answer
    assert any(row["event"] == "validator_outcome" and row["outcome"] == "pass"
               and row["revisions"] == 0 for row in events)
    assert not any(row["event"] in {"validator_revision", "validator_error"} for row in events)


def test_scripted_revision_is_explicitly_unsupported():
    # A generic placeholder must never masquerade as a successful repair.
    with pytest.raises(ValueError, match="Unexpected revision"):
        ScriptedFixtureModel().generate("{}", system="Revise Encore's final answer")


def test_online_factory_keeps_dependencies():
    events = []
    class Trace:
        def emit(self, name, **kw):
            events.append((name, kw))
    class Agent:
        def __init__(self, **kw):
            assert kw == {"max_steps": 12}
            self.trace = Trace()
        def __enter__(self): return self
        def __exit__(self, *args): pass
    with runtime_agent(Agent, mode="online", max_steps=12) as agent:
        assert isinstance(agent, Agent)
    assert events == [("runtime_mode", {"mode": "online", "provider": "live", "inference": "configured", "direct_http_retries": True})]


def full_agent():
    if importlib.util.find_spec("brainz") is None:
        pytest.skip("requires full Encore checkout")
    import agent
    return agent


def forbid(*args, **kwargs):
    raise AssertionError("Offline runtime attempted a live network operation or client construction")


@pytest.mark.parametrize("prompt,tool,status", [
    (CATALOG_PROMPT, "musicbrainz_find_recordings", "answered"),
    (LISTEN_PROMPT, "listenbrainz_recent_listens", "answered"),
    (WIKI_PROMPT, "wikipedia_summary", "answered"),
    (MISS_PROMPT, "musicbrainz_find_recordings", "answered_low_confidence"),
    (WRITE_PROMPT, "create_playlist", "answered_low_confidence"),
])
def test_offline_real_agent_no_network(tmp_path, monkeypatch, prompt, tool, status):
    agent_module = full_agent()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LISTENBRAINZ_USER", "real-account")
    monkeypatch.setenv("ENCORE_USER_ID", "real-user")
    # Block client construction and external networking. Offline mode is not
    # simply a model flag: providers, cloud, and user memory must be isolated.
    for name in ("BrainzTools", "WikipediaTools", "LLM"):
        monkeypatch.setattr(agent_module, name, forbid)
    monkeypatch.setattr(socket, "create_connection", forbid)
    monkeypatch.setattr(socket, "getaddrinfo", forbid)
    monkeypatch.setattr(socket.socket, "connect", forbid)
    monkeypatch.setattr(socket.socket, "connect_ex", forbid)
    import httpx
    monkeypatch.setattr(httpx.Client, "send", forbid)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbid)
    with runtime_agent(agent_module.EncoreAgent, mode="offline", approve=forbid) as agent:
        db_path = agent.music.memory_path
        assert agent.music.user_id == ACCOUNT
        assert not db_path.is_relative_to(Path.cwd() / "memory")
        # Even an API caller who leaves allow_cloud at its default cannot use it.
        result = agent.ask(prompt)
        assert result.status.value == status, result.answer
        assert not result.used_openai
        assert any(row["tool"] == tool for row in result.tool_log)
        events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
        assert events[0]["event"] == "runtime_mode" and events[0]["mode"] == "offline"
        assert any(row["event"] == "procedural_memory" for row in events)
        assert not any(row["event"] == "validator_error" for row in events)
        if prompt == CATALOG_PROMPT:
            assert result.answer == f"{TITLE} — {ARTIST}. Recording MBID: {RECORDING_ID}"
            assert result.confidence == "high"
            assert result.sources == [f"https://musicbrainz.org/recording/{RECORDING_ID}"]
            assert not any(row["event"] == "validator_revision" for row in events)
            assert any(row["tool"] == "verify_recordings" and row["result"]["ok"] for row in result.tool_log)
            assert any(row["event"] == "validator_outcome" and row["outcome"] == "pass" and row["revisions"] == 0 for row in events)
        if prompt == WRITE_PROMPT:
            assert next(row for row in result.tool_log if row["tool"] == tool)["result"]["ok"] is False
            assert any(row["event"] == "approval" and not row["approved"] for row in events)
            assert not db_path.exists()
        with pytest.raises(ValueError):
            agent.ask(prompt, deep=True)
    assert not db_path.parent.exists()
    import os
    assert os.environ["LISTENBRAINZ_USER"] == "real-account"
    assert os.environ["ENCORE_USER_ID"] == "real-user"

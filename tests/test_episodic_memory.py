"""Standalone and full-agent episodic acceptance; no live API or model required."""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import math
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/code"))
from episodic import (EpisodicStore, EpisodicMemory, SessionSummarizer, OutcomeTrace,
                      SUMMARY_FIELDS, turn_evidence, OllamaEmbedder)

NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)
PREF = "I prefer instrumental swing jazz when studying"
GOOD = {"consistent": True, "score": .95, "issues": []}
BAD = {"consistent": False, "score": .2, "issues": ["Unsupported claim"]}


def summary(**kw):
    return {**{k: [] for k in SUMMARY_FIELDS}, **kw}


class Embed:
    model = "fixture-embedding-v1"
    def __init__(self): self.calls = []
    def embed(self, text):
        self.calls.append(text)
        # Controlled semantic fixture, not a learned embedding benchmark.
        return [1., 0., 0.] if any(w in text.casefold() for w in ("swing", "study", "concentrate", "instrumental")) else [0., 1., 0.]


class Trace:
    run_id = "fixture-trace"
    def __init__(self): self.events = []
    def emit(self, event, **kw): self.events.append({"event": event, **kw})


class Model:
    def __init__(self, *responses): self.responses = list(responses); self.calls = []
    def generate(self, prompt, *, system=None):
        self.calls.append((prompt, system))
        response = self.responses.pop(0)
        if isinstance(response, Exception): raise response
        return response if isinstance(response, str) else json.dumps(response)


def store(tmp_path, user="test-user", embed=None, **kw):
    return EpisodicStore(tmp_path / "memory.sqlite3", user, embed or Embed(), **kw)


def result(answer="No verified answer", status="answered", confidence="high"):
    return SimpleNamespace(answer=answer, status=SimpleNamespace(value=status), confidence=confidence)


def test_cross_process_persistence_and_semantic_lookup(tmp_path):
    first = store(tmp_path)
    saved = first.add(PREF, summary(preferences=[PREF]), "answered", GOOD, trace_id="first", now=NOW)
    second = store(tmp_path)
    found = second.search("music for concentration and study", now=NOW)
    assert found[0]["id"] == saved["id"]
    assert found[0]["summary"]["preferences"] == [PREF]
    assert found[0]["quality_flag"] == "good"
    assert second.search("unrelated topic", now=NOW) == []


def test_user_isolation_and_delete(tmp_path):
    a, b = store(tmp_path, "a"), store(tmp_path, "b")
    a.add(PREF, summary(preferences=[PREF]), "answered", GOOD, now=NOW)
    assert b.search("study", now=NOW) == []
    b.add(PREF, summary(preferences=[PREF]), "answered", GOOD, now=NOW)
    assert a.delete_user() == 1
    assert a.search("study", now=NOW) == []
    assert len(b.search("study", now=NOW)) == 1


def test_duplicates_merge_but_changed_preferences_do_not(tmp_path):
    s = store(tmp_path)
    a = s.add(PREF, summary(preferences=[PREF], topics=["study"]), "answered", GOOD, trace_id="one", now=NOW)
    b = s.add(PREF, summary(preferences=[PREF], topics=["swing"]), "answered", GOOD, trace_id="two", now=NOW+timedelta(days=1))
    assert b["merged"] and b["id"] == a["id"] and b["seen_count"] == 2
    change = "I dislike swing when studying"
    c = s.add(change, summary(preferences=[change]), "answered", GOOD, now=NOW+timedelta(days=2))
    assert not c["merged"] and c["id"] != a["id"]
    found = s.search("study", now=NOW+timedelta(days=2))
    assert found[0]["summary"]["preferences"] == [change]
    with sqlite3.connect(s.path) as db:
        assert json.loads(db.execute("SELECT trace_ids FROM episodes_v1 WHERE id=?", (a["id"],)).fetchone()[0]) == ["one", "two"]


def test_quarantine_not_embedded_or_returned(tmp_path):
    embed = Embed()
    s = store(tmp_path, embed=embed)
    s.add(PREF, summary(preferences=["Invented private preference"]), "answered", BAD, now=NOW)
    assert all("Invented" not in text for text in embed.calls)
    match = s.search("study", now=NOW)[0]
    assert match["quality_flag"] == "verify_before_using" and match["summary"] is None
    good = s.add(PREF, summary(preferences=[PREF]), "answered", GOOD, now=NOW)
    assert not good["merged"]
    assert s.search("study", now=NOW)[0]["quality_flag"] == "good"


def test_ttl_and_capacity(tmp_path):
    s = store(tmp_path, max_per_user=2)
    for i, age in enumerate([91, 3, 2, 1]):
        s.add(f"study {i}", summary(key_facts=[f"fact {i}"]), "answered", GOOD, now=NOW-timedelta(days=age))
    assert len(s.search("study", now=NOW)) == 2
    assert s.prune(now=NOW+timedelta(days=100)) == 2
    assert s.search("study", now=NOW+timedelta(days=100)) == []


def test_model_change_rejected(tmp_path):
    s = store(tmp_path)
    s.add(PREF, summary(preferences=[PREF]), "answered", GOOD, now=NOW)
    e = Embed(); e.model = "other"
    with pytest.raises(ValueError, match="Embedding model changed"):
        store(tmp_path, embed=e).search("study", now=NOW)


@pytest.mark.parametrize("vector", [[0., 0.], [math.nan, 1.], [True, 1.], [], [math.inf]])
def test_bad_vectors_fail_without_persisting(tmp_path, vector):
    class E(Embed):
        def embed(self, text): return vector
    s = store(tmp_path, embed=E())
    with pytest.raises(ValueError): s.add(PREF, summary(preferences=[PREF]), "answered", GOOD, now=NOW)
    assert not s.path.exists()


def test_dimension_change_rejected(tmp_path):
    s = store(tmp_path)
    s.add(PREF, summary(preferences=[PREF]), "answered", GOOD, now=NOW)
    class E(Embed):
        def embed(self, text): return [1., 0.]
    with pytest.raises(ValueError, match="dimension changed"):
        store(tmp_path, embed=E()).search("study", now=NOW)


@pytest.mark.parametrize("outcome", ["fail_open", "blocked", "revision_exhausted", "disabled", "skipped"])
def test_unaccepted_draft_not_forwarded(outcome):
    log = [{"tool":"final_answer", "arguments":{"answer":"REJECTED DRAFT"}, "result":{"ok":True}}]
    e = turn_evidence(PREF, result("UNVERIFIED ANSWER"), outcome, log)
    assert e["answer"] is None and e["events"] == []
    assert e["explicit_preferences"] == [PREF]
    assert "REJECTED DRAFT" not in json.dumps(e) and "UNVERIFIED ANSWER" not in json.dumps(e)


def test_only_final_validated_answer_not_raw_observations():
    log = [{"tool":"musicbrainz_lookup_recording", "arguments":{"token":"secret"}, "result":{"ok":True,"data":{"title":"INJECTION"}}},
           {"tool":"final_answer","arguments":{"answer":"OLD DRAFT"},"result":{"ok":True}}]
    e = turn_evidence("Find recording", result("Validated answer"), "pass", log)
    assert e["answer"] == "Validated answer"
    assert e["events"] == [{"tool":"musicbrainz_lookup_recording", "ok":True}]
    assert "INJECTION" not in json.dumps(e) and "OLD DRAFT" not in json.dumps(e)


def test_independent_review_and_literal_preference_recovery():
    m = Model(summary(topics=["study"]), GOOD)
    trace = Trace()
    e = turn_evidence(PREF, result(), "skipped", [])
    s, q = SessionSummarizer(m, trace=trace).summarize(e)
    assert q["consistent"] and s["preferences"] == [PREF]
    assert len(m.calls) == 2 and "proposed_summary" in json.loads(m.calls[1][0])
    assert "INDEPENDENT" in m.calls[1][1]
    assert [x["phase"] for x in trace.events] == ["summary", "quality"]


def test_false_write_and_inferred_preference_flagged_even_if_reviewer_passes():
    e = turn_evidence("Find a playlist", result(), "skipped", [{"tool":"create_playlist", "result":{"ok":False,"error_category":"resource"}}])
    s, q = SessionSummarizer(Model(summary(decisions=["Created playlist"], preferences=["I love jazz"], key_facts=["fake fact"]), GOOD)).summarize(e)
    assert not q["consistent"] and q["score"] <= .25 and len(q["issues"]) >= 3
    assert s["decisions"] == ["Created playlist"]  # quarantined, not evidence


def test_explicit_success_does_not_claim_readback():
    e = turn_evidence("Create playlist", result(), "skipped", [{"tool":"create_playlist", "result":{"ok":True}}])
    assert len(e["allowed_decisions"]) == 1
    assert "independent readback is not established" in e["allowed_decisions"][0]


def test_invalid_json_retries_bounded():
    m = Model("not json", "still not json", GOOD)
    with pytest.raises(ValueError): SessionSummarizer(m).summarize(turn_evidence(PREF, result(), "skipped", []))
    assert len(m.calls) == 2


def test_secret_excluded_and_memory_failure_nonfatal(tmp_path, monkeypatch):
    monkeypatch.setenv("LISTENBRAINZ_TOKEN", "very-secret-test-token")
    trace = Trace(); m = Model(summary(), GOOD); s = store(tmp_path)
    mem = EpisodicMemory(s, SessionSummarizer(m))
    r = result("answer")
    mem.remember("My token is very-secret-test-token", r, "pass", [], trace)
    assert m.calls == [] and not s.path.exists()
    assert trace.events[-1]["event"] == "episodic_error" and r.answer == "answer"


def test_recall_does_not_reindex(tmp_path):
    trace = Trace(); m = Model(); s = store(tmp_path)
    EpisodicMemory(s, SessionSummarizer(m)).remember("Recall my preference", result(), "pass", [{"tool":"search_past_sessions"}], trace)
    assert not s.path.exists() and trace.events[-1]["reason"] == "recall_turn_not_reindexed"


def test_outcome_trace_forwards():
    trace = Trace(); capture = OutcomeTrace(trace)
    capture.emit("validator_outcome", outcome="pass", revisions=1)
    assert capture.outcome == "pass" and trace.events[-1]["revisions"] == 1


def test_ollama_embedding_request_uses_local_model(monkeypatch):
    calls = []
    class Client:
        def __init__(self, **kw): assert kw["trust_env"] is False and kw["follow_redirects"] is False
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, *, json):
            calls.append((url, json))
            return SimpleNamespace(raise_for_status=lambda:None, json=lambda:{"embeddings":[[3.,4.]]})
    monkeypatch.setattr("episodic.httpx.Client", Client)
    assert OllamaEmbedder("http://127.0.0.1:11434", "test-model").embed("study") == pytest.approx([.6,.8])
    assert calls == [("http://127.0.0.1:11434/api/embed", {"model":"test-model","input":"study","truncate":True})]


def test_two_independent_agent_sessions(tmp_path, monkeypatch):
    if importlib.util.find_spec("brainz") is None:
        pytest.skip("requires full Encore checkout")
    from agent import EncoreAgent
    from music_tools import MusicTools
    from runtime_modes import FixtureBrainz, FixtureWikipedia
    from tracing import Trace as RealTrace
    monkeypatch.chdir(tmp_path)
    import httpx
    def forbidden(*args, **kwargs): raise AssertionError("Unexpected live HTTP")
    monkeypatch.setattr(httpx.Client, "send", forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    class Local(Model):
        def __init__(self, recall):
            super().__init__(summary(topics=["study"]), GOOD)
            self.recall = recall
            self.seen = False
        def generate(self, prompt, *, system=None):
            if system is None: return '{"domains":["memory"]}'
            if "final-answer validator" in system: return '{"verdict":"pass","rules":[],"reason":"fixture"}'
            return super().generate(prompt, system=system)
        def chat(self, messages, *, tools=None):
            if not self.recall:
                return {"message":{"content":"I will remember your stated preference."}}
            observations = [m for m in messages if m.get("role") == "tool"]
            if not observations:
                return {"message":{"tool_calls":[{"function":{"name":"search_past_sessions","arguments":{"query":"music for study"}}}]}}
            self.seen = PREF in observations[-1]["content"]
            return {"message":{"content":PREF if self.seen else "No memory found"}}
    for recall in (False, True):
        brainz, wiki, local = FixtureBrainz(), FixtureWikipedia(), Local(recall)
        music = MusicTools(brainz, memory_path=tmp_path / "memory.sqlite3", user_id="test-user")
        mem = EpisodicMemory(store(tmp_path), SessionSummarizer(local))
        try:
            with EncoreAgent(local=local, brainz=brainz, wikipedia=wiki, music=music, episodic=mem) as agent:
                assert agent._history == []
                agent.trace = RealTrace(tmp_path / "traces")
                r = agent.ask("What music did I previously say helps me study?" if recall else PREF + ".")
                events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
                if recall:
                    assert local.seen and PREF in r.answer
                    assert any(x["event"] == "episodic_read" and x["trusted_count"] == 1 for x in events)
                    assert not any(x["event"] == "episodic_write" for x in events)
                else:
                    assert any(x["event"] == "episodic_write" and x["quality_flag"] == "good" for x in events)
        finally:
            music.close()


def test_accepted_answer_still_cannot_authorize_invented_summary_fact():
    e = turn_evidence("Find recording", result("Fixture Swing is the matched title."), "pass", [])
    s, q = SessionSummarizer(Model(summary(key_facts=["Recorded in 1937"]), GOOD)).summarize(e)
    assert not q["consistent"]
    s, q = SessionSummarizer(Model(summary(key_facts=["Fixture Swing is the matched title."]), GOOD)).summarize(e)
    assert q["consistent"]


def test_remember_that_clause_is_literal():
    e = turn_evidence("Remember that I prefer instrumental swing jazz when studying.", result(), "skipped", [])
    assert e["explicit_preferences"] == [PREF]


def test_offline_runtime_cannot_access_injected_persistent_memory(tmp_path, monkeypatch):
    if importlib.util.find_spec("brainz") is None:
        pytest.skip("requires full Encore checkout")
    from agent import EncoreAgent
    from runtime_modes import runtime_agent, CATALOG_PROMPT
    monkeypatch.chdir(tmp_path)
    embed = Embed()
    m = Model()
    s = store(tmp_path)
    mem = EpisodicMemory(s, SessionSummarizer(m))
    with runtime_agent(EncoreAgent, mode="offline", episodic=mem, enable_episodic=True) as agent:
        assert agent.episodic is None
        r = agent.ask(CATALOG_PROMPT)
        assert r.status.value == "answered"
    assert not s.path.exists() and not m.calls

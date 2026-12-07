"""Explicit online execution or isolated, synthetic offline fixtures.

No live provider clients are constructed in offline mode. The default scripted
model is a reproducible integration fixture, not an LLM or general music agent.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

ARTIST = "Fixture Artist"
TITLE = "Fixture Swing"
ARTIST_ID = "11111111-1111-4111-8111-111111111111"
RECORDING_ID = "22222222-2222-4222-8222-222222222222"
ACCOUNT = "fixture-account"
CATALOG_PROMPT = "Find one recording of Fixture Swing by Fixture Artist. Include the recording MBID."
LISTEN_PROMPT = "Show one recent listen for fixture-account."
WIKI_PROMPT = "Summarize the Wikipedia article about Fixture Artist."
WRITE_PROMPT = "Create a playlist named Fixture Playlist."
MISS_PROMPT = "Find one recording of Missing Song by Fixture Artist. Include the recording MBID."
RECORD = {"mbid": RECORDING_ID, "title": TITLE, "artist": ARTIST,
          "artist_mbids": [ARTIST_ID], "length": 180000, "first_release_date": "2000"}
ARTIST_ROW = {"mbid": ARTIST_ID, "name": ARTIST, "type": "Person", "genres": ["jazz"]}
WIKI_URL = "https://en.wikipedia.org/wiki/Fixture_Artist"
WIKI_TEXT = "Fixture Artist is a fictional jazz musician used only for offline tests."


def ok(name, data):
    return {"ok": True, "tool": name, "data": deepcopy(data)}


def unavailable(name, message="No matching offline fixture; no live request was made.", category="resource"):
    return {"ok": False, "tool": name, "error": message, "error_category": category}


def matches(value, expected):
    return isinstance(value, str) and value.strip().casefold() == expected.casefold()


class FixtureBrainz:
    """Small, explicitly synthetic data set behind the normal tool contract."""
    def __init__(self, fault=None):
        self.fault = fault

    def execute_tool(self, name, arguments):
        result = self._execute_tool(name, arguments)
        if self.fault is not None:
            provider = "MusicBrainz" if name.startswith("musicbrainz_") else "ListenBrainz"
            return self.fault.apply_read(result, provider)
        return result

    def _execute_tool(self, name, arguments):
        a = arguments
        if not isinstance(a, dict):
            return unavailable(name, "Invalid fixture arguments", "input")
        limit = a.get("limit", a.get("count", 5))
        if type(limit) is not int or not 1 <= limit <= 25:
            return unavailable(name, "Fixture limit/count must be 1–25", "input")
        if name == "musicbrainz_find_recordings":
            rows = [RECORD] if matches(a.get("title"), TITLE) and matches(a.get("artist"), ARTIST) else []
            return ok(name, {"recordings": rows, "requested": limit, "returned": len(rows), "total_matches": len(rows)})
        if name == "musicbrainz_search_recordings":
            rows = [RECORD] if matches(a.get("query"), TITLE) else []
            return ok(name, {"recordings": rows, "requested": limit, "returned": len(rows)})
        if name == "musicbrainz_search_artists":
            rows = [ARTIST_ROW] if matches(a.get("query"), ARTIST) else []
            return ok(name, {"artists": rows, "requested": limit, "returned": len(rows)})
        if name == "musicbrainz_get_artist_recordings":
            rows = [RECORD] if a.get("artist_mbid") == ARTIST_ID else []
            return ok(name, {"recordings": rows, "requested": limit, "returned": len(rows)})
        if name == "musicbrainz_lookup_recording" and a.get("mbid") == RECORDING_ID:
            return ok(name, RECORD)
        if name == "musicbrainz_lookup_artist" and a.get("mbid") == ARTIST_ID:
            return ok(name, ARTIST_ROW)
        if name == "listenbrainz_get_listen_count" and a.get("username", ACCOUNT) in (ACCOUNT, "LISTENBRAINZ_USER"):
            return ok(name, {"username": ACCOUNT, "count": 1})
        if name == "listenbrainz_get_playing_now" and a.get("username", ACCOUNT) in (ACCOUNT, "LISTENBRAINZ_USER"):
            return ok(name, {"username": ACCOUNT, "playing_now": False, "listen": None})
        if name == "listenbrainz_recent_listens" and a.get("username", ACCOUNT) in (ACCOUNT, "LISTENBRAINZ_USER"):
            return ok(name, {"username": ACCOUNT, "listens": [{"artist": ARTIST, "title": TITLE,
                "release": "Synthetic release", "listened_at": 946684800, "recording_mbid": RECORDING_ID}]})
        if name == "listenbrainz_check_recent_recordings" and a.get("username", ACCOUNT) in (ACCOUNT, "LISTENBRAINZ_USER"):
            from listening_history import check_candidates
            try:
                # Explicitly synthetic: the fixture's one listen is older than the window.
                data = check_candidates(lambda params: {"payload": {"listens": []}},
                                        a.get("candidates"), now=946684800 + 8 * 86400)
            except ValueError:
                return unavailable(name, "Invalid fixture candidates", "input")
            return ok(name, {"username": ACCOUNT, **data, "synthetic": True})
        if name == "listenbrainz_top_artists" and a.get("username", ACCOUNT) in (ACCOUNT, "LISTENBRAINZ_USER"):
            return ok(name, {"username": ACCOUNT, "time_range": a.get("time_range", "all_time"),
                             "available": True, "artists": [{"artist_name": ARTIST, "artist_mbid": ARTIST_ID, "listen_count": 1}]})
        return unavailable(name)

    def _get(self, service, path, params=None):
        from tool_result import ToolFailure
        raise ToolFailure("No fixture for this provider endpoint; live reads are disabled.", "resource")

    def listenbrainz_post(self, *args, **kwargs):
        from tool_result import ToolFailure
        raise ToolFailure("Offline mode prohibits remote writes.", "resource")

    def close(self):
        pass


class FixtureWikipedia:
    def __init__(self, fault=None):
        self.fault = fault

    def discovered_definitions(self):
        # Explicit fixture-only subset. No MCP discovery or subprocess.
        from wikipedia_tools import tool_definitions
        return [*tool_definitions(), {"name": "wikipedia_summary", "description": "Read synthetic Wikipedia fixture summary.",
            "parameters": {"type": "object", "properties": {"title": {"type": "string"}},
                           "required": ["title"], "additionalProperties": False}}]

    def execute_tool(self, name, arguments):
        if name == "wikipedia_summary" and matches(arguments.get("title"), ARTIST):
            result = ok(name, {"title": ARTIST, "source_url": WIKI_URL, "result": WIKI_TEXT})
            return self.fault.apply_read(result, "Wikipedia") if self.fault is not None else result
        return unavailable(name)

    def close(self):
        pass


def _call(name, arguments):
    return {"message": {"tool_calls": [{"function": {"name": name, "arguments": arguments}}]}}


def _finish(answer, *, confidence="high", sources=()):
    return _call("final_answer", {"status": "answered" if confidence == "high" else "answered_low_confidence",
                                  "answer": answer, "confidence": confidence, "sources": list(sources)})


def _observation(message):
    # ReAct wraps tool results in JSON with untrusted_tool_data delimiters.
    raw = message.get("content", "")
    try:
        if raw.startswith("<untrusted_tool_data>\n") and raw.endswith("\n</untrusted_tool_data>"):
            raw = raw.split("\n", 1)[1].rsplit("\n", 1)[0]
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError, AttributeError):
        return {}


class ScriptedFixtureModel:
    """Replay the documented prompts using actual observations, never live inference."""
    model = "offline-scripted-fixture"
    cases = {CATALOG_PROMPT: "catalog", MISS_PROMPT: "catalog", LISTEN_PROMPT: "listening",
             WIKI_PROMPT: "history", WRITE_PROMPT: "library"}

    def __init__(self, fault=None):
        self.fault = fault

    def generate(self, prompt, *, system=None):
        if system is None:
            domain = next((d for p, d in self.cases.items() if prompt.endswith(json.dumps(p))), "none")
            return json.dumps({"domains": [domain]})
        if "final-answer validator" in system:
            # This is a scripted judge. Python's actual deterministic checks
            # still run; this cannot measure LLM judgment accuracy.
            return json.dumps({"verdict": "pass", "rules": [], "reason": "Scripted fixture verdict."})
        if "Revise Encore" in system:
            # Scripted happy-path fixtures must not need a generative repair.
            # Treat an unexpected revision as an adapter failure, rather than
            # emitting a placeholder that the scripted judge would accept.
            raise ValueError("Unexpected revision in scripted offline fixture")
        raise ValueError("Scripted offline model does not implement this inference task")

    def chat(self, messages, *, tools=None):
        result = self._chat(messages, tools=tools)
        return self.fault.apply_model(result) if self.fault is not None else result

    def _chat(self, messages, *, tools=None):
        index = max(i for i, m in enumerate(messages) if m.get("role") == "user")
        prompt = messages[index]["content"]
        observations = [m for m in messages[index+1:] if m.get("role") == "tool"]
        if prompt not in self.cases:
            return _finish("Offline scripted mode supports only the documented fixture requests. No live data was queried.", confidence="low")
        if not observations:
            if prompt in (CATALOG_PROMPT, MISS_PROMPT):
                return _call("musicbrainz_find_recordings", {"title": TITLE if prompt == CATALOG_PROMPT else "Missing Song", "artist": ARTIST, "limit": 1})
            if prompt == LISTEN_PROMPT:
                return _call("listenbrainz_recent_listens", {"username": ACCOUNT, "count": 1})
            if prompt == WIKI_PROMPT:
                return _call("wikipedia_summary", {"title": ARTIST})
            return _call("create_playlist", {"title": "Fixture Playlist"})
        last = _observation(observations[-1])
        if prompt == WRITE_PROMPT:
            return _finish("Offline mode does not approve account writes; no playlist was created.", confidence="low")
        if not last.get("ok"):
            return _finish("The offline fixture request could not be completed. No live request was made.", confidence="low")
        data = last.get("data", {})
        if prompt in (CATALOG_PROMPT, MISS_PROMPT):
            rows = data.get("recordings", [])
            if not rows:
                return _finish("No matching recording in the synthetic offline fixture; this is not a live catalog search.", confidence="low")
            if len(observations) == 1:
                return _call("verify_recordings", {"recording_mbids": [row["mbid"] for row in rows]})
            if data.get("all_verified") is not True:
                return _finish("The offline fixture recording could not be verified.", confidence="low")
            row = rows[0]
            # The validator parses the entire title preceding the em dash.
            # The CLI already labels the run as synthetic; do not prefix
            # the recording title with a fixture label.
            return _finish(f"{row['title']} — {row['artist']}. Recording MBID: {row['mbid']}",
                           sources=[f"https://musicbrainz.org/recording/{row['mbid']}"])
        if prompt == LISTEN_PROMPT:
            row = data["listens"][0]
            return _finish(f"Synthetic offline listen: {row['title']} — {row['artist']}.")
        return _finish(data["result"], sources=[data["source_url"]])

    def close(self):
        pass


def loopback_url(value):
    """Numeric loopback only: no DNS, credentials, path, query or fragment."""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "::1")
                or parsed.username is not None or parsed.password is not None
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment
                or parsed.port is None or not 1 <= parsed.port <= 65535):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Offline Ollama requires OLLAMA_BASE_URL=http://127.0.0.1:11434 (or numeric IPv6 loopback).") from None
    host = "[::1]" if parsed.hostname == "::1" else "127.0.0.1"
    return f"http://{host}:{parsed.port}"


class LoopbackOllama:
    """Optional real inference via loopback; no proxies or HTTP redirects."""
    def __init__(self):
        self.base_url = loopback_url(os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"))
        self.model = os.getenv("OLLAMA_MODEL", "qwen3:8b")
        self.last_metrics = {}

    def chat(self, messages, *, tools=None):
        import time
        import httpx
        from llm import _context_length, _positive_seconds, ollama_metrics
        from tool_result import request_failure
        ctx = _context_length()
        payload = {"model": self.model, "messages": messages, "stream": False, "think": False,
                   "options": {"num_ctx": ctx}}
        if tools:
            payload["tools"] = tools
        timeout = httpx.Timeout(120.0, read=_positive_seconds("OLLAMA_READ_TIMEOUT", 120.0),
                                connect=_positive_seconds("OLLAMA_CONNECT_TIMEOUT", 120.0))
        start = time.monotonic()
        self.last_metrics = {}
        try:
            with httpx.Client(timeout=timeout, trust_env=False, follow_redirects=False) as client:
                response = client.post(self.base_url + "/api/chat", json=payload)
                response.raise_for_status()
                result = response.json()
        except httpx.HTTPError as exc:
            raise request_failure("Ollama", "generate", exc) from None
        if not isinstance(result, dict) or not isinstance(result.get("message"), dict):
            raise ValueError("Invalid offline Ollama response")
        self.last_metrics = {"status": "ok", **ollama_metrics(result, time.monotonic() - start, ctx)}
        return result

    def generate(self, prompt, *, system=None):
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        text = self.chat(messages)["message"].get("content", "")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Offline Ollama returned no text")
        return text.strip()

    def close(self):
        pass


@contextmanager
def runtime_agent(agent_factory, *, mode, offline_model="scripted", fault=None, retries=True, **kwargs):
    """Construct the existing agent with live or isolated fixture dependencies."""
    if fault is not None and (mode != "offline" or offline_model != "scripted"):
        raise ValueError("Fault injection requires scripted offline mode")
    if mode == "online":
        with agent_factory(**kwargs) as agent:
            if not retries:
                from provider_retry import RetryPolicy
                for provider in (agent.brainz, agent.wikipedia):
                    if hasattr(provider, "retry_policy"):
                        provider.retry_policy = RetryPolicy(max_attempts=1)
            agent.trace.emit("runtime_mode", mode="online", provider="live", inference="configured", direct_http_retries=retries)
            yield agent
        return
    if mode != "offline" or offline_model not in ("scripted", "ollama"):
        raise ValueError("Invalid runtime mode/model")
    from music_tools import MusicTools
    from fault_injection import FaultController
    controller = FaultController(fault, retries=retries) if fault is not None else None
    model = ScriptedFixtureModel(controller) if offline_model == "scripted" else LoopbackOllama()
    # HistoryPreferences reads LISTENBRAINZ_USER. Only the synthetic account
    # may be visible during an offline CLI run; restore the process env after.
    old = {key: os.environ.get(key) for key in ("LISTENBRAINZ_USER", "ENCORE_USER_ID")}
    try:
        os.environ.update({key: ACCOUNT for key in old})
        with TemporaryDirectory(prefix="encore-offline-") as tmp:
            brainz = FixtureBrainz(controller)
            wiki = FixtureWikipedia(controller)
            music = MusicTools(brainz, memory_path=Path(tmp) / "memory.sqlite3", user_id=ACCOUNT)
            try:
                # Deny all writes (including local preference mutations).
                # No online dependencies may be injected through this CLI factory.
                options = dict(kwargs, local=model, cloud=None, brainz=brainz, wikipedia=wiki,
                               music=music, approve=None)
                # A caller cannot smuggle persistent episodic memory into offline mode.
                options.pop("semantic", None)
                options.pop("enable_semantic", None)
                options.pop("episodic", None)
                options.pop("enable_episodic", None)
                with agent_factory(**options) as agent:
                    agent.runtime_mode = "offline"
                    if controller is not None:
                        controller.trace = agent.trace
                        agent.trace.emit("fault_config", fault=fault, synthetic=True, retries=retries)
                    agent.trace.emit("runtime_mode", mode="offline", provider="synthetic_fixture",
                                     inference=offline_model, writes="denied", persistent_memory=False, direct_http_retries=retries)
                    yield agent
                    if controller is not None and not controller.triggered:
                        agent.trace.emit("fault_not_triggered", fault=fault, reason="no_eligible_fixture_action")
            finally:
                music.close()
                wiki.close()
                brainz.close()
    finally:
        model.close()
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

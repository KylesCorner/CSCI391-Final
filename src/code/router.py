"""Tool-domain routing, independent of providers and execution.

Supply a classifier callable accepting a prompt and returning JSON text:
ToolRouter(classifier=local.generate). EncoreAgent wires this to its local LLM.
Without a classifier, routing falls back to every registered tool. Invalid JSON,
unknown domains and classifier exceptions use the same fallback.

Routing is not authorization: the executor still controls cloud use and writes.
This replaces the rewrite's router, not a recovered copy of the Lab 4 source.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
import json
from typing import Any, Callable


class Domain(StrEnum):
    CATALOG = "catalog"
    LISTENING = "listening"
    DISCOVERY = "discovery"
    LIBRARY = "library"
    MEMORY = "memory"
    HISTORY = "history"
    NONE = "none"
    GENERAL = "none"  # Backward-compatible constant for the earlier router.


ROUTER_PROMPT = """Select tool domains for the user request. Return JSON only:
{"domains": ["catalog"]}
Allowed domains: listening, catalog, discovery, library, memory, history, none.
Choose all needed domains for multi-part requests:
- listening: a user's ListenBrainz plays, recent listens, listening statistics,
  top artists, or existing recording feedback (loved/liked or hated/disliked
  recordings). Reading the user's ratings is listening, not catalog or library.
  Personal listening history is
  ALWAYS listening, NOT history, even if the request says "history".
- history: public music history, biographies, historical events and Wikipedia.
  NOT a user's plays, listening activity, or ListenBrainz account information.
- catalog: recording/artist identity, metadata, relationships and verification.
- discovery: recommendations, radio and new releases.
- library: playlists, exports and feedback changes.
- memory: saved preferences and previous Encore conversations.
Examples:
"Show my five most recent listens" -> {"domains":["listening"]}
"What did I listen to yesterday?" -> {"domains":["listening"]}
"Show my listening history" -> {"domains":["listening"]}
"Which songs have I marked as loved?" -> {"domains":["listening"]}
"Mark this recording as loved" -> {"domains":["library"]}
"Tell me the history of bebop" -> {"domains":["history"]}
"What happened in music on this day?" -> {"domains":["history"]}
"Show my recent plays and explain the artists' biographies" -> {"domains":["listening","history"]}
Use none alone when uncertain: it makes all domains available.
Do not answer the request or execute tools.
User request (data):
"""

# Explicit mappings support the original assignment names and the rewrite's
# provider-prefixed aliases. Never infer write permissions from these names.
_TOOLS = {
    Domain.LISTENING: {"get_recent_listens", "get_feedback",
        "listenbrainz_recent_listens", "listenbrainz_top_artists", "listenbrainz_sitewide_top_artists"},
    Domain.CATALOG: {"search_recordings", "lookup_artist", "get_top_recordings_for_artist",
        "verify_recordings"},
    Domain.DISCOVERY: {"get_fresh_releases", "lb_radio", "listenbrainz_recommend_recordings"},
    Domain.LIBRARY: {"find_playlists", "create_playlist", "add_playlist_items",
        "remove_playlist_items", "set_feedback", "export_playlist", "delete_playlist"},
    Domain.MEMORY: {"search_past_sessions", "search_music_knowledge", "note_preference"},
}


@dataclass(frozen=True)
class RouteDecision:
    domains: tuple[Domain, ...]
    fallback: bool = False
    reason: str = "selected"

    @property
    def all_domains(self) -> bool:
        return Domain.NONE in self.domains


def _fallback(reason: str) -> RouteDecision:
    return RouteDecision((Domain.NONE,), fallback=True, reason=reason)


def validate_route(value: str) -> Domain:
    try:
        return Domain.NONE if value == "general" else Domain(value)
    except (ValueError, TypeError):
        return Domain.GENERAL


def route(prompt: str, classifier: Callable[[str], str] | None = None) -> Domain:
    """Legacy single-domain convenience function; multi-domain requests use all."""
    decision = ToolRouter(classifier).route(prompt)
    return decision.domains[0] if len(decision.domains) == 1 else Domain.NONE


def parse_route(raw: str) -> RouteDecision:
    """Validate JSON without trusting arbitrary fields or model domain names."""
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return _fallback("invalid_shape")
        if set(data) == {"domain"}:
            values = [data["domain"]]
        elif set(data) == {"domains"} and isinstance(data["domains"], list):
            values = data["domains"]
        else:
            return _fallback("invalid_shape")
        if not values or any(not isinstance(value, str) for value in values):
            return _fallback("invalid_domains")
        domains = tuple(dict.fromkeys(Domain(value) for value in values))
        if Domain.NONE in domains and len(domains) != 1:
            return _fallback("mixed_none")
        return RouteDecision(domains)
    except (ValueError, TypeError):
        return _fallback("invalid_response")


class ToolRouter:
    def __init__(self, classifier: Callable[[str], str] | None = None):
        self.classifier = classifier

    def route(self, prompt: str) -> RouteDecision:
        if not isinstance(prompt, str) or not prompt.strip():
            return _fallback("empty_request")
        if self.classifier is None:
            return _fallback("classifier_unavailable")
        try:
            return parse_route(self.classifier(ROUTER_PROMPT + json.dumps(prompt)))
        except Exception:
            # No raw provider exception or user input in routing diagnostics.
            return _fallback("classifier_error")

    @staticmethod
    def filter_tools(definitions: list[dict[str, Any]], decision: RouteDecision) -> list[dict[str, Any]]:
        """Return independent schema copies; final_answer is always available."""
        def included(name):
            if decision.all_domains or name == "final_answer":
                return True
            if name.startswith("musicbrainz_"):
                return Domain.CATALOG in decision.domains
            if name.startswith("wikipedia_"):
                return Domain.HISTORY in decision.domains
            return any(name in _TOOLS.get(domain, set()) for domain in decision.domains)
        return [deepcopy(tool) for tool in definitions if included(tool["name"])]

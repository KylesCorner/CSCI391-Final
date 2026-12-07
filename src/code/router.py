"""Tool-domain routing, independent of providers and execution."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
import json
from typing import Any, Callable

from history_evidence import is_history_recording_request


class Domain(StrEnum):
    CATALOG = "catalog"
    LISTENING = "listening"
    DISCOVERY = "discovery"
    LIBRARY = "library"
    MEMORY = "memory"
    HISTORY = "history"
    NONE = "none"
    GENERAL = "none"


ROUTER_PROMPT = """Select tool domains for the user request. Return JSON only:
{"domains": ["catalog"]}
Allowed domains: listening, catalog, discovery, library, memory, history, none.
Choose all needed domains for multi-part requests:
- listening: a user's ListenBrainz plays, recent listens, listening statistics,
  top artists, lifetime listen counts, current playback, or existing recording feedback (loved/liked or hated/disliked
  recordings). Reading the user's ratings is listening, not catalog or library.
  Personal listening history is ALWAYS listening, NOT history, even if the request says "history".
- history: public music history, biographies, historical events and Wikipedia.
  NOT a user's plays, listening activity, or ListenBrainz account information.
- catalog: recording/artist identity, metadata, relationships and verification.
- discovery: recommendations, radio and new releases. New releases from personal listening history use discovery and listening; personalized recording recommendations need discovery and catalog to resolve IDs.
- For artist collaborations or memberships, select catalog for direct artist relationships; add history only for historical context.
- library: reading/listing/finding existing ListenBrainz playlists, configured
  account username or authentication status, playlist saves, exports and feedback
  changes. Reading playlists, their tracks or checking account identity is library, NOT listening.
  Add a track chosen from the catalog to an existing playlist: both library and catalog.
  An unsaved list of historical recordings needs history and catalog, not library.
- memory: saved preferences and previous Encore conversations.
Examples:
"Show my five most recent listens" -> {"domains":["listening"]}
"What did I listen to yesterday?" -> {"domains":["listening"]}
"Find five swing jazz recordings that I have not played in the last seven days." -> {"domains":["catalog","listening"]}
"Any upcoming albums by artists I listen to?" -> {"domains":["discovery","listening"]}
"Recommend recordings based on my listening tastes" -> {"domains":["discovery","catalog","listening"]}
"Which bands was this artist a member of? Check MusicBrainz relationships." -> {"domains":["catalog"]}
"Show my listening history" -> {"domains":["listening"]}
"Which songs have I marked as loved?" -> {"domains":["listening"]}
"Mark this recording as loved" -> {"domains":["library"]}
"Can you view the playlists on my ListenBrainz account?" -> {"domains":["library"]}
"What's my ListenBrainz username?" -> {"domains":["library"]}
"What recordings are in my Jazz Clarinet playlist?" -> {"domains":["library"]}
"Add a unique Benny Goodman recording to that playlist" -> {"domains":["catalog","library"]}
"Show my playlists and my recent plays" -> {"domains":["library","listening"]}
"Tell me the history of bebop" -> {"domains":["history"]}
"What happened in music on this day?" -> {"domains":["history"]}
"What happened in music history on November 21? Give related recordings" -> {"domains":["history","catalog"]}
"Build an On This Day playlist based on my ListenBrainz tastes" -> {"domains":["history","catalog","listening"]}
"Show my recent plays and explain the artists' biographies" -> {"domains":["listening","history"]}
Use none alone when uncertain: it makes all domains available.
Do not answer the request or execute tools.
User request (data):
"""

_TOOLS = {
    Domain.LISTENING: {"get_recent_listens", "get_feedback",
        "listenbrainz_get_listen_count", "listenbrainz_get_playing_now",
        "listenbrainz_recent_listens", "listenbrainz_check_recent_recordings", "listenbrainz_top_artists", "listenbrainz_sitewide_top_artists"},
    Domain.CATALOG: {"search_recordings", "lookup_artist", "get_top_recordings_for_artist",
        "verify_recordings"},
    Domain.DISCOVERY: {"get_fresh_releases", "lb_radio", "listenbrainz_recommend_recordings"},
    Domain.LIBRARY: {"get_account_info", "find_playlists", "get_playlist_contents", "create_playlist", "add_playlist_items",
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
    decision = ToolRouter(classifier).route(prompt)
    return decision.domains[0] if len(decision.domains) == 1 else Domain.NONE


def parse_route(raw: str) -> RouteDecision:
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


def words(text: str) -> tuple[str, ...]:
    """Case-fold words without interpreting natural language as a pattern."""
    normalized = text.casefold().replace("’", "'")
    return tuple("".join(char if char.isalnum() or char in ("'", "_") else " "
                         for char in normalized).split())


def _contains_phrase(tokens: tuple[str, ...], phrase: str) -> bool:
    target = tuple(phrase.split())
    return any(tokens[i:i + len(target)] == target
               for i in range(len(tokens) - len(target) + 1))


def _recent_exclusion(tokens: tuple[str, ...]) -> bool:
    """Add read schemas only; the model still interprets and executes the request."""
    negated = ("not", "haven't", "didn't", "never")
    for i, token in enumerate(tokens):
        if token not in negated:
            continue
        tail = tokens[i + 1:]
        if not (tail[:1] in (("played",), ("play",)) or
                tail[:2] in (("listened", "to"), ("listen", "to"))):
            continue
        if any(_contains_phrase(tail, phrase) for phrase in
               ("last 7 days", "last seven days", "past 7 days", "past seven days")):
            return True
    return False


class ToolRouter:
    def __init__(self, classifier: Callable[[str], str] | None = None) -> None:
        self.classifier = classifier

    def route(self, prompt: str) -> RouteDecision:
        if not isinstance(prompt, str) or not prompt.strip():
            return _fallback("empty_request")
        if self.classifier is None:
            return _fallback("classifier_unavailable")
        try:
            decision = parse_route(self.classifier(ROUTER_PROMPT + json.dumps(prompt)))
        except Exception:
            return _fallback("classifier_error")
        # Feature-specific schema availability, not an authorization decision.
        # Preserve general classifier behavior and existing all-domain fallback.
        tokens = words(prompt)
        if not decision.all_domains and is_history_recording_request(prompt):
            domains = list(dict.fromkeys((*decision.domains, Domain.HISTORY, Domain.CATALOG)))
            if "listenbrainz" in tokens or any(_contains_phrase(tokens, phrase) for phrase in
                    ("my tastes", "my preferences", "my listening history")):
                if Domain.LISTENING not in domains:
                    domains.append(Domain.LISTENING)
            if tuple(domains) != decision.domains:
                return RouteDecision(tuple(domains), reason="on_this_day_domain_expansion")
        if not decision.all_domains and _recent_exclusion(tokens):
            domains = tuple(dict.fromkeys((*decision.domains, Domain.CATALOG, Domain.LISTENING)))
            if domains != decision.domains:
                return RouteDecision(domains, reason="recent_exclusion_domain_expansion")
        if not decision.all_domains:
            domains = list(decision.domains)
            token_set = set(tokens)
            release_request = bool(token_set & {"release", "releases", "album", "albums"}
                                   and token_set & {"new", "fresh", "upcoming", "recent"})
            if release_request:
                domains.append(Domain.DISCOVERY)
            if set(tokens) & {"collaborated", "collaborate", "collaboration", "collaborations", "relationships"}:
                if "musicbrainz" in tokens or "artist" in tokens or "artists" in tokens:
                    domains.append(Domain.CATALOG)
            if set(tokens) & {"recommend", "recommendations", "suggest"}:
                if "my" in tokens and set(tokens) & {"tastes", "history", "listening", "listenbrainz", "preferences"}:
                    domains.extend((Domain.DISCOVERY, Domain.LISTENING))
                # Fresh releases already carry release identities. Only add
                # recording catalog schemas if the request also needs recordings
                # or is not a fresh-release request. Preserve classifier choices.
                recording_request = bool(token_set & {"recording", "recordings", "track", "tracks", "song", "songs", "mbid", "mbids", "verify"})
                if Domain.DISCOVERY in domains and (not release_request or recording_request):
                    domains.append(Domain.CATALOG)
            expanded = tuple(dict.fromkeys(domains))
            if expanded != decision.domains:
                return RouteDecision(expanded, reason="discovery_research_domain_expansion")
        return decision

    @staticmethod
    def filter_tools(definitions: list[dict[str, Any]], decision: RouteDecision) -> list[dict[str, Any]]:
        def included(name):
            if decision.all_domains or name == "final_answer":
                return True
            if name.startswith("musicbrainz_"):
                return Domain.CATALOG in decision.domains
            if name.startswith("wikipedia_"):
                return Domain.HISTORY in decision.domains
            return any(name in _TOOLS.get(domain, set()) for domain in decision.domains)
        return [deepcopy(tool) for tool in definitions if included(tool["name"])]

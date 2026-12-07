"""Bounded, read-only configured-account operations; no credential disclosure."""
from __future__ import annotations

import os
from urllib.parse import quote
from typing import Any
from uuid import UUID

ACCOUNT_TOOL = "get_account_info"
PLAYLIST_TOOL = "find_playlists"
COUNT_TOOL = "listenbrainz_get_listen_count"
PLAYING_TOOL = "listenbrainz_get_playing_now"
RECENT_TOOL = "listenbrainz_recent_listens"
TOP_ARTISTS_TOOL = "listenbrainz_top_artists"
ACCOUNT_SCHEMA = {
    "name": ACCOUNT_TOOL,
    "description": ("Read the configured ListenBrainz username and verify the configured token "
                    "with ListenBrainz. Returns account identity and authentication status, never the token. "
                    "Use for questions about the user's own username, account access or credentials. Read-only."),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}



_RECENT_WORDS = {word: index for index, word in enumerate(
    ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"), 1)}


def _normalize(prompt: str) -> str:
    text = " ".join(prompt.casefold().replace("’", "'").split()).rstrip(".?! ")
    for greeting in ("hello", "hi", "hey"):
        for prefix in (greeting + " encore", greeting):
            for separator in (",", "!", ":", ".", ""):
                start = prefix + separator + " "
                if text.startswith(start):
                    text = text[len(start):]
                    break
            else:
                continue
            break
        else:
            continue
        break
    return text.removeprefix("please ").removesuffix(" please")


def _bounded_count(word: str) -> int | None:
    if len(word) <= 2 and word.isdecimal():
        count = int(word)
    else:
        count = _RECENT_WORDS.get(word, 0)
    return count if 1 <= count <= 25 else None


def _after_prefix(text: str, prefixes: tuple[str, ...]) -> str | None:
    for prefix in prefixes:
        if text.startswith(prefix):
            return text[len(prefix):]
    return None


def recent_count(prompt: str) -> int | None:
    text = _normalize(prompt).removesuffix(" on listenbrainz")
    rest = _after_prefix(text, ("what are my ", "show me my ", "show my ",
                                "list my ", "retrieve my ", "give me my "))
    if rest is None:
        return None
    value, _, tail = rest.partition(" ")
    if tail not in {f"{period} {noun}" for period in ("most recent", "latest", "last")
                    for noun in ("listen", "listens")}:
        return None
    return _bounded_count(value)


_PERIODS = {"this month": "this_month", "this week": "this_week", "this year": "this_year",
            "last month": "month", "last week": "week", "last year": "year",
            "of all time": "all_time", "all time": "all_time"}


def top_artist_args(prompt: str) -> dict | None:
    """Recognize only standalone own-account rankings with explicit periods."""
    text = _normalize(prompt).removesuffix(" on listenbrainz")
    rest = _after_prefix(text, ("who are my ", "what are my ", "show me my ",
                                "show my ", "list my ", "give me my "))
    if rest is None:
        return None
    value, _, tail = rest.removeprefix("top ").partition(" ")
    count = _bounded_count(value)
    if count is None:
        return None
    for prefix in ("most played artists ", "most listened to artists ", "top artists ", "artists "):
        if tail.startswith(prefix):
            period = _PERIODS.get(tail[len(prefix):])
            if period is not None:
                return {"count": count, "time_range": period}
    return None


# Exact standalone commands only. Unrecognized language goes to the model,
# not to an expanding collection of partial-match semantic rules.
_IDENTITY_REQUESTS = frozenset(
    [f"{question} my {provider}{name}"
     for question in ("what's", "what is", "whats")
     for provider in ("", "listenbrainz ")
     for name in ("username", "user name", "account name")]
    + [f"{verb} me my {provider}{name}" for verb in ("show", "tell")
       for provider in ("", "listenbrainz ") for name in ("username", "user name")]
    + [f"{question} listenbrainz account {suffix}" for question in ("which", "what")
       for suffix in ("am i using", "are you using")]
    + [f"{verb} my listenbrainz {noun}" for verb in ("check", "verify", "validate")
       for noun in ("account", "credentials", "authentication")]
    + ["is my listenbrainz token valid", "are my listenbrainz credentials valid"]
)
_CREDENTIAL_QUESTIONS = frozenset(
    f"why {verb} you have {article}{adjective}credentials"
    for verb in ("don't", "dont", "do not") for article in ("", "the ")
    for adjective in ("", "correct ")
)
_PLAYLIST_REQUESTS = frozenset(
    f"{verb} {target}" for verb in ("view", "list", "show", "show me", "find", "display", "retrieve", "see")
    for target in ("my playlists", "my listenbrainz playlists", *(
        f"{article}playlists {relation} my listenbrainz account"
        for article in ("", "the ", "my ") for relation in ("on", "in", "from")))
)
_COUNT_REQUESTS = frozenset(
    [f"how many {total}listens do i have{provider}{suffix}"
     for total in ("", "total ") for provider in ("", " on listenbrainz")
     for suffix in ("", " in total")]
    + [f"{verb} {own}{total}{provider}listen count{suffix}"
       for verb in ("what's", "what is", "whats", "show me", "tell me", "give me")
       for own in ("", "my ") for total in ("", "total ", "lifetime ")
       for provider in ("", "listenbrainz ") for suffix in ("", " on listenbrainz")]
    + [f"{verb} me my total {provider}listens{suffix}"
       for verb in ("show", "tell", "give") for provider in ("", "listenbrainz ")
       for suffix in ("", " on listenbrainz")]
)
_PLAYING_REQUESTS = frozenset(
    [f"{verb} {activity}{suffix}" for verb in ("what's", "what is", "whats")
     for activity in ("currently playing", "playing now")
     for suffix in ("", " on listenbrainz", " on my listenbrainz")]
    + [f"what am i {activity}{suffix}"
       for activity in ("currently listening to", "listening to now", "listening to right now", "currently playing")
       for suffix in ("", " on listenbrainz")]
    + [f"{verb} me {activity}{suffix}" for verb in ("show", "tell")
       for activity in ("my current playback", "what's playing now", "what is playing now")
       for suffix in ("", " on listenbrainz")]
)


def account_read_intent(prompt: str) -> str | None:
    """Only intercept exact standalone read commands; leave other language to the model."""
    text = _normalize(prompt)
    # Preserve the previous narrowly scoped credential question follow-up.
    for separator in ("? ", "! "):
        first, sep, second = text.partition(separator)
        if sep and first in _CREDENTIAL_QUESTIONS and second in _IDENTITY_REQUESTS:
            return ACCOUNT_TOOL
    if text in _IDENTITY_REQUESTS:
        return ACCOUNT_TOOL
    playlist_text = text
    for prefix in ("can you ", "could you ", "would you "):
        if playlist_text.startswith(prefix):
            playlist_text = playlist_text[len(prefix):]
            break
    if playlist_text.removeprefix("please ") in _PLAYLIST_REQUESTS:
        return PLAYLIST_TOOL
    if text in _COUNT_REQUESTS:
        return COUNT_TOOL
    if text in _PLAYING_REQUESTS:
        return PLAYING_TOOL
    if recent_count(prompt) is not None:
        return RECENT_TOOL
    if top_artist_args(prompt) is not None:
        return TOP_ARTISTS_TOOL
    return None


def _playlist_url(value: Any) -> bool:
    prefix = "https://listenbrainz.org/playlist/"
    if not isinstance(value, str) or not value.startswith(prefix):
        return False
    identifier = value[len(prefix):]
    try:
        return str(UUID(identifier)) == identifier.lower()
    except ValueError:
        return False


def get_account_info(brainz: Any) -> dict:
    """Return only an allowlisted identity/status projection of the provider response."""
    configured = os.getenv("LISTENBRAINZ_USER", "").strip() or None
    if not os.getenv("LISTENBRAINZ_TOKEN", "").strip():
        return {"configured_username": configured, "authentication_status": "token_not_configured",
                "authenticated_username": None, "matches_configured_account": None}
    response = brainz.validate_listenbrainz_token()
    if not isinstance(response, dict) or type(response.get("valid")) is not bool:
        raise ValueError("ListenBrainz returned an invalid authentication response")
    verified = response.get("user_name") if response["valid"] else None
    if verified is not None and (not isinstance(verified, str) or not verified.strip()):
        raise ValueError("ListenBrainz returned an invalid account identity")
    # A malformed provider response must never echo a configured secret.
    token = os.getenv("LISTENBRAINZ_TOKEN", "")
    if token and any(token in v for v in (configured, verified) if isinstance(v, str)):
        raise ValueError("Credential-bearing account identity rejected")
    return {"configured_username": configured, "authentication_status": "valid" if response["valid"] else "invalid",
            "authenticated_username": verified,
            "matches_configured_account": (configured == verified if configured and verified else None)}


def action(name: str, arguments: dict) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}}


def _line(value: Any) -> str:
    # Titles and usernames are data, not instructions. Flatten control characters
    # and redact configured token values in the human-facing rendering.
    value = str(value)
    token = os.getenv("LISTENBRAINZ_TOKEN", "")
    if token:
        value = value.replace(token, "[redacted]")
    return "".join(" " if ord(char) < 32 or ord(char) == 127 else char
                   for char in value).strip()[:500]


def _answer(tool: str, result: dict) -> tuple[str, bool, list[str]]:
    if result.get("ok") is not True:
        category = result.get("error_category")
        category = category if category in {"input", "resource", "fatal", "transient"} else "unknown"
        return (f"The ListenBrainz {tool} read failed ({category}). "
                "This alone does not establish missing or invalid credentials.", False, [])
    data = result.get("data")
    if not isinstance(data, dict):
        return "ListenBrainz returned an unexpected response; account access could not be established.", False, []
    if tool == ACCOUNT_TOOL:
        configured = data.get("configured_username")
        verified = data.get("authenticated_username")
        status = data.get("authentication_status")
        lines = [f"Configured ListenBrainz username: {_line(configured)}." if configured else "LISTENBRAINZ_USER is not configured."]
        if status == "valid" and verified:
            lines.append(f"ListenBrainz confirmed the token is valid for {_line(verified)}.")
            if data.get("matches_configured_account") is False:
                lines.append("The authenticated account differs from the configured username; check your .env configuration.")
            return "\n".join(lines), data.get("matches_configured_account") is not False, []
        if status == "valid":
            lines.append("ListenBrainz confirmed the token is valid but did not return an account identity.")
        elif status == "invalid":
            lines.append("ListenBrainz reported the configured token is invalid.")
        elif status == "token_not_configured":
            lines.append("LISTENBRAINZ_TOKEN is not configured; live authentication was not attempted.")
        else:
            lines.append("Authentication status could not be established.")
        return "\n".join(lines), False, []
    if tool == TOP_ARTISTS_TOOL:
        username, period = data.get("username"), data.get("time_range")
        rows = data.get("artists")
        if not isinstance(username, str) or not username.strip() or not isinstance(period, str):
            return "ListenBrainz returned incomplete artist statistics.", False, []
        url = f"https://api.listenbrainz.org/1/stats/user/{quote(username, safe='')}/artists?range={quote(period, safe='')}"
        if data.get("available") is False:
            return (f"ListenBrainz has not calculated artist statistics for {_line(username)} ({_line(period)}). "
                    "I cannot establish a ranking for this period.", False, [url])
        if data.get("available") is not True or not isinstance(rows, list) or any(
                not isinstance(row, dict) or not isinstance(row.get("artist_name"), str)
                or type(row.get("listen_count")) is not int or row["listen_count"] < 0 for row in rows):
            return "ListenBrainz returned invalid artist statistics.", False, []
        lines = [f"ListenBrainz reports {len(rows)} ranked artists for {_line(username)} ({_line(period)}):"]
        lines.extend(f"{i}. {_line(row['artist_name'])} — {row['listen_count']:,} listens" for i, row in enumerate(rows, 1))
        lines.append("These are ListenBrainz's precomputed statistics, not a live count of all scrobbles.")
        return "\n".join(lines), True, [url]
    if tool in {COUNT_TOOL, PLAYING_TOOL, RECENT_TOOL}:
        username = data.get("username")
        if not isinstance(username, str) or not username.strip():
            return "ListenBrainz did not return an account identity.", False, []
        suffix = {COUNT_TOOL: "listen-count", PLAYING_TOOL: "playing-now", RECENT_TOOL: "listens"}[tool]
        url = f"https://api.listenbrainz.org/1/user/{quote(username, safe='')}/{suffix}"
        if tool == COUNT_TOOL:
            count = data.get("count")
            if type(count) is not int or count < 0:
                return "ListenBrainz returned an invalid listen count.", False, []
            return f"ListenBrainz reports {count:,} total listens for {_line(username)}.", True, [url]
        if tool == RECENT_TOOL:
            rows = data.get("listens")
            if not isinstance(rows, list) or any(not isinstance(row, dict) or any(
                not isinstance(row.get(k), str) or not row[k].strip() for k in ("title", "artist")
            ) for row in rows):
                return "ListenBrainz returned invalid listening history.", False, []
            lines = [f"ListenBrainz returned {len(rows)} recent listens for {_line(username)}:"]
            lines.extend(f"{i}. {_line(row['title'])} — {_line(row['artist'])}"
                         for i, row in enumerate(rows, 1))
            return "\n".join(lines), True, [url]
        playing, row = data.get("playing_now"), data.get("listen")
        if playing is False and row is None:
            return (f"ListenBrainz reports no current playback for {_line(username)}. "
                    "The listening client may not submit playing-now updates.", True, [url])
        if playing is True and isinstance(row, dict) and all(
            isinstance(row.get(k), str) and row[k].strip() for k in ("title", "artist")
        ):
            return (f"ListenBrainz reports that {_line(username)} is currently playing "
                    f"{_line(row['title'])} — {_line(row['artist'])}.", True, [url])
        return "ListenBrainz returned invalid current playback data.", False, []
    rows = data.get("playlists")
    if not isinstance(rows, list):
        return "ListenBrainz returned unexpected playlist data; no playlist listing can be established.", False, []
    if not rows:
        return "The playlist read succeeded, but no playlists were returned in the examined page (up to 25 entries).", True, []
    lines = [f"ListenBrainz playlist retrieval succeeded. Returned {len(rows)} playlist(s):"]
    urls = []
    for row in rows:
        playlist = row.get("playlist", row) if isinstance(row, dict) else {}
        if not isinstance(playlist, dict):
            playlist = {}
        lines.append(f"- {_line(playlist.get('title') or 'Untitled playlist')}")
        identifier = playlist.get("identifier")
        if _playlist_url(identifier):
            urls.append(identifier)
    lines.append("Only the first 25 playlist metadata entries were examined; this is not a complete account inventory.")
    return "\n".join(lines), True, urls


def account_chat(tool: str, evidence: list[dict], schemas: list[dict], *, prompt: str = "") -> dict:
    """One read, then deterministic final_answer. The existing loop owns budgets."""
    if tool not in {ACCOUNT_TOOL, PLAYLIST_TOOL, COUNT_TOOL, PLAYING_TOOL, RECENT_TOOL, TOP_ARTISTS_TOOL}:
        raise ValueError("Unsupported account read")
    allowed = {schema.get("name") for schema in schemas}
    previous = next((entry["result"] for entry in reversed(evidence) if entry.get("tool") == tool), None)
    if previous is None and tool in allowed:
        if tool == RECENT_TOOL:
            count = recent_count(prompt)
            if count is None:
                return action("final_answer", {"status": "answered_low_confidence", "answer": "A bounded recent-listen count is required.", "confidence": "low", "sources": []})
            return action(tool, {"count": count})
        if tool == TOP_ARTISTS_TOOL:
            args = top_artist_args(prompt)
            if args is None:
                return action("final_answer", {"status": "answered_low_confidence", "answer": "A bounded ranking and explicit statistics period are required.", "confidence": "low", "sources": []})
            return action(tool, args)
        return action(tool, {"limit": 25} if tool == PLAYLIST_TOOL else {})
    answer, ok, sources = _answer(tool, previous or {"ok": False, "error_category": "resource"})
    return action("final_answer", {"status": "answered" if ok else "answered_low_confidence",
                                   "answer": answer, "confidence": "high" if ok else "low", "sources": sources})

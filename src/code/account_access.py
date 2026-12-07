"""Bounded, read-only configured-account operations; no credential disclosure."""
from __future__ import annotations

import os
import re
from typing import Any

ACCOUNT_TOOL = "get_account_info"
PLAYLIST_TOOL = "find_playlists"
ACCOUNT_SCHEMA = {
    "name": ACCOUNT_TOOL,
    "description": ("Read the configured ListenBrainz username and verify the configured token "
                    "with ListenBrainz. Returns account identity and authentication status, never the token. "
                    "Use for questions about the user's own username, account access or credentials. Read-only."),
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
}


def account_read_intent(prompt: str) -> str | None:
    """Only recognize unambiguous, standalone own-account reads.

    Full-string matches intentionally exclude multi-part requests, writes, third-party
    accounts, hypothetical questions, and requests with additional constraints.
    The general agent handles those requests.
    """
    text = re.sub(r"\s+", " ", prompt.strip().casefold().replace("’", "'"))
    text = re.sub(r"^(?:hello|hi|hey)(?:\s+encore)?[,!:.]?\s+", "", text)
    text = re.sub(r"^please\s+", "", text)
    text = re.sub(r"\s+please[.?!]*$", "", text).rstrip(".?! ")
    if re.fullmatch(r"(?:why (?:don't|dont|do not) you have (?:the )?(?:correct )?credentials[?!]\s*)?"
                    r"(?:what(?:'s| is|s) my (?:listenbrainz )?(?:user ?name|account name)|"
                    r"(?:show|tell) me my (?:listenbrainz )?user ?name|"
                    r"(?:which|what) listenbrainz account (?:am i using|are you using)|"
                    r"(?:check|verify|validate) my listenbrainz (?:account|credentials|authentication)|"
                    r"(?:is my listenbrainz token valid|are my listenbrainz credentials valid))", text):
        return ACCOUNT_TOOL
    if re.fullmatch(r"(?:(?:can|could|would) you\s+)?(?:please\s+)?"
                    r"(?:view|list|show(?: me)?|find|display|retrieve|see)\s+"
                    r"(?:my (?:listenbrainz )?playlists|(?:the |my )?playlists (?:on|in|from) my listenbrainz account)", text):
        return PLAYLIST_TOOL
    return None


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
    return re.sub(r"[\x00-\x1f\x7f]", " ", value).strip()[:500]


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
        if isinstance(identifier, str) and re.fullmatch(r"https://listenbrainz\.org/playlist/[0-9a-fA-F-]{36}", identifier):
            urls.append(identifier)
    lines.append("Only the first 25 playlist metadata entries were examined; this is not a complete account inventory.")
    return "\n".join(lines), True, urls


def account_chat(tool: str, evidence: list[dict], schemas: list[dict]) -> dict:
    """One read, then deterministic final_answer. The existing loop owns budgets."""
    if tool not in {ACCOUNT_TOOL, PLAYLIST_TOOL}:
        raise ValueError("Unsupported account read")
    allowed = {schema.get("name") for schema in schemas}
    previous = next((entry["result"] for entry in reversed(evidence) if entry.get("tool") == tool), None)
    if previous is None and tool in allowed:
        return action(tool, {"limit": 25} if tool == PLAYLIST_TOOL else {})
    answer, ok, sources = _answer(tool, previous or {"ok": False, "error_category": "resource"})
    return action("final_answer", {"status": "answered" if ok else "answered_low_confidence",
                                   "answer": answer, "confidence": "high" if ok else "low", "sources": sources})

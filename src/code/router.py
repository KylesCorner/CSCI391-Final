"""Validated routing foundation; the original Lab 4 router is not in this rewrite."""
from enum import StrEnum


class Domain(StrEnum):
    CATALOG = "catalog"
    LISTENING = "listening"
    HISTORY = "history"
    GENERAL = "general"


def validate_route(value: str) -> Domain:
    try:
        return Domain(value)
    except (ValueError, TypeError):
        return Domain.GENERAL


def route(prompt: str) -> Domain:
    text = prompt.casefold()
    if any(word in text for word in ("history", "on this day", "biography", "wikipedia", "explain", "context")):
        return Domain.HISTORY
    if any(word in text for word in ("listenbrainz", "my listens", "my tastes")):
        return Domain.LISTENING
    if any(word in text for word in ("recording", "musicbrainz", "mbid")):
        return Domain.CATALOG
    return Domain.GENERAL

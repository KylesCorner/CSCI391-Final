"""Versioned wire contracts: bounded public biography evidence and derived matches; no raw listening data."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    version: Literal[1] = 1


RunID = Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
Nonempty = Annotated[str, Field(min_length=1, max_length=512)]
Stage = Literal["research", "matching", "curation"]


class Request(WireModel):
    run_id: RunID
    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=31)
    count: int = Field(ge=1, le=25)
    genre: Literal["jazz"] | None = None
    personalized: bool = False
    playlist: bool = False
    kinds: tuple[Literal["births", "deaths"], ...] = ("births", "deaths")

    @model_validator(mode="after")
    def valid_date(self):
        date(2024, self.month, self.day)
        if not self.kinds or len(set(self.kinds)) != len(self.kinds):
            raise ValueError("invalid event kinds")
        return self


class HistoricalEvent(WireModel):
    artist: Nonempty
    event_date: date
    kind: Literal["births", "deaths"]
    source_url: Annotated[str, Field(pattern=r"^https://en\.wikipedia\.org/wiki/[^\s?#]+$")]


class BiographyCandidate(WireModel):
    """A source-bound public biography and proposed date, not a certified event."""
    event: HistoricalEvent
    texts: tuple[Annotated[str, Field(max_length=65536)], ...] = Field(max_length=32)
    feed_extract: Annotated[str, Field(max_length=65536)] | None = None
    description: Annotated[str, Field(max_length=4096)] | None = None

    @model_validator(mode="after")
    def source_bound(self):
        def norm(text):
            return ' '.join(text.replace('_', ' ').casefold().split())
        path = urlsplit(self.event.source_url).path
        if norm(unquote(path[len('/wiki/'):])) != norm(self.event.artist):
            raise ValueError("candidate article identity mismatch")
        if self.feed_extract is not None and self.feed_extract not in self.texts:
            raise ValueError("missing consulted article extract")
        if sum(map(len, self.texts)) > 131072:
            raise ValueError("candidate evidence exceeds bound")
        return self


class RecordingMatch(WireModel):
    event: HistoricalEvent
    artist_mbid: UUID
    recording_mbid: UUID
    title: Nonempty
    credit: Nonempty
    structured_date: bool = False
    band_mbid: UUID | None = None
    band_name: Nonempty | None = None

    @model_validator(mode="after")
    def band_fields(self):
        if (self.band_mbid is None) != (self.band_name is None) or self.band_mbid == self.artist_mbid:
            raise ValueError("invalid band association")
        return self


class ResearchMessage(WireModel):
    run_id: RunID
    stage: Literal["research"] = "research"
    events: tuple[HistoricalEvent, ...] = Field(max_length=30)
    candidates: tuple[BiographyCandidate, ...] = Field(default=(), max_length=30)

    @model_validator(mode="after")
    def unique_events(self):
        keys = [(e.artist.casefold(), e.event_date, e.kind) for e in self.events]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate historical events")
        candidate_keys = [(c.event.artist.casefold(), c.event.event_date, c.event.kind) for c in self.candidates]
        if len(candidate_keys) != len(set(candidate_keys)):
            raise ValueError("duplicate biography candidates")
        return self


class MatchingMessage(WireModel):
    run_id: RunID
    stage: Literal["matching"] = "matching"
    matches: tuple[RecordingMatch, ...] = Field(max_length=30)

    @model_validator(mode="after")
    def unique_recordings(self):
        ids = [m.recording_mbid for m in self.matches]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate recording MBIDs")
        return self


class TasteEvidence(WireModel):
    recording_mbid: UUID
    kind: Literal["direct", "genre"]
    genres: tuple[Nonempty, ...] = Field(default=(), max_length=25)
    supporters: int = Field(default=0, ge=0, le=3)

    @model_validator(mode="after")
    def supported_kind(self):
        if self.kind == "genre" and (not self.genres or not self.supporters):
            raise ValueError("genre match lacks shared labels or supporter count")
        if self.kind == "direct" and (self.genres or self.supporters):
            raise ValueError("direct match cannot carry genre evidence")
        return self


class CurationMessage(WireModel):
    run_id: RunID
    stage: Literal["curation"] = "curation"
    recording_mbids: tuple[UUID, ...] = Field(max_length=25)
    personalization: Literal["not_requested", "applied", "partial", "unavailable"]
    taste: tuple[TasteEvidence, ...] = Field(default=(), max_length=25)

    @model_validator(mode="after")
    def unique_recordings(self):
        if len(self.recording_mbids) != len(set(self.recording_mbids)):
            raise ValueError("duplicate curated MBIDs")
        ids = [t.recording_mbid for t in self.taste]
        if len(ids) != len(set(ids)) or not set(ids) <= set(self.recording_mbids):
            raise ValueError("invalid taste evidence membership")
        if ids and self.personalization not in {"applied", "partial"}:
            raise ValueError("invalid taste evidence status")
        if self.personalization == "partial" and not 0 < len(ids) < len(self.recording_mbids):
            raise ValueError("invalid partial personalization")
        if self.personalization == "applied" and (not ids or set(ids) != set(self.recording_mbids)):
            raise ValueError("incomplete applied personalization")
        return self


MESSAGES = {"research": ResearchMessage, "matching": MatchingMessage,
            "curation": CurationMessage}


class ResearchInput(WireModel):
    request: Request


class MatchingInput(WireModel):
    request: Request
    research: ResearchMessage


class CurationInput(WireModel):
    request: Request
    matching: MatchingMessage


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    tool: Nonempty
    arguments: dict

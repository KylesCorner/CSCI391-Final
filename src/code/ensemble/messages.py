"""Versioned wire contracts. Payloads contain derived evidence, not raw provider data."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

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
    count: int = Field(ge=1, le=10)
    genre: Literal["jazz"] | None = None
    personalized: bool = False

    @model_validator(mode="after")
    def valid_date(self):
        date(2024, self.month, self.day)
        return self


class HistoricalEvent(WireModel):
    artist: Nonempty
    event_date: date
    kind: Literal["births", "deaths"]
    source_url: Annotated[str, Field(pattern=r"^https://en\.wikipedia\.org/wiki/[^\s?#]+$")]


class RecordingMatch(WireModel):
    event: HistoricalEvent
    artist_mbid: UUID
    recording_mbid: UUID
    title: Nonempty
    credit: Nonempty


class ResearchMessage(WireModel):
    run_id: RunID
    stage: Literal["research"] = "research"
    events: tuple[HistoricalEvent, ...] = Field(max_length=30)

    @model_validator(mode="after")
    def unique_events(self):
        keys = [(e.artist.casefold(), e.event_date, e.kind) for e in self.events]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate historical events")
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


class CurationMessage(WireModel):
    run_id: RunID
    stage: Literal["curation"] = "curation"
    recording_mbids: tuple[UUID, ...] = Field(max_length=10)
    personalization: Literal["not_requested", "applied", "unavailable"]

    @model_validator(mode="after")
    def unique_recordings(self):
        if len(self.recording_mbids) != len(set(self.recording_mbids)):
            raise ValueError("duplicate curated MBIDs")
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

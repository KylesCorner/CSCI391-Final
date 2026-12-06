"""Trusted, versioned procedural prompts; never load from user memory or CWD."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

PROMPT_ROOT = Path(__file__).resolve().parents[2] / "prompts"
PROMPT_VERSIONS = {"system": "system_v2", "history": "history_v1", "cloud": "cloud_v1"}
MAX_PROMPT_BYTES = 32_768


@dataclass(frozen=True)
class ProceduralPrompt:
    version: str
    text: str
    source: str
    reason: str | None = None

    def provenance(self) -> dict:
        return {"version": self.version, "source": self.source,
                "sha256": sha256(self.text.encode("utf-8")).hexdigest(),
                "fallback_reason": self.reason}


def load_prompt(kind: str, fallback: str, *, root: Path | None = None) -> ProceduralPrompt:
    """Load one allowlisted prompt; retain the existing core instructions.

    The root override is for tests/explicit trusted application composition,
    not an LLM tool argument. A file may extend the core but cannot replace it
    accidentally. File contents are trusted developer configuration, not a
    security boundary; the executor still enforces authorization and budgets.
    """
    version = PROMPT_VERSIONS[kind]
    path = (PROMPT_ROOT if root is None else Path(root)) / f"{version}.md"
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_PROMPT_BYTES + 1)
    except FileNotFoundError:
        return ProceduralPrompt(version, fallback, "bundled", "missing")
    except OSError:
        return ProceduralPrompt(version, fallback, "bundled", "unreadable")
    if len(raw) > MAX_PROMPT_BYTES:
        return ProceduralPrompt(version, fallback, "bundled", "too_large")
    try:
        body = raw.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return ProceduralPrompt(version, fallback, "bundled", "invalid_encoding")
    core = fallback.rstrip()
    normalized = body.rstrip()
    if not normalized or "\x00" in body or not (normalized == core or normalized.startswith(core + "\n")):
        return ProceduralPrompt(version, fallback, "bundled", "core_mismatch")
    return ProceduralPrompt(version, normalized + "\n", "versioned_file")


def load_prompts(*, system: str, history: str, cloud: str, root: Path | None = None) -> dict[str, ProceduralPrompt]:
    return {kind: load_prompt(kind, fallback, root=root)
            for kind, fallback in (("system", system), ("history", history), ("cloud", cloud))}

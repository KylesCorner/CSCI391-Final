"""Minimal append-only per-session trace. Never stores tool content or raw text inputs."""
import json
import time
from pathlib import Path
from uuid import uuid4


class Trace:
    def __init__(self, directory: Path | str = "traces"):
        self.run_id = uuid4().hex
        self.path = Path(directory) / f"{self.run_id}.jsonl"

    def emit(self, event: str, **fields) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"event": event, "run_id": self.run_id,
                                     "timestamp": time.time(), **fields}) + "\n")


def sanitized_arguments(arguments):
    # Values may contain credentials or private listening data, even in titles.
    if not isinstance(arguments, dict):
        return "[invalid arguments]"
    return {key: value if type(value) in (int, float, bool) else "[redacted]"
            for key, value in arguments.items()
            if key in {"query", "title", "limit", "count", "topic_within_article"}}


"""Wikipedia MCP tools and music history for Encore."""

from __future__ import annotations

import asyncio
import json
import os
import sys

from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from dotenv import load_dotenv
from mcp_client import WikipediaMCP, ALLOWLIST, decode as _decode
from tool_result import failure
from provider_retry import RetryCooldown, RetryPolicy, read_json


ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")

LAUNCHER = Path(__file__).with_name(
    "wikipedia_mcp_launcher.py"
)


# --------------------------------------------------
# Agent tool definitions
# --------------------------------------------------

SPECS = [
    (
        "wikipedia_music_on_this_day",
        "Find music-related events, births, and deaths "
        "for a calendar date. Do not use this when a verified historical date is required without further source checks.",
        {
            "month": "integer",
            "day": "integer",
            "limit": "integer",
        },
        [],
    ),
]


def tool_definitions() -> list[dict[str, Any]]:
    """Provider-neutral tool schemas for Encore."""

    return [
        {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {
                    key: {"type": kind}
                    for key, kind in fields.items()
                },
                "required": required,
                "additionalProperties": False,
            },
        }
        for name, description, fields, required in SPECS
    ]


def _text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"{name} must be nonempty text"
        )
    return value.strip()


def _limit(value: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 1 <= value <= 10
    ):
        raise ValueError(
            "limit/count must be an integer from 1 to 10"
        )

    return value


# --------------------------------------------------
# Music history filtering
# --------------------------------------------------

from history_request import tokens, balance_feed

MUSIC_TERMS = frozenset("music musical musician musicians composer composers singer singers songwriter song album concert jazz blues rock pop rap band orchestra opera symphony guitarist pianists pianist violinist drummer clarinetist trumpeter saxophonist conductor recording vocalist bassist rapper cellist percussionist flutist organist trombonist keyboardist".split())


def _music_terms(text):
    words = set(tokens(text))
    return bool(words & MUSIC_TERMS or {"hip", "hop"} <= words)


class WikipediaTools:
    """Wikipedia tools with BrainzTools-compatible dispatch."""

    def __init__(self, timeout: float = 30.0, *, trace=None, session_factory=None):
        self.timeout = timeout
        self.retry_trace = trace
        self.retry_policy = RetryPolicy()
        self.retry_cooldown = RetryCooldown()
        self.mcp = WikipediaMCP(self._server_params, timeout=timeout, trace=trace,
                                session_factory=session_factory)

        contact = os.getenv(
            "MUSICBRAINZ_CONTACT", ""
        ).strip()

        agent = os.getenv(
            "WIKIPEDIA_USER_AGENT", ""
        ).strip()

        if not agent:
            agent = (
                f"Encore/0.1 ({contact})"
                if contact
                else "Encore/0.1 (music research)"
            )

        self._http = httpx.Client(
            timeout=timeout,
            headers={
                "User-Agent": agent,
                "Accept": "application/json",
            },
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> WikipediaTools:
        return self

    def __exit__(self, *_args: object) -> None:
        self.close()

    # --------------------------------------------------
    # MCP server connection
    # --------------------------------------------------

    @staticmethod
    def _server_params() -> Any:
        from mcp import StdioServerParameters

        if not LAUNCHER.is_file():
            raise RuntimeError(
                f"Missing Wikipedia launcher: {LAUNCHER}"
            )

        # Pass only the environment values the MCP
        # process needs. Do not forward the OpenAI key.
        allowed = {
            "PATH", "LANG", "LC_ALL",
            "VIRTUAL_ENV",
            "WIKIPEDIA_USER_AGENT",
            "WIKIPEDIA_LANGUAGE",
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
            "http_proxy", "https_proxy", "no_proxy",
        }

        safe_env = {
            key: value
            for key, value in os.environ.items()
            if key in allowed
        }
        if not safe_env.get("WIKIPEDIA_USER_AGENT"):
            contact = os.getenv("MUSICBRAINZ_CONTACT", "").strip()
            if contact:
                safe_env["WIKIPEDIA_USER_AGENT"] = f"Encore/0.1 ({contact})"
        safe_env["PYTHON_DOTENV_DISABLED"] = "1"

        return StdioServerParameters(
            command=sys.executable,
            args=[
                str(LAUNCHER),
                "--transport",
                "stdio",
                "--language",
                os.getenv("WIKIPEDIA_LANGUAGE", "en"),
                "--log-level",
                "ERROR",
            ],
            env=safe_env,
        )

    async def _mcp(
        self,
        tool: str,
        args: dict[str, Any],
    ) -> Any:
        return await self.mcp.call(tool, args)

    async def _discover(self) -> list[str]:
        await self.mcp.discover()
        return list(self.mcp.schemas)

    def list_server_tools(self) -> list[str]:
        return asyncio.run(self._discover())

    def discovered_definitions(self) -> list[dict[str, Any]]:
        """Only runtime-discovered remote tools plus the separate local date helper."""
        return asyncio.run(self.mcp.discover()) + tool_definitions()

    # --------------------------------------------------
    # Wikipedia research tools
    # --------------------------------------------------

    def wikipedia_search(
        self,
        query: str,
        limit: int = 5,
    ) -> dict[str, Any]:

        query = _text(query, "query")

        result = asyncio.run(
            self._mcp(
                "search_wikipedia",
                {
                    "query": query,
                    "limit": _limit(limit),
                },
            )
        )

        return {
            "query": query,
            "source": "Wikipedia MCP",
            "result": result,
        }

    def wikipedia_summary(
        self,
        title: str,
    ) -> dict[str, Any]:

        title = _text(title, "title")

        result = asyncio.run(
            self._mcp(
                "get_summary",
                {"title": title},
            )
        )

        return {
            "title": title,
            "source_url": self._url(title),
            "result": result,
        }

    def wikipedia_facts(
        self,
        title: str,
        count: int = 5,
        topic_within_article: str = "",
    ) -> dict[str, Any]:

        title = _text(title, "title")

        args: dict[str, Any] = {
            "title": title,
            "count": _limit(count),
        }

        if topic_within_article:
            args["topic_within_article"] = _text(
                topic_within_article,
                "topic_within_article",
            )

        result = asyncio.run(
            self._mcp(
                "extract_key_facts",
                args,
            )
        )

        return {
            "title": title,
            "source_url": self._url(title),
            "result": result,
        }

    def wikipedia_sections(
        self,
        title: str,
    ) -> dict[str, Any]:

        title = _text(title, "title")

        result = asyncio.run(
            self._mcp(
                "get_sections",
                {"title": title},
            )
        )

        return {
            "title": title,
            "result": result,
        }

    @staticmethod
    def _url(title: str) -> str:
        return (
            "https://en.wikipedia.org/wiki/"
            + quote(
                title.replace(" ", "_"),
                safe="()",
            )
        )

    # --------------------------------------------------
    # Music On This Day
    # --------------------------------------------------

    def wikipedia_music_on_this_day(
        self,
        month: int | None = None,
        day: int | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:

        limit = _limit(limit)

        now = datetime.now(
            ZoneInfo(
                os.getenv(
                    "WIKIPEDIA_TIMEZONE",
                    "UTC",
                )
            )
        ).date()

        month = now.month if month is None else month
        day = now.day if day is None else day

        if (
            isinstance(month, bool)
            or isinstance(day, bool)
            or not isinstance(month, int)
            or not isinstance(day, int)
        ):
            raise ValueError(
                "month/day must be integers"
            )

        # Leap-year validation permits February 29.
        date(2024, month, day)

        url = (
            "https://en.wikipedia.org/api/rest_v1/"
            f"feed/onthisday/all/{month:02d}/{day:02d}"
        )

        feed = read_json(lambda: self._http.get(url), provider="Wikipedia",
                         trace=getattr(self, "retry_trace", None),
                         policy=getattr(self, "retry_policy", None),
                         timeout_seconds=self.timeout, expected_type=dict,
                         cooldown=getattr(self, "retry_cooldown", None))

        matches: list[dict[str, Any]] = []
        seen: set[tuple[Any, ...]] = set()

        for kind in ("births", "deaths", "selected", "events"):

            for event in feed.get(kind, []):

                if not isinstance(event, dict):
                    continue

                description = event.get("text") or ""
                pages = event.get("pages") or []

                descriptions = " ".join(
                    page.get("description") or ""
                    for page in pages[:2]
                )

                if not _music_terms(description + " " + descriptions):
                    continue

                identity = (kind if kind in {"births", "deaths"} else "general", event.get("year"), description)

                if identity in seen:
                    continue

                seen.add(identity)

                article = next(
                    (
                        page
                        for page in pages
                        if page.get("title")
                    ),
                    {},
                )

                article_url = (
                    (article.get("content_urls") or {})
                    .get("desktop", {})
                    .get("page")
                )

                matches.append({
                    "type": kind,
                    "year": event.get("year"),
                    "event": description,
                    "article": {
                        "title": (
                            article.get("title") or ""
                        ).replace("_", " "),
                        "url": article_url,
                        "description": (article.get("description") or "")[:180],
                        "summary": (
                            article.get("extract") or ""
                        )[:500],
                    },
                })

        # Preserve both anniversary categories under a shared result cap.
        selected = balance_feed(matches, limit)
        # One bounded feed read supplies a small reserve, not extra HTTP calls.
        # Reserve entries carry identity hints only; biographies must still be read.
        reserve = [row for row in balance_feed(matches, min(len(matches), limit + 10))
                   if row not in selected and row['type'] in {'births', 'deaths'}][:10]
        reserve = [{**row, 'event': row['event'][:180],
                    'article': {**row['article'], 'summary': row['article']['summary'][:250]}}
                   for row in reserve]

        return {
            "month": month,
            "day": day,
            "requested": limit,
            "returned": min(
                limit,
                len(matches),
            ),
            "matches": selected,
            "reserve_candidates": reserve,
            "candidate_count": len(matches),
            "candidate_counts_by_type": {kind: sum(r["type"] == kind for r in matches) for kind in ("births", "deaths", "events", "selected")},
            "source": url,
            "filter": (
                "Keyword heuristic; verify relevance "
                "and historical claims"
            ),
        }

    # --------------------------------------------------
    # Encore agent dispatcher
    # --------------------------------------------------

    def execute_tool(
        self,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute only registered Wikipedia tools."""

        allowed = {
            item[0]
            for item in SPECS
        } | {alias for alias, _ in ALLOWLIST.values()}

        if name not in allowed:
            return {"ok": False, "tool": name, "error": "Unknown tool", "error_category": "input"}

        if not isinstance(arguments, dict):
            return {
                "ok": False,
                "tool": name,
                "error": (
                    "Arguments must be an object"
                ),
                "error_category": "input",
            }

        try:
            result = getattr(
                self,
                name,
            )(**arguments)

            return {
                "ok": True,
                "tool": name,
                "data": result,
            }

        except Exception as exc:
            return failure(name, exc)

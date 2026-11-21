
"""Launch wikipedia-mcp with Encore's identifying User-Agent.

Compatibility shim for wikipedia-mcp 2.0.1.
Remove once upstream supports configuring User-Agent.
"""

import os
from importlib.metadata import version

# The upstream __main__ calls load_dotenv(). Environment filtering alone is
# insufficient when that function can rediscover Encore's project .env.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
if version("wikipedia-mcp") != "2.0.1":
    raise RuntimeError("Review launcher compatibility before changing wikipedia-mcp")

import wikipediaapi
import requests
from wikipedia_mcp.wikipedia_client import WikipediaClient


_original_init = WikipediaClient.__init__


def _encore_init(self, *args, **kwargs):
    _original_init(self, *args, **kwargs)

    contact = os.getenv("MUSICBRAINZ_CONTACT", "").strip()

    user_agent = os.getenv(
        "WIKIPEDIA_USER_AGENT", ""
    ).strip()

    if not user_agent:
        if not contact:
            raise RuntimeError(
                "Set WIKIPEDIA_USER_AGENT or "
                "MUSICBRAINZ_CONTACT in .env"
            )

        user_agent = f"Encore/0.1 ({contact})"

    # Used by the MCP client's requests-based API calls.
    self.user_agent = user_agent

    # Used by wikipedia-api for article retrieval.
    self.wiki = wikipediaapi.Wikipedia(
        user_agent=user_agent,
        language=self.base_language,
        extract_format=wikipediaapi.ExtractFormat.WIKI,
        timeout=20,
        max_retries=0,
    )


WikipediaClient.__init__ = _encore_init


def _guard(operation):
    """Preserve typed failures rather than upstream's empty-success fallbacks."""
    def guarded(self, *args, **kwargs):
        try:
            return operation(self, *args, **kwargs)
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            category = "transient" if status in {429, 500, 502, 503, 504} else "fatal"
            raise RuntimeError(f"ENCORE_{category.upper()}: Wikipedia HTTP failure") from None
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            raise RuntimeError("ENCORE_TRANSIENT: Wikipedia network failure") from None
        except (wikipediaapi.WikiHttpTimeoutError, wikipediaapi.WikiConnectionError,
                wikipediaapi.WikiRateLimitError):
            raise RuntimeError("ENCORE_TRANSIENT: Wikipedia network failure") from None
        except wikipediaapi.WikiHttpError as exc:
            category = "transient" if getattr(exc, "status_code", 0) >= 500 else "fatal"
            raise RuntimeError(f"ENCORE_{category.upper()}: Wikipedia HTTP failure") from None
        except Exception as exc:
            if str(exc).startswith("ENCORE_"):
                raise
            raise RuntimeError("ENCORE_FATAL: Wikipedia retrieval failure") from None
    return guarded


@_guard
def _search(self, query, limit=10):
    # One HTTP attempt: retries belong to Encore's read-only MCP boundary.
    response = requests.get(self.api_url, headers=self._get_request_headers(),
        params=self._add_variant_to_params({"action": "query", "format": "json",
            "list": "search", "srsearch": query, "srlimit": limit}), timeout=20)
    response.raise_for_status()
    data = response.json()
    if data.get("error"):
        raise RuntimeError("ENCORE_FATAL: Wikipedia API error")
    return data["query"]["search"]


def _page(self, title):
    page = self.wiki.page(title)
    if not page.exists():
        raise RuntimeError("ENCORE_INPUT: Wikipedia article does not exist")
    return page


@_guard
def _summary(self, title):
    return _page(self, title).summary


@_guard
def _sections(self, title):
    return self._extract_sections(_page(self, title).sections)


@_guard
def _facts(self, title, topic_within_article=None, count=5):
    page = _page(self, title)
    text = page.summary
    if topic_within_article:
        def find(sections):
            for section in sections:
                if section.title.casefold() == topic_within_article.casefold():
                    return section.text
                nested = find(section.sections)
                if nested:
                    return nested
            return None
        text = find(page.sections) or text
    return [sentence.strip() + "." for sentence in text.split(".") if sentence.strip()][:count]


WikipediaClient.search = _search
WikipediaClient.get_summary = _summary
WikipediaClient.get_sections = _sections
WikipediaClient.extract_facts = _facts


if __name__ == "__main__":
    from wikipedia_mcp.__main__ import main

    main()

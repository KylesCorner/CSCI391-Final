
"""Live smoke tests for the Encore LLM providers."""

import os
import sys
from pathlib import Path

import pytest
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env", override=True)

sys.path.insert(0, str(ROOT / "src" / "code"))

from llm import LLM  # noqa: E402


@pytest.mark.parametrize(
    ("provider", "run_flag"),
    [
        ("ollama", "RUN_OLLAMA_LIVE"),
        ("openai", "RUN_OPENAI_LIVE"),
    ],
)
def test_live_generation(provider: str, run_flag: str):
    if os.getenv(run_flag) != "1":
        pytest.skip(f"Set {run_flag}=1 for the live API test")

    llm = LLM(provider)

    result = llm.generate(
        "Reply with exactly the word OK.",
        system=(
            "You are testing an API connection. "
            "Answer very briefly."
        ),
    )

    assert result.strip(), f"{provider} returned no text"

    print(f"\n{provider} [{llm.model}] => {result!r}")

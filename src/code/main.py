import os
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError

# Load .env from the project root
ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env", override=True)

client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])

try:
    response = client.responses.create(
        model=os.getenv("OPENAI_MODEL", "gpt-6.2-sol"),
        reasoning={
            "effort": os.getenv("OPENAI_REASONING_EFFORT", "high")
        },
        input="Hello! Confirm the Encore API connection works.",
    )

    print("API connection successful!")
    print(response.output_text)

except OpenAIError as exc:
    print(f"OpenAI API error: {exc}")

# LLM Usage Documentation

This document describes how the LLM (Large Language Model) is used throughout the Encore project.

## Overview

The project uses a unified `LLM` class that supports two providers:
- **Ollama**: For local model inference using Ollama
- **OpenAI**: For cloud-based model inference using OpenAI's API

The LLM class abstracts the differences between these providers, allowing the rest of the application to use a consistent interface.

## LLM Class Implementation

Located in: `src/code/llm.py`

### Constructor
```python
def __init__(self, provider: Provider)
```

**Parameters:**
- `provider`: Either `"ollama"` or `"openai"`

**Configuration:**
- For Ollama:
  - Model defaults to `qwen3:8b` (can be overridden with `OLLAMA_MODEL` environment variable)
  - Base URL defaults to `http://100.90.170.73:11434` (can be overridden with `OLLAMA_BASE_URL` environment variable)
- For OpenAI:
  - Model defaults to `gpt-6-luna` (can be overridden with `OPENAI_MODEL` environment variable)
  - Uses API key from `OPENAI_API_KEY` environment variable

### Methods

#### generate(prompt, system=None)
Performs one-off text generation for either provider.

**Parameters:**
- `prompt`: The user prompt to send to the LLM
- `system`: Optional system prompt (default: None)

**Returns:** Generated text as a string

#### chat(messages, tools=None)
Multi-turn chat with optional function calling (Ollama only).

**Parameters:**
- `messages`: List of message dictionaries with role and content
- `tools`: Optional list of tool definitions for function calling

**Returns:** Dictionary containing the response data

## Usage in the Project

### In Agent Class (`src/code/agent.py`)

The `EncoreAgent` class uses two LLM instances:
1. **Local LLM**: Uses Ollama by default for local processing
2. **Cloud LLM**: Uses OpenAI when needed for complex reasoning

```python
# Local LLM (Ollama)
self.local = local if local is not None else LLM("ollama")

# Cloud LLM (OpenAI) - created only when needed
if self.cloud is None:
    self.cloud = LLM("openai")
```

### In Main Application

The main application creates an `EncoreAgent` instance and uses it to process user prompts:

```python
with EncoreAgent() as agent:
    result = agent.ask(
        " ".join(args.prompt), 
        deep=args.deep,
        allow_cloud=not args.local_only,
    )
```

### In Tests

Tests use the LLM class to verify API connectivity:

```python
llm = LLM(provider)
result = llm.generate("Reply with exactly the word OK.", system="You are testing an API connection.")
```

## Environment Variables

The following environment variables control LLM behavior:

| Variable | Description | Default |
|----------|-------------|---------|
| `OLLAMA_MODEL` | Ollama model name | `qwen3:8b` |
| `OLLAMA_BASE_URL` | Ollama server URL | `http://100.90.170.73:11434` |
| `OPENAI_MODEL` | OpenAI model name | `gpt-6-luna` |
| `OPENAI_API_KEY` | OpenAI API key | Required for OpenAI |
| `OPENAI_REASONING_EFFORT` | OpenAI reasoning effort level | (not set) |
| `OLLAMA_NUM_CTX` | Ollama context window size | `8192` |

## Testing

The project includes live smoke tests in `tests/test_llm_smoke.py` that verify connectivity to both LLM providers:

- Set `RUN_OLLAMA_LIVE=1` to test Ollama connection
- Set `RUN_OPENAI_LIVE=1` to test OpenAI connection

These tests ensure the LLM implementations work correctly with the configured endpoints.
# Encore

Local-first music research with MusicBrainz, ListenBrainz and Wikipedia MCP.

    uv sync
    uv run pytest -q
    uv run python src/code/agent.py --local-only --debug "Explain Django Reinhardt's musical history"
    uv run python src/code/agent.py --local-only --interactive

The default ReAct budget is 12 steps per turn. Use --max-steps to override it,
--json for structured results, and /clear in interactive mode to clear the
in-process conversation. See [execution design](docs/AGENT_EXECUTION.md).

Configure credentials and endpoints in the project-root .env; never commit it.
Public Wikipedia reads need an identifying WIKIPEDIA_USER_AGENT or
MUSICBRAINZ_CONTACT, not an access token. Live tests are explicit opt-in.

See [Wikipedia MCP review and operating policy](docs/MCP_CLIENT.md),
[milestones](docs/MILESTONES.md) and [documentation index](docs/README.md).

## Golden Rules

```{bash}
iuv run python src/code/agent.py \
    --local-only \
    --debug \
    --max-steps 25 \
    --max-tool-calls 35 \
    "What happened in music history on November 21? Give me two sourced events and related verified recordings."
```

```{bash}
uv run python src/code/agent.py \
    --local-only \
    --debug \
    --max-steps 25 \
    --max-tool-calls 35 \
    "Find music-history events on January 23 involving jazz musicians and connect one to a verified MusicBrainz recording."
```

```{bash}
uv run python src/code/agent.py \
    --local-only \
    --debug \
    --max-steps 25 \
    --max-tool-calls 35 \
    "Build an On This Day playlist based on my ListenBrainz tastes. Omit any event without a reliable date or recording match."
```

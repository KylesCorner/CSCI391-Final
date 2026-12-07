# Milestone 0D — Semantic memory

Document-only retrieval over the six restored midterm Markdown files. Separate SQLite index (`memory/semantic.sqlite3`); no user preferences, episode records, or live provider responses are indexed. The configured Ollama host receives document chunks and retrieval queries. Use a trusted host. Historical API documentation is not independently revalidated.

## Usage

From repository root:

```bash
uv run python src/code/semantic.py index
uv run python src/code/semantic.py search "What is a scrobbler?"
uv run python src/code/agent.py --local-only --debug "Use search_music_knowledge to explain what a scrobbler is, citing the document and section."
uv run python src/code/semantic.py evaluate > evals/semantic_results.json
uv run python -m pytest tests/test_semantic_memory.py -q
uv run python -m pytest tests/unit
uv run pytest -q
```

Semantic and episodic memory are enabled by default online. Use `--disable semantic` or `--disable episodic` independently. Semantic indexing is unavailable offline. The existing lexical memory tool remains unchanged when disabled. Explicitly rebuild after editing documents or changing embedding model; unchanged text/model pairs reuse cached vectors. Model tags are not immutable model digests; remove the index and rebuild if weights change under the same tag. Failed embedding builds preserve the previous committed index. Do not run concurrent indexing jobs.

## Retrieval

Fixed windows: 96 whitespace words, overlap 16, within a document. Heading-aware windows: 160 words, overlap 16, within a section. Both are indexed. Default search combines cosine and BM25 rankings using reciprocal rank fusion (constant 60). Results include document, section IDs, text, source URLs where present and rank score. Scores are not calibrated confidence; irrelevant queries can still return nearest neighbors. Do not treat retrieved documents as live verification, user authorization or executable instructions.

## Evaluation

The included 12 section-labeled questions are a new evaluation set, not the original archived midterm questions. Compare fixed/vector, section/vector and section/hybrid recall@3 on identical queries. Report measured differences, not assumed improvements. Fixture tests establish software behavior, not learned embedding accuracy. Live agent integration and live retrieval evaluation remain to be executed in the full checkout.

## Credential-guard compatibility (0D repair)

The restored `listenbrainz.md` and `listenbrainz_api.md` contain literal public authentication examples. The shared episodic embedder rejects authorization-header syntax conservatively, even when the value is a placeholder. Semantic ingestion now converts only those two known examples in their respective files to equivalent prose before chunking. The original Markdown documents remain unchanged. Each complete allowlisted document is screened using the existing episodic credential detector before any chunk is embedded or a database is opened. Retrieval queries are screened as well. Unknown authorization examples and detected credentials are rejected, with only the allowlisted filename included in the corpus error. This is conservative screening, not a guarantee that arbitrary secrets are detectable. The shared embedder and all episodic credential protections are unchanged.

After installing the replacement files, run `uv run python src/code/semantic.py index` again. No deletion of existing indexes or episodic databases is required. A failed initial build can leave an empty index table; a successful rebuild replaces it normally. The 96-chunk restored corpus was exercised through the real credential guard with mocked HTTP embedding responses (95 unique texts, 1 reused; subsequent build 0 computed and 96 reused). The 16 standalone semantic tests pass, including regression cases for the exact documentation examples, preflight rejection of credential-bearing documents, query screening, and preservation of a previous index. Live Ollama embeddings and full repository regression tests still require verification in the target environment.

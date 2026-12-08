# Final prompt provenance — supplement

The original changelog at [prompts/CHANGELOG.md](../prompts/CHANGELOG.md) is retained as evaluated. The regression harness fingerprints Markdown files under `prompts/`; editing the changelog there would change the recorded source fingerprint even if no inference instructions changed. This supplement is outside that tree and does not modify the evaluated prompts.

## Inventory at `f633c35`

| Prompt | Status / role |
|---|---|
| `prompts/system_v1.md` | Historical version; retained, inactive |
| `prompts/system_v2.md` | December 5 rewrite and examples; retained, superseded |
| `prompts/system_v3.md` | Active general system prompt; December 6 configured-account guidance |
| `prompts/history_v1.md` | Versioned historical workflow prompt |
| `prompts/cloud_v1.md` | Versioned eligible cloud synthesis prompt |
| `prompts/episodic_summary_v1.md` | Restored episode summarization prompt |
| `prompts/episodic_quality_v1.md` | Restored episode quality prompt |
| `prompts/ensemble/research.md` | Specialist local action selection for source-bound research |
| `prompts/ensemble/matching.md` | Specialist local action selection for catalog matching and verification |

The specialist prompt files were added during 6B, with subsequent 6E reconciliation of the historical matching scope. Do not claim their exact introduction dates or content changes beyond this recorded implementation history without inspecting Git history. The curation stage is deterministic evidence-based ranking, not a separately prompted LLM. The supervisor owns routing/rendering, and existing planner/validator policies remain in their implementation rather than pretending every role has a separate prompt file.

`src/code/procedural_memory.py` selects `system_v3`, `history_v1` and `cloud_v1`, logs version/hash/source/fallback where applicable, and retains the protected bundled fallback. The ensemble selector reads the respective research/matching file. These are distinct prompt loading mechanisms; do not assume identical fallback or provenance telemetry.

Inspect prompt changes and hashes locally without editing:

```sh
git log --oneline -- prompts/
git diff f633c35 -- prompts/
find prompts -type f -name '*.md' -print0 | sort -z | xargs -0 sha256sum
```

If the assignment requires a consolidated changelog directly under `prompts/`, review whether to add it only after evaluation is closed, label the new documentation commit separately, and retain the frozen tag/manifest. Do not attempt to resume a fingerprint-bound evaluation after changing its inputs. No prompt files were changed by this documentation package.

# Encore procedural prompt changelog

- **v1 (2026-10-31):** Moved the existing grounded music-agent rules into `system_v1.md` under version control. The agent reads this file when available and falls back to its bundled default rules when installed without the project root.
- **system_v2 (2026-12-05):** Preserve the final rewrite's core prompt and adapt applicable midterm rules to its current tool contracts. Add six illustrative decision examples. `system_v1.md` is an inactive historical reference, not the current agent prompt.
- **history_v1 / cloud_v1 (2026-12-05):** Move the existing history and cloud prompts into versioned files, without changing their core text. The planner, validator and executor retain their own policies.
- **episodic_summary_v1 / episodic_quality_v1:** Restored unchanged from the midterm for Milestone 0C; used by the opt-in episodic memory implementation.

- **system_v3 (2026-12-06):** Preserve all of `system_v2.md` and add the online configured-account guidance introduced by the account-access fix. Remove the unversioned runtime account-guidance append. The prior version remains available for historical evaluation.

Active prompt versions are selected in `src/code/procedural_memory.py`. For each turn, the trace records the selected version, source, SHA-256 and fallback reason. Missing, unreadable, oversized or invalid files fall back to the existing bundled core. Changing the protected core requires an explicit code review of the bundled prompt as well as the versioned file.

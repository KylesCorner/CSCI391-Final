"""Milestone 0B: versioned prompts and actual agent wiring."""
import ast
import hashlib
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src/code"))
from procedural_memory import MAX_PROMPT_BYTES, PROMPT_VERSIONS, load_prompt, load_prompts

CORE = "Core rules.\n"


def write_prompt(root, content):
    (root / f"{PROMPT_VERSIONS['system']}.md").write_bytes(content)


def test_load_versioned_file_and_hash(tmp_path):
    content = CORE + "\nExample: verify before write.\n"
    write_prompt(tmp_path, content.encode())
    prompt = load_prompt("system", CORE, root=tmp_path)
    assert prompt.text == content
    assert prompt.provenance() == {
        "version": "system_v3", "source": "versioned_file",
        "sha256": hashlib.sha256(content.encode()).hexdigest(), "fallback_reason": None,
    }


@pytest.mark.parametrize("content,reason", [
    (None, "missing"), (b"", "core_mismatch"),
    (b"Replacement rules.", "core_mismatch"),
    (b"\xff", "invalid_encoding"),
    (CORE.encode() + b"x" * MAX_PROMPT_BYTES, "too_large"),
    (CORE.encode() + b"\x00", "core_mismatch"),
])
def test_fallback(tmp_path, content, reason):
    if content is not None:
        write_prompt(tmp_path, content)
    prompt = load_prompt("system", CORE, root=tmp_path)
    assert prompt.text == CORE
    assert prompt.source == "bundled"
    assert prompt.reason == reason


def test_unreadable_file(tmp_path):
    (tmp_path / f"{PROMPT_VERSIONS['system']}.md").mkdir()
    assert load_prompt("system", CORE, root=tmp_path).reason == "unreadable"


def test_allowlist(tmp_path):
    with pytest.raises(KeyError):
        load_prompt("../arbitrary", CORE, root=tmp_path)


def test_real_prompts_preserve_original_core_and_ignore_cwd(tmp_path, monkeypatch):
    # Inspect bundled constants without importing provider dependencies.
    tree = ast.parse((ROOT / "src/code/agent.py").read_text(encoding="utf-8"))
    names = {"SYSTEM_PROMPT", "HISTORY_PROMPT", "CLOUD_PROMPT"}
    constants = {node.targets[0].id: ast.literal_eval(node.value)
                 for node in tree.body if isinstance(node, ast.Assign)
                 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in names}
    (tmp_path / "prompts").mkdir()
    write_prompt(tmp_path / "prompts", b"malicious working-directory file")
    monkeypatch.chdir(tmp_path)
    prompts = load_prompts(system=constants["SYSTEM_PROMPT"], history=constants["HISTORY_PROMPT"],
                           cloud=constants["CLOUD_PROMPT"])
    assert set(prompts) == set(PROMPT_VERSIONS)
    assert all(p.source == "versioned_file" for p in prompts.values())
    assert prompts["system"].text.startswith(constants["SYSTEM_PROMPT"].rstrip())
    assert "ILLUSTRATIVE FEW-SHOT DECISIONS" in prompts["system"].text
    assert prompts["system"].version == "system_v3"
    previous = (ROOT / "prompts" / "system_v2.md").read_text(encoding="utf-8").rstrip()
    assert prompts["system"].text.startswith(previous + "\n")
    assert prompts["system"].text.count("CONFIGURED ACCOUNT (online mode;") == 1
    assert "Never request or reveal tokens" in prompts["system"].text
    assert prompts["history"].text == constants["HISTORY_PROMPT"]
    assert prompts["cloud"].text == constants["CLOUD_PROMPT"]


def test_historical_assets_present():
    assert all((ROOT / "knowledge" / name).is_file() for name in (
        "glossary.md", "listenbrainz.md", "listenbrainz_api.md", "listenbrainz_playlists.md",
        "listenbrainz_radio.md", "musicbrainz_api.md"))
    assert all((ROOT / "prompts" / name).is_file() for name in (
        "system_v1.md", "episodic_summary_v1.md", "episodic_quality_v1.md", "CHANGELOG.md"))


def test_agent_uses_versioned_prompt_and_traces_hash(tmp_path, monkeypatch):
    # The isolated replacement bundle lacks the other agent modules.
    from importlib.util import find_spec
    if find_spec("brainz") is None:
        pytest.skip("requires full Encore checkout")
    from agent import EncoreAgent
    from execution import RunStatus
    monkeypatch.chdir(tmp_path)

    class Local:
        def __init__(self):
            self.messages = []
        def generate(self, prompt):
            return '{"domains":["none"]}'
        def chat(self, messages, *, tools):
            self.messages = list(messages)
            return {"message": {"content": "Hello."}}

    class Brainz:
        def execute_tool(self, name, arguments):
            raise AssertionError("greeting should not call provider tools")

    local = Local()
    with EncoreAgent(local=local, brainz=Brainz(), validator=False) as agent:
        result = agent.ask("Hello", allow_cloud=False)
        events = [json.loads(line) for line in agent.trace.path.read_text().splitlines()]
        prompt = agent.procedural_prompts["system"]
    assert result.status == RunStatus.ANSWERED
    assert local.messages[0]["content"] == prompt.text
    assert prompt.version == "system_v3"
    assert "CONFIGURED ACCOUNT (online mode;" in local.messages[0]["content"]
    event = next(e for e in events if e["event"] == "procedural_memory")
    assert event["prompts"]["system"] == prompt.provenance()
    assert event["prompts"]["system"]["sha256"] == hashlib.sha256(
        local.messages[0]["content"].encode("utf-8")).hexdigest()

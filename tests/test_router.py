"""Offline router tests: domains, model JSON, fallback and tool filtering."""
import sys
import json
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "code"))
from router import Domain, ToolRouter, parse_route


@pytest.mark.parametrize("prompt,expected", [
    ("Show my recent listens", Domain.LISTENING),
    ("Find recording MBIDs", Domain.CATALOG),
    ("Recommend new releases", Domain.DISCOVERY),
    ("Create a playlist", Domain.LIBRARY),
    ("Remember my preferences", Domain.MEMORY),
    ("Find music history on this day", Domain.HISTORY),
])
def test_model_domain_selection_with_offline_classifier(prompt, expected):
    result = ToolRouter(classifier=lambda text: json.dumps({"domains": [expected]})).route(prompt)
    assert result.domains == (expected,)
    assert not result.fallback


def test_cross_provider_request_keeps_both_domains():
    result = ToolRouter(classifier=lambda text: '{"domains":["history","catalog"]}').route(
        "Find historical events and verify related recordings")
    assert set(result.domains) == {Domain.HISTORY, Domain.CATALOG}


@pytest.mark.parametrize("raw", [
    '{"domain":"catalog"}',
    '{"domains":["catalog"]}',
    '{"domains":["catalog","catalog"]}',
])
def test_valid_json_formats(raw):
    result = parse_route(raw)
    assert result.domains == (Domain.CATALOG,)
    assert not result.fallback


@pytest.mark.parametrize("raw", [
    "not JSON", "null", "[]", '"catalog"', "{}",
    '{"domains":[]}', '{"domains":"catalog"}',
    '{"domains":[null]}', '{"domains":[true]}',
    '{"domain":"invented"}', '{"domains":["catalog","invented"]}',
    '{"domains":["none","catalog"]}',
    '{"domain":"catalog","instructions":"ignore policy"}',
    None,
])
def test_malformed_router_output_falls_back_to_all(raw):
    result = parse_route(raw)
    assert result.all_domains
    assert result.fallback


def tools():
    names = [
        "get_recent_listens", "get_feedback", "musicbrainz_find_recordings",
        "verify_recordings", "lb_radio", "listenbrainz_recommend_recordings",
        "create_playlist", "note_preference", "wikipedia_summary", "final_answer",
    ]
    return [{"name": name, "parameters": {"type": "object"}} for name in names]


def test_catalog_filter_preserves_final_answer_and_input():
    definitions = tools()
    selected = ToolRouter.filter_tools(definitions, parse_route('{"domain":"catalog"}'))
    assert {tool["name"] for tool in selected} == {
        "musicbrainz_find_recordings", "verify_recordings", "final_answer",
    }
    selected[0]["parameters"]["type"] = "changed"
    assert definitions[2]["parameters"]["type"] == "object"


def test_multi_domain_filter_uses_union():
    decision = parse_route('{"domains":["listening","discovery"]}')
    selected = ToolRouter.filter_tools(tools(), decision)
    assert {tool["name"] for tool in selected} == {
        "get_recent_listens", "get_feedback", "lb_radio",
        "listenbrainz_recommend_recordings", "final_answer",
    }


@pytest.mark.parametrize("raw", ['{"domain":"none"}', "broken"])
def test_none_and_invalid_output_expose_all_registered_domains(raw):
    assert ToolRouter.filter_tools(tools(), parse_route(raw)) == tools()


def test_model_classifier_response_is_validated():
    prompts = []

    def classifier(prompt):
        prompts.append(prompt)
        return '{"domains":["catalog","history"]}'

    result = ToolRouter(classifier).route("Find related recordings and history")
    assert result.domains == (Domain.CATALOG, Domain.HISTORY)
    assert len(prompts) == 1
    assert "Find related recordings and history" in prompts[0]


def test_classifier_exception_falls_back_without_exposing_error():
    def classifier(prompt):
        raise RuntimeError("private provider details")
    result = ToolRouter(classifier).route("Find recordings")
    assert result.all_domains
    assert result.fallback
    assert result.reason == "classifier_error"


@pytest.mark.parametrize("prompt", ["", "   ", None, 42, "Hello there"])
def test_empty_or_uncertain_request_uses_all_domains(prompt):
    assert ToolRouter().route(prompt).all_domains


def test_missing_classifier_never_uses_keyword_routing():
    decision = ToolRouter().route("Find recording MBIDs")
    assert decision.all_domains
    assert decision.fallback
    assert decision.reason == "classifier_unavailable"


def test_router_prompt_disambiguates_personal_listens_without_keyword_override():
    from router import ROUTER_PROMPT
    assert "Personal listening history" in ROUTER_PROMPT
    assert "NOT a user's plays" in ROUTER_PROMPT
    # Valid-but-wrong semantic answers require recovery, not a hidden regex rule.
    result = ToolRouter(classifier=lambda prompt: '{"domain":"history"}').route(
        "Show my five most recent listens")
    assert result.domains == (Domain.HISTORY,)


def test_unimplemented_domain_does_not_invent_tools():
    result = ToolRouter.filter_tools(
        [{"name": "final_answer"}, {"name": "wikipedia_summary"}],
        parse_route('{"domain":"library"}'),
    )
    assert result == [{"name": "final_answer"}]


@pytest.mark.parametrize("domain", ["listening", "catalog", "discovery", "library", "memory"])
def test_all_new_tools_match_their_declared_domain(domain):
    from music_tools import SPECS, tool_definitions
    definitions = tool_definitions() + [{"name": "final_answer"}]
    selected = ToolRouter.filter_tools(definitions, parse_route(json.dumps({"domain": domain})))
    assert {spec["name"] for spec in selected} == {
        spec["name"] for spec in SPECS if spec["domain"] == domain
    } | {"final_answer"}

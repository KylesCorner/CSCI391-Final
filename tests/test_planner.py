"""Offline phase 4.2 tests; no Ollama or provider calls."""
from pathlib import Path
import sys
import json
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from planner import Planner, PlannerError
from plan_state import StepStatus

TOOLS = [
    {'name': 'wikipedia_summary', 'description': 'Read biography',
     'parameters': {'type': 'object', 'properties': {'title': {'type': 'string'}}}},
    {'name': 'musicbrainz_lookup_recording'},
    {'name': 'final_answer'},
]
PLAN = '''1. [ ] dates | Verify historical dates | tools=wikipedia_summary | input=Candidate titles | done=One exact date verified | requires=-
2. [ ] recordings | Verify recordings | tools=musicbrainz_lookup_recording | input=Verified recording MBID | done=Matching artist credit | requires=dates
3. [ ] answer | Return sourced answer | tools=final_answer | input=Verified evidence | done=One sourced pair | requires=recordings'''


class FakeLocal:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def generate(self, prompt, *, system=None):
        self.calls.append((prompt, system))
        value = next(self.responses)
        if isinstance(value, Exception):
            raise value
        return value


class Trace:
    def __init__(self):
        self.events = []

    def emit(self, event, **fields):
        self.events.append({'event': event, **fields})


def test_generate_valid_plan():
    local, trace = FakeLocal(PLAN), Trace()
    plan = Planner(local, trace=trace).create('Find a historical recording', TOOLS)
    assert plan.render() == PLAN
    assert all(s.status is StepStatus.PENDING for s in plan.steps)
    assert [s.spec.step_id for s in plan.ready()] == ['dates']
    assert len(local.calls) == 1
    prompt, system = local.calls[0]
    assert json.loads(prompt)['available_tools'][0] == TOOLS[0]
    assert 'not its executor' in system
    event = trace.events[-1]
    assert event['event'] == 'plan' and event['revision'] == 0
    assert '\n'.join(event['markdown_lines']) == PLAN
    assert event['generation_attempts'] == 1


@pytest.mark.parametrize('bad', [
    '', None, 'Here is your plan:\n' + PLAN, '```markdown\n' + PLAN + '\n```',
    PLAN.replace('[ ]', '[x]', 1), PLAN.replace('wikipedia_summary', 'create_playlist'),
    PLAN.replace('requires=dates', 'requires=answer'),
    PLAN.replace('requires=recordings', 'requires=dates'),
    PLAN.replace('tools=final_answer', 'tools=wikipedia_summary'),
    PLAN.replace('tools=wikipedia_summary', 'tools=final_answer'),
    PLAN.replace('Candidate titles', 'x'*901),
])
def test_invalid_then_valid(bad):
    local, trace = FakeLocal(bad, PLAN), Trace()
    assert Planner(local, trace=trace).create('request', TOOLS).render() == PLAN
    assert len(local.calls) == 2
    assert 'Previous response failed' in local.calls[1][0]
    assert trace.events[1]['status'] == 'rejected'
    assert trace.events[-1]['generation_attempts'] == 2


def test_retry_exhaustion_no_raw_text():
    local, trace = FakeLocal('secret-invalid-response', 'bad'), Trace()
    with pytest.raises(PlannerError, match='attempt limit'):
        Planner(local, trace=trace).create('request', TOOLS)
    assert len(local.calls) == 2
    assert trace.events[-1]['event'] == 'plan_error'
    assert 'secret-invalid-response' not in str(trace.events)
    assert not any(e['event'] == 'plan' for e in trace.events)


def test_provider_error_not_retried_or_exposed():
    local, trace = FakeLocal(TimeoutError('private endpoint'), PLAN), Trace()
    with pytest.raises(PlannerError, match='generation failed') as exc:
        Planner(local, trace=trace).create('request', TOOLS)
    assert 'private endpoint' not in str(exc.value) + str(trace.events)
    assert len(local.calls) == 1


def test_nested_schemas_and_generator_iterable():
    local = FakeLocal(PLAN)
    specs = ({'type': 'function', 'function': t} for t in TOOLS)
    assert Planner(local).create('request', specs).render() == PLAN


@pytest.mark.parametrize('tools', [[], [None], [{'name': 'bad-name'}],
    [{'name': 'a'}, {'name': 'a'}], [{'name': 'a', 'parameters': []}],
    [{'name': 'a', 'parameters': {'bad': object()}}]])
def test_invalid_schema_no_inference(tools):
    local = FakeLocal(PLAN)
    with pytest.raises(PlannerError):
        Planner(local).create('request', tools)
    assert not local.calls


@pytest.mark.parametrize('kwargs', [{'max_attempts': 0}, {'max_attempts': 4},
    {'max_attempts': True}, {'max_steps': 0}, {'max_steps': 25}, {'max_steps': True}])
def test_invalid_limits(kwargs):
    with pytest.raises(ValueError):
        Planner(FakeLocal(), **kwargs)


def test_step_budget_and_empty_request():
    local = FakeLocal(PLAN)
    with pytest.raises(PlannerError):
        Planner(local).create(' ', TOOLS)
    assert not local.calls
    with pytest.raises(PlannerError):
        Planner(local, max_steps=2, max_attempts=1).create('request', TOOLS)
    assert len(local.calls) == 1


def test_no_final_answer_available():
    local = FakeLocal(PLAN.splitlines()[0])
    assert len(Planner(local).create('request', TOOLS[:1]).steps) == 1


def test_trace_lines_preserve_long_plan_and_redact_account(monkeypatch):
    monkeypatch.setenv('LISTENBRAINZ_USER', 'private-account')
    long_plan = PLAN.replace('Candidate titles', 'private-account ' + 'x'*500)
    local, trace = FakeLocal(long_plan), Trace()
    plan = Planner(local, trace=trace).create('private-account request', TOOLS)
    assert len(plan.render()) > 900
    assert 'private-account' not in str(trace.events)
    assert len(trace.events[-1]['markdown_lines']) == 3
    assert all(len(line) < 1000 for line in trace.events[-1]['markdown_lines'])


HISTORY_TOOLS = [
    {'name': 'wikipedia_music_on_this_day'}, TOOLS[0], TOOLS[-1],
]
DISCOVERY = '1. [ ] discover | Discover musician candidates | tools=wikipedia_music_on_this_day | input=month=1,day=23 | done=Candidate list | requires=-'
GOOD_HISTORY = DISCOVERY + '''
2. [ ] verify | Verify candidate biography | tools=wikipedia_summary | input=title from discover candidate article | done=One matching full date and Wikipedia URL | requires=discover
3. [ ] answer | Return sourced event | tools=final_answer | input=Verified evidence | done=One sourced event or explicit limitation | requires=verify'''
# Reproduce the seven-step live failure supplied by the user.
LIVE_FAILURE = '''1. [ ] step_1 | objective=Identify potential musicians born or died on January 23 | tools=wikipedia_music_on_this_day | input=month=1,day=23 | done=List of candidate events | requires=-
2. [ ] step_2 | objective=Verify biographical details of the candidate | tools=wikipedia_summary | input=title=january_23 | done=Biographical summary | requires=step_1
3. [ ] step_3 | objective=Extract birth or death date confirmation | tools=wikipedia_summary | input=title=january_23 | done=Confirmed birth or death date | requires=step_2
4. [ ] step_4 | objective=Identify the musician's name | tools=wikipedia_summary | input=title=january_23 | done=Musician's name | requires=step_3
5. [ ] step_5 | objective=Confirm the musician's birth or death event | tools=wikipedia_summary | input=title=january_23 | done=Confirmed event | requires=step_4
6. [ ] step_6 | objective=Ensure the birth or death event is sourced | tools=wikipedia_summary | input=title=january_23 | done=Sourced event | requires=step_5
7. [ ] step_7 | objective=Finalize the sourced musician birth or death | tools=final_answer | input={} | done=Sourced musician birth or death | requires=step_6'''


def test_observed_live_plan_rejected_and_corrected():
    local, trace = FakeLocal(LIVE_FAILURE, GOOD_HISTORY), Trace()
    result = Planner(local, trace=trace).create('Find one sourced musician birth or death on January 23.', HISTORY_TOOLS)
    assert result.render() == GOOD_HISTORY
    assert trace.events[1]['reason'] == 'calendar_title_for_biography'
    assert 'not the calendar day' in local.calls[1][0]
    assert trace.events[-1]['generation_attempts'] == 2
    assert trace.events[-1]['step_count'] == 3


@pytest.mark.parametrize('title', ['title=january_23', 'title="January 23"', '23 January', 'title=01-23', 'title=2018-01-23'])
def test_literal_calendar_title_rejected(title):
    bad = GOOD_HISTORY.replace('title from discover candidate article', title)
    local, trace = FakeLocal(bad), Trace()
    with pytest.raises(PlannerError):
        Planner(local, trace=trace, max_attempts=1).create('History request', HISTORY_TOOLS)
    assert trace.events[1]['reason'] == 'calendar_title_for_biography'
    assert not any(e['event'] == 'plan' for e in trace.events)


def two_biographies(first, second):
    return DISCOVERY + f'''
2. [ ] bio1 | Retrieve first biography | tools=wikipedia_summary | input={first} | done=First event verified | requires=discover
3. [ ] bio2 | Retrieve second biography | tools=wikipedia_summary | input={second} | done=Second event verified | requires=bio1
4. [ ] answer | Return sourced events | tools=final_answer | input=Verified evidence | done=Two sourced events | requires=bio2'''


def test_repeated_biography_input_rejected_with_targeted_feedback():
    bad = two_biographies('Candidate article title', 'candidate   article TITLE')
    local, trace = FakeLocal(bad, GOOD_HISTORY), Trace()
    assert Planner(local, trace=trace).create('History request', HISTORY_TOOLS).render() == GOOD_HISTORY
    assert trace.events[1]['reason'] == 'duplicate_biography_read'
    assert 'Merge repeated wikipedia_summary' in local.calls[1][0]


def test_distinct_biography_inputs_allowed():
    good = two_biographies('First discovered candidate title', 'Second discovered candidate title')
    assert Planner(FakeLocal(good)).create('Two events', HISTORY_TOOLS).render() == good


def test_calendar_article_query_without_discovery_is_not_globally_banned():
    plan = '1. [ ] read | Read date article | tools=wikipedia_summary | input=title=January 23 | done=Article retrieved | requires=-'
    assert Planner(FakeLocal(plan)).create('Read the January 23 article', TOOLS[:1]).render() == plan

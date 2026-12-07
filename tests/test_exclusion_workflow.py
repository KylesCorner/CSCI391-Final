"""Exercise staged discovery and the actual ReAct loop with synthetic providers."""
from pathlib import Path
import sys
from uuid import UUID
import ast
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src/code'))
from execution import LoopContext, RunStatus
from react_loop import ReActLoop
from exclusion_workflow import ExclusionWorkflow, TOOLS, CHECK, VERIFY, RECOMMEND, ARTISTS, ARTIST_RECORDINGS, SEARCH, action
from recent_exclusion import enforce
from listening_history import check_candidates

ACCOUNT = 'fixture-account'
ARTIST = str(UUID(int=1000))
RECORDS = [{'mbid': str(UUID(int=i+1)), 'title': f'Tune {i}', 'artist': 'Fixture Artist', 'artist_mbids': [ARTIST]} for i in range(25)]
NOW = 1800000000
SCHEMAS = [{'name': name, 'parameters': {'type': 'object', 'properties': {'username': {'type': 'string'}, 'artist_type': {'type': 'string'}}, 'required': []}} for name in sorted(TOOLS)]


def run(monkeypatch, responses, *, count=5, recent=0, incomplete=False, wrong_user=False, no_account=False, fail_verify=False, fail_check=False, no_recs=False, max_steps=12, recommendation=None):
    monkeypatch.setenv('LISTENBRAINZ_USER', '' if no_account else ACCOUNT)
    controller = ExclusionWorkflow(count)
    dispatched, model_calls = [], []
    def model(history, *, tools):
        model_calls.append((history, tools))
        return responses[len(model_calls)-1]
    def execute(name, args):
        dispatched.append((name, args))
        if name == RECOMMEND and recommendation is not None:
            result = recommendation(args)
            controller.observe(name, args, result)
            return result
        if name == RECOMMEND:
            data = {'username': 'other' if wrong_user else ACCOUNT, 'available': not no_recs,
                    'recordings': [] if no_recs else [{'recording_mbid': r['mbid']} for r in RECORDS]}
        elif name == ARTISTS:
            data = {'artists': [{'mbid': ARTIST, 'name': 'Fixture Artist'}]}
        elif name in (SEARCH, ARTIST_RECORDINGS):
            data = {'recordings': RECORDS}
        elif name == VERIFY:
            data = {'recordings': [r for r in RECORDS if r['mbid'] in args['recording_mbids']]}
        elif name == CHECK:
            data = {'username': ACCOUNT, **check_candidates(lambda params: {'payload': {'listens': [
                {'listened_at': NOW-1, 'track_metadata': {'track_name': r['title'], 'artist_name': r['artist']}} for r in RECORDS[:recent]]}}, args['candidates'], now=NOW)}
            if incomplete: data['window_complete'] = False
        else:
            raise AssertionError(name)
        failure = (name == VERIFY and fail_verify) or (name == CHECK and fail_check)
        result = {'ok': False, 'error': 'Fixture failure', 'error_category': 'resource'} if failure else {'ok': True, 'data': data}
        controller.observe(name, args, result)
        return result
    result = ReActLoop().run(LoopContext(messages=[{'role':'system','content':'Fixture instructions'}, {'role':'user','content':'Find recordings not played in the last seven days'}], tools=SCHEMAS,
        chat=lambda h, *, tools: controller.chat(model, h, tools), execute_tool=execute, max_steps=max_steps))
    return enforce(result, count), dispatched, model_calls


def test_executor_binds_account_and_verifies_from_provider_ids(monkeypatch):
    result, calls, models = run(monkeypatch, [action(RECOMMEND, {'username':'configured_user','count':25})])
    assert [name for name,_ in calls] == [RECOMMEND, VERIFY, CHECK]
    assert calls[0][1] == {'username':ACCOUNT, 'count':10}
    assert calls[1][1]['recording_mbids'] == [r['mbid'] for r in RECORDS[:10]]
    assert calls[2][1]['username'] == ACCOUNT
    assert calls[2][1]['candidates'] == [{k:r[k] for k in ('mbid','title','artist')} for r in RECORDS[:10]]
    assert result.status == RunStatus.ANSWERED and len(result.sources) == 5 and result.steps == 4
    assert len(models) == 1 and CHECK not in {s['name'] for s in models[0][1]} and VERIFY not in {s['name'] for s in models[0][1]}
    assert 'username' not in next(s for s in models[0][1] if s['name']==RECOMMEND)['parameters']['properties']
    assert 'configured_user' not in result.answer


@pytest.mark.parametrize('reply', [action(CHECK, {'username':'configured_user','candidates':[]}), action(VERIFY, {'recording_mbids':[str(UUID(int=999))]}), action(SEARCH, {'query':'*'}), action(SEARCH, {'query':'   '}), action(ARTIST_RECORDINGS, {'artist_mbid':ARTIST}), action('create_playlist', {'title':'bad'}), action('final_answer', {'answer':'fake'})])
def test_unsupported_discovery_actions_never_execute(monkeypatch, reply):
    result, calls, models = run(monkeypatch, [reply])
    assert calls == [] and result.status == RunStatus.LOW_CONFIDENCE and not result.sources


def test_recent_match_excluded_and_shortfall_reported(monkeypatch):
    result, calls, _ = run(monkeypatch, [action(SEARCH, {'query':'tag:jazz'})], recent=7)
    assert result.status == RunStatus.LOW_CONFIDENCE and len(result.sources)==3
    assert result.sources == [f'https://musicbrainz.org/recording/{r["mbid"]}' for r in RECORDS[7:10]]


@pytest.mark.parametrize('kwargs', [{'incomplete':True}, {'fail_verify':True}, {'fail_check':True}, {'no_account':True}])
def test_no_certification_when_evidence_missing(monkeypatch, kwargs):
    result, calls, _ = run(monkeypatch, [action(RECOMMEND,{})], **kwargs)
    assert result.status == RunStatus.LOW_CONFIDENCE and not result.sources
    if kwargs.get('fail_verify'): assert CHECK not in [n for n,_ in calls]
    if kwargs.get('no_account'): assert not calls


def test_model_fallback_after_empty_recommendations(monkeypatch):
    result, calls, models = run(monkeypatch, [action(RECOMMEND,{}), action(SEARCH, {'query':'tag:jazz'})], no_recs=True)
    assert [n for n,_ in calls] == [RECOMMEND, SEARCH, VERIFY, CHECK]
    assert RECOMMEND not in {s['name'] for s in models[1][1]}
    assert len(result.sources)==5


def test_artist_id_must_be_observed(monkeypatch):
    result, calls, _ = run(monkeypatch, [action(ARTISTS, {'query':'Fixture Artist'}), action(ARTIST_RECORDINGS, {'artist_mbid':ARTIST})])
    assert [n for n,_ in calls] == [ARTISTS, ARTIST_RECORDINGS, VERIFY, CHECK]
    assert len(result.sources) == 5
    result, calls, _ = run(monkeypatch, [action(ARTISTS, {'query':'Fixture Artist'}), action(ARTIST_RECORDINGS, {'artist_mbid':str(UUID(int=999))})])
    assert [n for n,_ in calls] == [ARTISTS] and not result.sources


def test_budget_still_owned_by_react(monkeypatch):
    result, calls, _ = run(monkeypatch, [action(RECOMMEND,{})], max_steps=2)
    assert result.status == RunStatus.BUDGET_EXCEEDED and not result.sources
    assert [n for n,_ in calls] == [RECOMMEND, VERIFY]


def test_no_regex_imports():
    for file in ('agent.py','exclusion_workflow.py'):
        tree = ast.parse((ROOT/'src/code'/file).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert not any(n.name.split('.')[0] in ('re','regex') for n in node.names)
            elif isinstance(node, ast.ImportFrom):
                assert (node.module or '').split('.')[0] not in ('re','regex')


def test_wrong_account_recommendations_do_not_become_candidates(monkeypatch):
    result, calls, _ = run(monkeypatch, [action(RECOMMEND,{}), action(SEARCH, {'query':'tag:jazz'})], wrong_user=True)
    assert [n for n,_ in calls] == [RECOMMEND, SEARCH, VERIFY, CHECK]
    assert len(result.sources) == 5


@pytest.mark.parametrize('actual_type', ['raw', 'similar', None])
def test_legacy_model_type_does_not_filter_current_provider(monkeypatch, actual_type):
    from brainz import BrainzTools
    brainz = object.__new__(BrainzTools)
    provider_calls = []
    def read(service, path, params):
        assert service == 'ListenBrainz'
        assert path == f'cf/recommendation/user/{ACCOUNT}/recording'
        assert params == {'count': 10}
        provider_calls.append(params)
        payload = {'user_name': ACCOUNT, 'entity': 'recording',
                   'mbids': [{'recording_mbid': r['mbid'], 'score': 1.0} for r in RECORDS[:10]]}
        if actual_type is not None:
            payload['type'] = actual_type
        return {'payload': payload}
    monkeypatch.setattr(brainz, '_get', read)
    result, calls, models = run(monkeypatch, [action(RECOMMEND, {'artist_type': 'top', 'username': 'configured_user'})],
                                recommendation=lambda args: brainz.execute_tool(RECOMMEND, args))
    assert provider_calls == [{'count': 10}]
    assert calls[0][1] == {'count': 10, 'username': ACCOUNT}
    schema = next(s for s in models[0][1] if s['name'] == RECOMMEND)
    assert 'artist_type' not in schema['parameters']['properties']
    assert result.status == RunStatus.ANSWERED and len(result.sources) == 5
    assert [name for name, _ in calls] == [RECOMMEND, VERIFY, CHECK]


def test_invalid_fallback_can_be_corrected_within_discovery_budget(monkeypatch):
    result, calls, models = run(monkeypatch, [action(RECOMMEND, {}),
        action(RECOMMEND, {'artist_type': 'similar'}), action(SEARCH, {'query': 'tag:jazz'})], no_recs=True)
    assert [n for n, _ in calls] == [RECOMMEND, SEARCH, VERIFY, CHECK]
    assert len(models) == 3 and len(result.sources) == 5
    assert 'last discovery decision was rejected' in models[2][0][0]['content']
    assert RECOMMEND not in {s['name'] for s in models[2][1]}


def test_invalid_fallback_exhaustion_never_dispatches_invalid_actions(monkeypatch):
    result, calls, models = run(monkeypatch, [action(RECOMMEND, {}),
        action(SEARCH, {'query': '*'}), action(CHECK, {})], no_recs=True)
    assert [n for n, _ in calls] == [RECOMMEND]
    assert len(models) == 3 and result.status == RunStatus.LOW_CONFIDENCE and not result.sources

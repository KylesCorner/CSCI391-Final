import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src' / 'code'))
from cli import build_parser, resolve_features


def resolve(*flags, env=None):
    parser = build_parser()
    return resolve_features(parser, parser.parse_args(list(flags)), {'LISTENBRAINZ_USER': 'fixture'} if env is None else env)


def test_online_defaults():
    a = resolve('--interactive')
    assert all((a.semantic, a.episodic, a.working_memory, a.planning, a.history_composites))
    assert 'validator' not in a.disable


@pytest.mark.parametrize('flag,attr', [('semantic','semantic'),('episodic','episodic'),('compression','working_memory'),('working-memory','working_memory'),('planning','planning'),('history-composites','history_composites')])
def test_disable(flag, attr):
    assert not getattr(resolve('--disable', flag), attr)


def test_dependency_and_legacy():
    a = resolve('--planning','--semantic','--disable','history-composites','--disable','semantic')
    assert not a.planning and not a.semantic


def test_offline():
    a = resolve('--mode','offline',env={})
    assert not a.semantic and not a.episodic and not a.planning
    assert resolve('--mode','offline','--offline-model','ollama',env={}).planning


def test_identity_and_cloud():
    with pytest.raises(SystemExit):
        resolve(env={})
    with pytest.raises(SystemExit):
        resolve('--deep')
    assert resolve('--deep','--disable','episodic',env={}).deep

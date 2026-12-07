from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/code'))
from semantic import SemanticStore, FILES, chunks, evaluate

class Embed:
    model='fixture-v1'
    def __init__(self): self.calls=0; self.fail=False
    def embed(self,text):
        self.calls+=1
        if self.fail: raise RuntimeError('fixture failure')
        return [1,0] if 'swing' in text.lower() else [0,1]

@pytest.fixture
def corpus(tmp_path):
    p=tmp_path/'knowledge'; p.mkdir()
    for name in FILES: (p/name).write_text('## Swing\nSource: https://example.org/docs\nSwing rhythm.\n## Other\nOther music.')
    return p

def test_chunks(corpus):
    rows=chunks(corpus)
    assert {r['strategy'] for r in rows}=={'fixed','section'}
    assert len({r['id'] for r in rows})==len(rows)
    assert all(len(r['text'].split())<= (96 if r['strategy']=='fixed' else 160) for r in rows)
    assert any(r['source_urls']==['https://example.org/docs'] for r in rows)

def test_index_reuse_and_persistence(corpus,tmp_path):
    e=Embed(); p=tmp_path/'index.db'; s=SemanticStore(p,e)
    assert s.index(corpus)['embedded']>0
    calls=e.calls
    assert s.index(corpus)['embedded']==0 and e.calls==calls
    assert SemanticStore(p,e).search('swing')[0]['section_title']=='Swing'

def test_atomic_failure(corpus,tmp_path):
    e=Embed(); s=SemanticStore(tmp_path/'index.db',e); s.index(corpus)
    before=s.search('swing'); (corpus/FILES[0]).write_text('## New\nNew content')
    e.fail=True
    with pytest.raises(RuntimeError): s.index(corpus)
    e.fail=False
    assert s.search('swing')==before

def test_model_mismatch(corpus,tmp_path):
    e=Embed(); s=SemanticStore(tmp_path/'index.db',e); s.index(corpus); e.model='other'
    with pytest.raises(ValueError): s.search('swing')
    assert s.index(corpus)['embedded']>0

def test_missing_index(tmp_path):
    with pytest.raises(FileNotFoundError): SemanticStore(tmp_path/'missing.db',Embed()).search('swing')

def test_evaluation(corpus,tmp_path):
    s=SemanticStore(tmp_path/'index.db',Embed()); s.index(corpus)
    report=evaluate(s,[{'id':'1','query':'swing','expected_section':'glossary:swing'}],3)
    assert set(report)=={'fixed_vector','section_vector','section_hybrid'}
    assert all(0<=r['recall_at_k']<=1 for r in report.values())

def test_unlisted_files_ignored(corpus):
    (corpus/'private.md').write_text('## Private\nsecret data')
    assert all('secret data' not in r['text'] for r in chunks(corpus))

def test_deleted_section(corpus,tmp_path):
    s=SemanticStore(tmp_path/'index.db',Embed()); s.index(corpus)
    (corpus/'glossary.md').write_text('## New\nNew content')
    s.index(corpus)
    assert all('glossary:swing' not in r['section_ids'] for r in s.search('swing',25))


def test_public_authentication_examples_use_real_embedding_guard(corpus, tmp_path, monkeypatch):
    from episodic import OllamaEmbedder, _safe
    from types import SimpleNamespace
    import episodic

    (corpus / 'listenbrainz.md').write_text(
        '## Playlist creation\nPOST /1/playlist/create requires '
        'Authorization: Token YOUR_LISTENBRAINZ_TOKEN and a JSPF JSON object.')
    (corpus / 'listenbrainz_api.md').write_text(
        '## Authentication tokens\nAccount-write calls require '
        '`Authorization: Token <user token>`.')
    calls = []

    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, url, *, json):
            assert url.endswith('/api/embed')
            assert _safe(json['input'])
            calls.append(json['input'])
            return SimpleNamespace(raise_for_status=lambda: None,
                                   json=lambda: {'embeddings': [[1., 2.]]})

    monkeypatch.setattr(episodic.httpx, 'Client', Client)
    store = SemanticStore(tmp_path / 'index.db', OllamaEmbedder('http://127.0.0.1:11434'))
    report = store.index(corpus)
    assert report['embedded'] == len(calls) > 0
    assert any('Authorization header using the Token scheme' in text for text in calls)
    assert all('Authorization:' not in text for text in calls)
    assert any('token placeholder' in r['text'] for r in store.search('authentication', 25))
    assert store.index(corpus)['embedded'] == 0


@pytest.mark.parametrize('unsafe_text', [
    'Authorization: Token fixture-private-123456789',
    'Authorization: Token YOUR_LISTENBRAINZ_TOKEN_extra and a JSPF JSON object',
    'Authorization: Bearer fixture-private-123456789',
    'api_key=fixture-private-123456789',
    'Example credential: fixture-private-123456789',
])
def test_secret_document_rejected_before_any_embedding(corpus, tmp_path, monkeypatch, unsafe_text):
    monkeypatch.setenv('LISTENBRAINZ_TOKEN', 'fixture-private-123456789')
    e = Embed()
    store = SemanticStore(tmp_path / 'index.db', e)
    store.index(corpus)
    before = store.search('swing')
    count = e.calls
    # Put the credential in a document preamble, outside indexed ## sections.
    (corpus / 'musicbrainz_api.md').write_text(unsafe_text + '\n## Normal\nOrdinary documentation.')
    with pytest.raises(ValueError, match='Credential-bearing corpus document rejected: musicbrainz_api.md') as exc:
        store.index(corpus)
    assert 'fixture-private-123456789' not in str(exc.value)
    assert e.calls == count
    assert store.search('swing') == before


def test_unknown_auth_example_not_whitelisted(corpus, tmp_path):
    (corpus / 'listenbrainz.md').write_text('## Auth\nAuthorization: Token unknown-value and a JSPF JSON object')
    e = Embed()
    with pytest.raises(ValueError, match='Credential-bearing corpus document rejected'):
        SemanticStore(tmp_path / 'index.db', e).index(corpus)
    assert e.calls == 0


def test_semantic_query_guard_still_active(corpus, tmp_path, monkeypatch):
    monkeypatch.setenv('LISTENBRAINZ_TOKEN', 'fixture-private-123456789')
    e = Embed()
    store = SemanticStore(tmp_path / 'index.db', e)
    store.index(corpus)
    count = e.calls
    with pytest.raises(ValueError, match='Credential-bearing memory input rejected'):
        store.search('fixture-private-123456789')
    assert e.calls == count

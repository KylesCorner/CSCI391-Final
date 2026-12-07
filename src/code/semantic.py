"""Document-only semantic memory; separate from private episodic memory."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import json
import math
import re
import sqlite3
from contextlib import closing

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / 'knowledge'
INDEX = ROOT / 'memory' / 'semantic.sqlite3'
FILES = ('glossary.md', 'listenbrainz.md', 'listenbrainz_api.md', 'listenbrainz_playlists.md', 'listenbrainz_radio.md', 'musicbrainz_api.md')

def terms(text):
    return re.findall(r'[a-z0-9]+(?:[-_/][a-z0-9]+)*', text.casefold())

def digest(text):
    return sha256(text.encode()).hexdigest()

# Normalize only the literal, non-secret examples in the restored corpus.
# Do not relax the shared episodic credential guard or whitelist arbitrary
# Authorization headers. Check complete documents before splitting so a chunk
# boundary cannot separate a credential marker from its value.
_PLACEHOLDER_EXAMPLES = {
    'listenbrainz.md': (
        'Authorization: Token YOUR_LISTENBRAINZ_TOKEN and a JSPF JSON object',
        'an Authorization header using the Token scheme and the user token placeholder, and a JSPF JSON object',
    ),
    'listenbrainz_api.md': (
        '`Authorization: Token <user token>`',
        'an Authorization header using the Token scheme and a user token placeholder',
    ),
}


def _indexable_document(name, raw):
    from episodic import _safe
    example = _PLACEHOLDER_EXAMPLES.get(name)
    if example is not None:
        raw = raw.replace(*example)
    if not _safe(raw):
        # Include only the allowlisted filename, not the rejected text.
        raise ValueError(f'Credential-bearing corpus document rejected: {name}')
    return raw


def chunks(directory):
    sections = []
    for name in FILES:
        path = Path(directory) / name
        if path.is_symlink():
            raise ValueError('Symlinked corpus document rejected')
        raw = _indexable_document(name, path.read_text(encoding='utf-8'))
        for part in re.split(r'(?m)^## ', raw)[1:]:
            title, _, body = part.partition('\n')
            sid = f'{path.stem}:' + re.sub(r'[^a-z0-9]+', '-', title.casefold()).strip('-')
            url = re.search(r'(?m)^Source:\s*(https?://\S+)', body)
            sections.append((name, sid, title, url.group(1) if url else '', body.strip()))
    if not sections or len({s[1] for s in sections}) != len(sections):
        raise ValueError('Empty corpus or duplicate section IDs')
    out = []
    for strategy, size in [('fixed',96), ('section',160)]:
        groups = [[s] for s in sections] if strategy == 'section' else [[s for s in sections if s[0]==name] for name in FILES]
        for group in groups:
            words = [(w,s) for s in group for w in (s[2]+'\n'+s[4]).split()]
            for start in range(0,len(words),size-16):
                window = words[start:start+size]
                refs = list(dict.fromkeys(s for _,s in window))
                out.append({'id':f'{strategy}:{group[0][1] if strategy=="section" else group[0][0]}:{start}', 'strategy':strategy, 'source':group[0][0], 'section_id':refs[0][1], 'section_ids':[s[1] for s in refs], 'section_title':refs[0][2], 'source_urls':list(dict.fromkeys(s[3] for s in refs if s[3])), 'text':' '.join(w for w,_ in window)})
                if start+size >= len(words): break
    return out

def vector(value):
    v = [float(x) for x in value]
    norm = math.sqrt(sum(x*x for x in v))
    if not v or not math.isfinite(norm) or norm == 0: raise ValueError('Invalid embedding')
    return [x/norm for x in v]

class SemanticStore:
    def __init__(self, path, embedder):
        self.path = Path(path)
        self.embedder = embedder
        if not embedder.model: raise ValueError('Embedding model required')

    def index(self, directory=CORPUS):
        rows = chunks(directory)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS semantic_chunks (id TEXT PRIMARY KEY, model TEXT, payload TEXT, embedding TEXT)')
            old = {i:(m,json.loads(p),json.loads(v)) for i,m,p,v in db.execute('SELECT * FROM semantic_chunks')}
            cache = {(m,p['text']):v for m,p,v in old.values()}
            prepared = []; reused = 0; computed = 0
            for row in rows:
                key = (self.embedder.model,row['text'])
                if key in cache: v=vector(cache[key]); reused+=1
                else: v=vector(self.embedder.embed(row['text'])); cache[key]=v; computed+=1
                prepared.append((row['id'],self.embedder.model,json.dumps(row),json.dumps(v)))
            if len({len(json.loads(r[3])) for r in prepared}) != 1: raise ValueError('Embedding dimension mismatch')
            with db:
                db.execute('DELETE FROM semantic_chunks')
                db.executemany('INSERT INTO semantic_chunks VALUES (?,?,?,?)',prepared)
        return {'chunks':len(rows),'embedded':computed,'reused':reused,'model':self.embedder.model,'strategies':dict(Counter(r['strategy'] for r in rows))}

    def search(self, query, limit=5, *, strategy='section', mode='hybrid'):
        if strategy not in ('fixed','section') or mode not in ('vector','hybrid') or not 1<=limit<=25 or not query.strip(): raise ValueError('Invalid retrieval parameters')
        from episodic import _safe
        if not _safe(query): raise ValueError('Credential-bearing memory input rejected')
        if not self.path.is_file(): raise FileNotFoundError('Build semantic index first')
        with closing(sqlite3.connect(self.path)) as db:
            data=db.execute('SELECT model,payload,embedding FROM semantic_chunks').fetchall()
        if not data or any(m!=self.embedder.model for m,_,_ in data): raise ValueError('Missing index or embedding model mismatch; rebuild')
        rows=[(json.loads(p),vector(json.loads(v))) for _,p,v in data if json.loads(p)['strategy']==strategy]
        q=vector(self.embedder.embed(query))
        if any(len(v)!=len(q) for _,v in rows): raise ValueError('Embedding dimension mismatch; rebuild')
        scores={r['id']:sum(a*b for a,b in zip(q,v)) for r,v in rows}
        ranked=sorted(scores,key=lambda k:(-scores[k],k))
        if mode=='hybrid':
            counts={r['id']:Counter(terms(r['text'])) for r,_ in rows}; df=Counter(t for c in counts.values() for t in c)
            avg=sum(map(lambda c:sum(c.values()),counts.values()))/max(1,len(rows))
            lexical={k:sum(math.log(1+(len(rows)-df[t]+.5)/(df[t]+.5))*c[t]*2.2/(c[t]+1.2*(.25+.75*sum(c.values())/max(avg,1))) for t in set(terms(query)) if c[t]) for k,c in counts.items()}
            lr=sorted((k for k in lexical if lexical[k]>0),key=lambda k:(-lexical[k],k))
            scores={k:1/(60+i) for i,k in enumerate(ranked,1)}
            for i,k in enumerate(lr,1): scores[k]+=1/(60+i)
            ranked=sorted(scores,key=lambda k:(-scores[k],k))
        by_id={r['id']:r for r,_ in rows}
        return [{**by_id[k],'score':round(scores[k],6)} for k in ranked[:limit]]


def main():
    import argparse, os
    from llm import LLM
    from episodic import OllamaEmbedder
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['index','search','evaluate']); p.add_argument('query',nargs='?'); p.add_argument('--questions',type=Path,default=ROOT/'evals/semantic_questions.json'); p.add_argument('--limit',type=int,default=3)
    a=p.parse_args(); model=LLM('ollama'); store=SemanticStore(INDEX,OllamaEmbedder(model.base_url,os.getenv('OLLAMA_EMBED_MODEL','nomic-embed-text')))
    if a.action=='index': result=store.index()
    elif a.action=='search': result=store.search(a.query or '',a.limit)
    else: result=evaluate(store,json.loads(a.questions.read_text()),a.limit)
    print(json.dumps(result,indent=2))

def evaluate(store, questions, k=3):
    if not questions: raise ValueError('Empty question set')
    result={}
    for strategy,mode in [('fixed','vector'),('section','vector'),('section','hybrid')]:
        rows=[]
        for question in questions:
            hits=store.search(question['query'],k,strategy=strategy,mode=mode)
            rows.append({'id':question['id'],'expected_section':question['expected_section'],'hit':any(question['expected_section'] in h['section_ids'] for h in hits),'retrieved':[h['section_ids'] for h in hits]})
        result[f'{strategy}_{mode}']={'recall_at_k':sum(r['hit'] for r in rows)/len(rows),'k':k,'rows':rows}
    return result

if __name__=='__main__': main()

"""Offline ablation with structured catalog records and repeated verification.
No network or LLM calls. Run from repository root.
"""
from pathlib import Path
import argparse
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from working_memory import CompressionConfig, compress_context, OPEN, CLOSE

ARTIST = '11111111-1111-4111-8111-111111111111'
REQUEST = 'For this conversation only, restrict your recommendations to instrumental swing. Do not save this preference or modify any playlists.'
RECALL = 'What were my original constraints, and what was the first Fixture Artist recording you found?'

def exchange(tool, data, args):
    return [{'role':'assistant','content':'','tool_calls':[{'function':{'name':tool,'arguments':args}}]},
            {'role':'tool','tool_name':tool,'content':OPEN+json.dumps({'ok':True,'tool':tool,'data':data})+CLOSE}]


def realistic_fixture(turns=8):
    """Short structured provider rows, repeated verification and final answers; no filler prose."""
    messages = [{'role':'system','content':'Use provider evidence. Do not change playlists.'}, {'role':'user','content':REQUEST},
                {'role':'assistant','content':'Session constraints understood.'}]
    expected = []
    for i in range(turns):
        rows=[]
        for j in range(5):
            n=i*5+j+1
            mid=f'22222222-2222-4222-8222-{n:012d}'
            rows.append({'mbid':mid,'title':f'Fixture Swing {n}','artist':'Fixture Artist','artist_mbids':[ARTIST],
                         'length_ms':180000+n,'first_release_date':'2000','score':100,
                         'releases':[{'mbid':f'33333333-3333-4333-8333-{n*10+k:012d}',
                                      'title':f'Fixture Album {k}', 'date':'2001'} for k in range(4)]})
        expected.extend(rows)
        answer='Here are five recordings with verified IDs:\n'+'\n'.join(f"{j+1}. {r['title']} — {r['artist']}, {r['length_ms']} ms; MBID: {r['mbid']}" for j,r in enumerate(rows))
        final={'status':'answered','answer':answer,'confidence':'high','sources':['https://musicbrainz.org/recording/'+r['mbid'] for r in rows]}
        messages += [{'role':'user','content':'Find five more fixture recordings.'}]
        messages += exchange('musicbrainz_get_artist_recordings',{'recordings':rows,'returned':5},{'artist_mbid':ARTIST,'limit':5})
        # Lookup verification may not carry a search score; all other fields match.
        messages += exchange('verify_recordings',{'recordings':[{k:v for k,v in r.items() if k!='score'} for r in rows], 'all_verified':True}, {'recording_mbids':[r['mbid'] for r in rows]})
        messages += exchange('final_answer',{'status':'answered'},final)
        messages += [{'role':'assistant','content':answer}]
    messages += [{'role':'user','content':RECALL}]
    return messages, expected



def evaluate(turns=8, budget=16000):
    messages, rows = realistic_fixture(turns)
    reports = {}
    for enabled in (False, True):
        result = compress_context(messages, budget=budget,
                                  config=CompressionConfig(enabled=enabled, threshold=.2, keep_recent=2))
        text = json.dumps(result.messages)
        reports['on' if enabled else 'off'] = {**result.trace_fields(),
            'recording_identities_present': sum(r['mbid'] in text and r['title'] in text for r in rows),
            'recording_identities_expected': len(rows),
            'protected_messages_identical': [m for m in result.messages if m['role'] in ('system','user')] ==
                                           [m for m in messages if m['role'] in ('system','user')]}
    return {'fixture': 'synthetic structured catalog responses; shared search/lookup metadata; no live inference',
            'turns': turns, 'runs': reports,
            'limitations': 'Byte-based estimate, not actual tokenizer counts. Identity presence is not an end-to-end recall test. Different provider responses may reduce deduplication.'}

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--turns',type=int,default=8)
    parser.add_argument('--budget',type=int,default=16000)
    args=parser.parse_args()
    if args.turns < 1 or args.budget < 1: parser.error('turns and budget must be positive')
    print(json.dumps(evaluate(args.turns,args.budget), indent=2))

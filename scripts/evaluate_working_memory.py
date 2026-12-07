#!/usr/bin/env python3
"""Controlled, synthetic working-context ablation (no network/model calls).

This measures estimated input size and exact structured evidence retention,
not language-model answer quality. Use the live instructions in the docs for
actual Ollama prompt_eval_count and end-to-end factual retention.
"""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/code'))
from working_memory import CompressionConfig, compress_context, OPEN, CLOSE


def fixture(turns):
    goal = 'Find instrumental swing recordings under four minutes. Do not write to my account.'
    messages = [{'role':'system','content':'Preserve exact recording evidence and approval rules.'}]
    identities=[]
    for i in range(turns):
        mid=f'22222222-2222-4222-8222-{i+1:012d}'
        title=f'Synthetic Swing {i+1}'
        artist='Synthetic Artist'
        url=f'https://musicbrainz.org/recording/{mid}'
        row={'mbid':mid,'title':title,'artist':artist,'artist_mbids':['11111111-1111-4111-8111-111111111111'],
             'length_ms':180000,'first_release_date':'2000','source_url':url,
             'notes':('Synthetic background paragraph for testing extractive compression. '*55)}
        identities.append({k:row[k] for k in ('mbid','title','artist','artist_mbids','length_ms','first_release_date','source_url')})
        messages.extend([{'role':'user','content':goal if i==0 else 'Compare with the next candidate; retain the original constraints.'},
                         {'role':'assistant','content':'','tool_calls':[{'function':{'name':'musicbrainz_lookup_recording','arguments':{'mbid':mid}}}]},
                         {'role':'tool','tool_name':'musicbrainz_lookup_recording','content':OPEN+json.dumps({'ok':True,'tool':'musicbrainz_lookup_recording','data':row})+CLOSE},
                         {'role':'assistant','content':f'{title} — {artist}. Recording MBID: {mid}.'}])
    messages.append({'role':'user','content':'Which of the preceding recordings meet the original constraints?'})
    return messages,identities


def evidence(messages):
    rows=[]
    for m in messages:
        text=m.get('content','')
        if not text.startswith(OPEN) or not text.endswith(CLOSE):
            continue
        result=json.loads(text[len(OPEN):-len(CLOSE)])
        for observation in ([r['observation'] for r in result['historical_tool_exchanges']]
                            if 'historical_tool_exchanges' in result else [result]):
            if observation.get('ok') and isinstance(observation.get('data'),dict):
                rows.append(observation['data'])
    return rows


def evaluate(turns=12,budget=8192):
    original,expected=fixture(turns)
    tools=[{'type':'function','function':{'name':'musicbrainz_lookup_recording','description':'Read a recording by MBID.','parameters':{'type':'object','properties':{'mbid':{'type':'string'}},'required':['mbid']}}}]
    runs={}
    for enabled in (False,True):
        result=compress_context(original,tools=tools,budget=budget,config=CompressionConfig(enabled=enabled))
        actual=evidence(result.messages)
        retained=sum(any(all(row.get(k)==v for k,v in item.items()) for row in actual) for item in expected)
        protected=[m for m in result.messages if m['role'] in ('system','user')]==[m for m in original if m['role'] in ('system','user')]
        runs['compression_on' if enabled else 'compression_off']={**result.trace_fields(),
            'structured_records_retained':retained,'structured_records_expected':len(expected),
            'protected_messages_identical':protected,'message_count':len(result.messages)}
    off,on=runs['compression_off'],runs['compression_on']
    return {'fixture':'synthetic long multi-turn transcript; not live music data','turns':turns,
            'estimated_reduction_percent':round(100*(off['estimated_tokens_after']-on['estimated_tokens_after'])/off['estimated_tokens_after'],2),
            'runs':runs,'limits':'Estimated size only. Structured fixture retention does not measure arbitrary prose or LLM recall accuracy.'}


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--turns',type=int,default=12)
    parser.add_argument('--budget',type=int,default=8192)
    args=parser.parse_args()
    if args.turns<1 or args.budget<1: parser.error('turns and budget must be positive')
    report=evaluate(args.turns,args.budget)
    print(json.dumps(report,indent=2))
    assert all(r['protected_messages_identical'] and r['structured_records_retained']==r['structured_records_expected'] for r in report['runs'].values())

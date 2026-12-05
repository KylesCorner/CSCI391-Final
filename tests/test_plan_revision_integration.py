"""Actual EncoreAgent + ReAct + composite integration, mocked provider responses."""
import json
import pytest
from test_history_composites_integration import Provider, ChooseEligible
from test_planning_integration import PlannedLocal
from test_history_composites import ok
from execution import RunStatus
from agent import EncoreAgent


class ThreeBadCandidates(Provider):
    bad = ('Fixture rejected A','Fixture rejected B','Fixture rejected C')

    def response(self,name,args):
        if name=='wikipedia_music_on_this_day':
            result=super().response(name,args)
            result['data']['matches'][:0]=[
                {'type':'deaths','year':2018,'article':{'title':title,'summary':'jazz musician'}}
                for title in self.bad]
            return result
        if name=='wikipedia_summary' and args['title'] in self.bad:
            self.calls.append((name,dict(args)))
            # HTTP success is not verified evidence: date intentionally wrong.
            title=args['title']
            return ok(name,{'title':title,'source_url':'https://en.wikipedia.org/wiki/'+title.replace(' ','_'),
                            'result':{'title':title,'summary':f'{title} (January 1, 1900 – January 24, 2018) was a jazz musician.'}})
        return super().response(name,args)


@pytest.mark.parametrize('planning',[False,True])
def test_three_rejected_candidates_then_valid_candidate(tmp_path,monkeypatch,planning):
    monkeypatch.chdir(tmp_path)
    provider=ThreeBadCandidates(1)
    local=PlannedLocal(False) if planning else ChooseEligible()
    with EncoreAgent(local=local,brainz=provider,wikipedia=provider,history_composites=True,
                     planning=planning,max_steps=25,max_tool_calls=35) as agent:
        result=agent.ask(provider.prompt,allow_cloud=False)
        trace=[json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert result.status==RunStatus.ANSWERED and 'Hugh Masekela' in result.answer
    titles=[args['title'] for name,args in provider.calls if name=='wikipedia_summary']
    assert titles==[*provider.bad,'Hugh Masekela']
    assert all(title not in result.answer for title in provider.bad)
    assert len(provider.calls)==8 and not result.used_openai
    revisions=[e for e in trace if e['event']=='plan_revision']
    if planning:
        assert len(revisions)==1 and revisions[0]['failed_no_progress']==3
        assert '[!]' in '\n'.join(revisions[0]['previous_markdown_lines'])
        assert revisions[0]['preserved_steps']==['discovery']
        assert revisions[0]['stage_reads']==3
        final=next(e for e in trace if e['event']=='plan_complete')
        assert final['complete'] and final['revisions']==1
        assert final['stage_reads']['investigation']==7
    else:
        assert not revisions

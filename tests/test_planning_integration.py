"""Full repository-level acceptance tests; requires Encore's normal uv environment."""
import json
import pytest
from test_history_composites_integration import Provider, ChooseEligible
from test_plan_executor import markdown
import agent as agent_module
from agent import EncoreAgent
from execution import RunStatus


class PlannedLocal(ChooseEligible):
    def __init__(self, personalized):
        super().__init__()
        self.personalized = personalized
        self.generations = 0
        self.contexts = []

    def generate(self, prompt, *, system=None):
        self.generations += 1
        assert 'Execution contract' in system
        return markdown(self.personalized)

    def chat(self, messages, *, tools):
        self.contexts.append(messages)
        assert any('Current plan' in m['content'] for m in messages)
        return super().chat(messages, tools=tools)


@pytest.mark.parametrize('index', [0, 1, 2])
def test_three_goldens_with_planning(tmp_path, monkeypatch, index):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('LISTENBRAINZ_USER','fixture-account')
    provider=Provider(index)
    monkeypatch.setattr(agent_module,'requested_day',lambda prompt:(provider.month,provider.day))
    local=PlannedLocal(index==2)
    with EncoreAgent(local=local,brainz=provider,wikipedia=provider,
                     history_composites=True,planning=True,max_steps=25,max_tool_calls=35) as agent:
        result=agent.ask(provider.prompt,allow_cloud=False)
        events=[json.loads(line) for line in agent.trace.path.read_text().splitlines()]
    assert result.status==RunStatus.ANSWERED
    assert all(name in result.answer for name in provider.names)
    assert local.generations==1 and local.contexts
    assert sum(e['event']=='plan' for e in events)==1
    final=next(e for e in events if e['event']=='plan_complete')
    assert final['complete'] and all('[x]' in line for line in final['markdown_lines'])
    assert any(e['event']=='plan_step_attempt' for e in events)
    assert not result.used_openai
    assert len(provider.calls)<=34


def test_planner_failure_stops_before_history_reads(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    provider=Provider(0)
    class Bad(PlannedLocal):
        def generate(self,prompt,*,system=None):
            self.generations+=1
            return 'invalid'
    local=Bad(False)
    with EncoreAgent(local=local,brainz=provider,wikipedia=provider,history_composites=True,
                     planning=True,max_steps=25,max_tool_calls=35) as agent:
        result=agent.ask(provider.prompt,allow_cloud=False)
    assert result.status==RunStatus.LOW_CONFIDENCE and not provider.calls
    assert local.generations==2 and result.steps==0

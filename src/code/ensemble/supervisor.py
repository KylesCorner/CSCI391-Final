"""CLI-facing integration of the checkpointed ensemble with Encore's existing agent.

No import of the live providers until the caller constructs the existing runtime.
The old EncoreAgent remains the experimental control. The ensemble owns only
read-only On This Day turns; other requests stay on the original path.
"""
from __future__ import annotations

import calendar
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from time import monotonic
from uuid import uuid4

from .checkpoints import Checkpoints, CheckpointError
from .messages import Request
from .pipeline import Pipeline, STAGES
from .specialists import build_specialists

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CHECKPOINTS = ROOT / 'checkpoints' / 'ensemble.sqlite3'


def scope_for(environ):
    value = environ.get('ENCORE_USER_ID') or environ.get('LISTENBRAINZ_USER')
    return value if isinstance(value, str) and value.strip() and '\x00' not in value else None


def account_binding(request, environ):
    """Bind a personalized resume to the same configured statistics account."""
    if not request.personalized:
        return 'public-v2'
    username = environ.get('LISTENBRAINZ_USER', '').strip()
    return 'account-v2:' + hashlib.sha256(username.encode()).hexdigest()


# The wire format does not encode arbitrary user constraints. Route unknown
# vocabulary conservatively to the original workflow instead of dropping it.
_SUPPORTED_WORDS = set("""what happened in music history on give me find sourced events event related
verified recordings recording musicbrainz involving jazz musicians musician connect to a an the and build this day
playlist playlists for based my listenbrainz tastes preferences listening top artists artist habits
omit any without reliable date match track tracks song songs distinct different historical
birth birthdates births birthday birthdays born death deaths died deceased featuring who were was
only today please read draft unsaved no save do not it of using with return list show include
or as is be personalized personalization""".split())


def normalize_request(prompt, *, run_id=None):
    from history_evidence import (is_history_recording_request, requested_day,
                                  requested_genre, _requested_count)
    from history_request import (event_kinds, event_only, is_playlist, save_requested,
                                 tokens, MONTHS, NUMBERS, _day, phrase)
    from history_preferences import requested_personalization, DEFAULT_PLAYLIST_SIZE, DEFAULT_PERSONALIZED_EVENT_COUNT
    if not is_history_recording_request(prompt) or event_only(prompt) or save_requested(prompt):
        return None
    # Only read-only generic calendar requests are supported. Do not let a
    # positive write, named artist, named playlist, or arbitrary qualifier
    # disappear during normalization. Recognize the existing golden omission
    # phrase and explicit draft-only instruction; other negations fall back.
    text = phrase(prompt)
    for allowed in ('omit any event without a reliable date or recording match', 'do not save it',
                    'do not save the playlist', 'without personalization', 'without my listenbrainz tastes'):
        text = (' ' + text + ' ').replace(' ' + allowed + ' ', ' ').strip()
    words = text.split()
    if set(words) & {'save','create','not','no','without','omit'}:
        return None
    if sum(w in MONTHS for w in words) > 1:
        return None
    if any(w not in _SUPPORTED_WORDS and w not in MONTHS and w not in NUMBERS and _day(w) is None
           and not (w.isascii() and w.isdigit() and len(w) <= 3) for w in words):
        return None
    if 'only' in words and len(event_kinds(prompt)) != 1:
        return None
    genre = requested_genre(prompt)
    if genre == 'unsupported':
        return None
    month, day = requested_day(prompt)
    personal, playlist = requested_personalization(prompt), is_playlist(prompt)
    count = _requested_count(prompt) or (DEFAULT_PLAYLIST_SIZE if playlist else DEFAULT_PERSONALIZED_EVENT_COUNT if personal else 1)
    return Request(run_id=run_id or uuid4().hex, month=month, day=day,
                   genre=genre, personalized=personal, playlist=playlist,
                   kinds=tuple(sorted(event_kinds(prompt))), count=count)


def canonical_prompt(req):
    # No original user prose, session transcript, identity or private statistics.
    genre = ' jazz' if req.genre == 'jazz' else ''
    kind = 'births only' if req.kinds == ('births',) else 'deaths only' if req.kinds == ('deaths',) else 'births and deaths'
    task = f'Build a {req.count}-track{genre} On This Day playlist' if req.playlist else f'Find {req.count} sourced{genre} music-history events and verified related recordings'
    return (task + f' on {calendar.month_name[req.month]} {req.day} ({kind}). '
            + ('Rank using configured listening preferences. ' if req.personalized else '')
            + 'Return a read-only list, not a saved playlist.')


def selected_matches(req, result):
    if result.status == 'policy_halt' or 'matching' not in result.messages:
        return ()
    matches = result.messages['matching'].matches
    if 'curation' not in result.messages:
        return matches[:req.count]
    lookup = {m.recording_mbid: m for m in matches}
    return tuple(lookup[mbid] for mbid in result.messages['curation'].recording_mbids)


def render(req, outcome, tool_log=()):
    from execution import AgentResult, RunStatus
    status = RunStatus(outcome.status)
    if status == RunStatus.POLICY_HALT:
        return AgentResult(answer='Pipeline stopped by the read-only execution policy. No playlist was changed.',
                           steps=outcome.steps, status=status, confidence='low', tool_log=list(tool_log))
    rows = selected_matches(req, outcome)
    lines = [f'On This Day — {calendar.month_name[req.month]} {req.day}', '']
    sources = []
    if not rows:
        lines.append('No defensible date-verified musician/recording pair was found in this run. This does not establish that no historical events exist.')
    for i, row in enumerate(rows, 1):
        event = row.event
        verb = 'was born' if event.kind == 'births' else 'died'
        url = f'https://musicbrainz.org/recording/{row.recording_mbid}'
        lines.extend([f'{i}. {event.artist} {verb} on {event.event_date.isoformat()}.',
                      f'   Wikipedia: {event.source_url}',
                      f'   Related recording: {row.title} — {row.credit}',
                      f'   MusicBrainz: {url}', f'   Recording MBID: {row.recording_mbid}', ''])
        sources.extend((event.source_url, url))
        if row.structured_date:
            artist_url = f'https://musicbrainz.org/artist/{row.artist_mbid}'
            lines.insert(len(lines)-1, f'   Structured lifespan: {artist_url}')
            sources.append(artist_url)
        if row.band_mbid is not None:
            relation = f'https://musicbrainz.org/artist/{row.artist_mbid}/relationships'
            lines.insert(len(lines)-1, f'   Band association: {row.band_name} (documented membership; individual performance not verified). {relation}')
            sources.append(relation)
        if req.personalized:
            cur = outcome.messages.get('curation')
            taste = next((t for t in cur.taste if t.recording_mbid == row.recording_mbid), None) if cur else None
            explanation = ('direct artist MBID match' if taste.kind == 'direct' else
                'shared catalog genre (' + ', '.join(taste.genres) + f'; {taste.supporters} sampled top artist(s); indirect taste match)'
                ) if taste else 'no established preference evidence'
            lines.insert(len(lines)-1, '   Preference evidence: ' + explanation + '.')
    if rows:
        lines.append('Related recordings are catalog matches, not claims about their release dates.')
    if len(rows) < req.count:
        unit = 'recordings' if req.playlist else 'event/recording pairs'
        lines.append(f'Only {len(rows)} of {req.count} requested {unit} could be verified.')
    absent = set(req.kinds) - {m.event.kind for m in rows}
    if absent:
        lines.append('No verified ' + ' or '.join(sorted(absent)) + ' are represented; the bounded search is not exhaustive.')
    if req.genre == 'jazz':
        lines.append('Jazz relevance is checked using conservative biography-lead patterns.')
    if req.personalized:
        curator = outcome.messages.get('curation')
        if curator is not None and curator.personalization in {'applied','partial'} and curator.taste:
            lines.append(f'Personalization: {len(curator.taste)}/{len(rows)} returned recordings have direct artist or shared-genre preference evidence. Ranking covers investigated candidates only.')
        else:
            lines.append('Personalization unavailable; any returned recordings are unpersonalized.')
    if outcome.error_stage:
        lines.append(f'Execution stopped at {outcome.error_stage}; status: {status.value}. Completed stages remain checkpointed.')
    lines.append('This feature covers musician births and deaths only. No playlist was saved or exported.')
    return AgentResult(answer='\n'.join(lines), steps=outcome.steps, status=status,
                       confidence='medium' if status == RunStatus.ANSWERED else 'low',
                       sources=list(dict.fromkeys(sources)), tool_log=list(tool_log))


def validator_evidence(req, outcome):
    from validator import Evidence, wiki_key
    checked = Evidence(historical=True, day=(req.month, req.day), applicable=True, recording_scope=True)
    for row in selected_matches(req, outcome):
        checked.events.append({'artist': row.event.artist, 'date': row.event.event_date.isoformat(),
                               'kind': row.event.kind, 'source_url': row.event.source_url})
        mid = str(row.recording_mbid)
        checked.recordings[mid] = {'mbid': mid, 'title': row.title, 'artist': row.credit}
        checked.nonrecording_ids.add(str(row.artist_mbid))
        if row.band_mbid is not None:
            checked.nonrecording_ids.add(str(row.band_mbid))
        checked.wikipedia.add(wiki_key(row.event.source_url))
    return checked


class ScopedTrace:
    def __init__(self, trace, run_id):
        self.trace, self.run_id = trace, run_id
    def emit(self, event, **fields):
        self.trace.emit(event, **{'run_id': self.run_id, 'agent': 'supervisor', 'stage': 'supervisor', **fields})


class JudgeModel:
    """Instrument the existing validator's bounded generate calls, never tool chat."""
    def __init__(self, model, trace, provider):
        self.model, self.trace, self.provider = model, trace, provider
        self.calls = 0
    def generate(self, prompt, *, system=None):
        self.calls += 1
        start = monotonic()
        status = 'error'
        try:
            text = self.model.generate(prompt, system=system)
            status = 'ok'
            return text
        finally:
            self.trace.emit('llm_call', provider=self.provider, purpose='validator', status=status,
                            elapsed_ms=round((monotonic()-start)*1000,3))
            metrics = getattr(self.model, 'last_metrics', {})
            if self.provider == 'ollama' and isinstance(metrics, dict) and metrics:
                numeric = {k:v for k,v in metrics.items() if type(v) in (int,float)}
                self.trace.emit('ollama_metrics', **numeric)


def cloud_allowed(req, agent, allow_cloud):
    return (allow_cloud and not req.personalized and not agent.session_context.private
            and agent.episodic is None and getattr(agent, 'runtime_mode', 'online') == 'online')


class Supervisor:
    def __init__(self, agent, *, checkpoint_path=DEFAULT_CHECKPOINTS, enabled=True,
                 judge='local', environ=None, announce=None):
        self.agent = agent
        self.path = Path(checkpoint_path)
        self.enabled, self.judge = enabled, judge
        self.environ = os.environ if environ is None else environ
        self.announce = announce or (lambda run_id: None)
        self.last_metadata = None

    def _check_judge(self, req, allow_cloud):
        if self.judge == 'openai' and (not self.agent.validator_enabled or not cloud_allowed(req,self.agent,allow_cloud)):
            raise ValueError('OpenAI ensemble judge requires online public non-personalized inference, validator enabled, and --disable episodic (not --local-only).')

    def ask(self, prompt, *, deep=False, allow_cloud=True):
        agent = self.agent
        self.last_metadata = None
        # Observe policy even before selecting the architecture. Private turns
        # use the existing non-checkpointed single-agent path.
        agent.session_context.observe_request(prompt)
        scope = scope_for(self.environ)
        if (not self.enabled or deep or not scope or agent.session_context.private
                or getattr(agent, 'runtime_mode', 'online') != 'online'):
            req = None
        else:
            try:
                req = normalize_request(prompt)
            except ValueError:
                req = None  # baseline supplies its established invalid-date response
        if req is None:
            if self.judge == 'openai':
                raise ValueError('OpenAI ensemble judge requires a supported public On This Day request.')
            agent.trace.emit('ensemble_route', architecture='single_agent', reason='disabled_or_outside_supported_read_only_slice')
            return agent.ask(prompt, deep=deep, allow_cloud=allow_cloud)
        self._check_judge(req, allow_cloud)
        return self._execute(req, scope, prompt=prompt, resumed=False, allow_cloud=allow_cloud)

    def resume(self, run_id, *, allow_cloud=True):
        self.last_metadata = None
        if not self.enabled or getattr(self.agent,'runtime_mode','online') != 'online' or self.agent.session_context.private:
            raise ValueError('Resume requires an enabled online ensemble and non-private session.')
        scope = scope_for(self.environ)
        if not scope or not self.path.exists():
            raise CheckpointError('run not found in this scope')
        store = Checkpoints(self.path)
        req, _, _ = store.load(scope, run_id)
        if store.run_settings(scope, run_id)[2] != account_binding(req, self.environ):
            raise CheckpointError('configured account or run configuration changed')
        self._check_judge(req, allow_cloud)
        return self._execute(req, scope, prompt=canonical_prompt(req), resumed=True, allow_cloud=allow_cloud, store=store)

    def _execute(self, req, scope, *, prompt, resumed, allow_cloud, store=None):
        agent = self.agent
        agent.last_episodic_status = None
        trace = ScopedTrace(agent.trace, req.run_id)
        for provider in (getattr(agent, "brainz", None), getattr(agent, "wikipedia", None)):
            if hasattr(provider, "retry_trace"):
                provider.retry_trace = agent.trace
        mcp = getattr(getattr(agent, "wikipedia", None), "mcp", None)
        if mcp is not None:
            mcp.trace = agent.trace
        store = store if store is not None else Checkpoints(self.path)
        if resumed:
            self.announce(req.run_id)
        trace.emit('route', architecture='multi_agent', domains=['history','catalog'] + (['listening'] if req.personalized else []))
        trace.emit('plan_config', enabled=bool(agent.planning), scope='fixed_pipeline_dag', dynamic_planning=False)
        if agent.planning:
            trace.emit('plan', plan=['1. [ ] research: verify historical dates and sources',
                                     '2. [ ] matching: verify artist and recording MBIDs',
                                     '3. [ ] curation: rank verified recordings or document unavailable preferences'],
                       origin='python_fixed_dag')
        # Completed research needs no new MCP discovery on resume.
        saved = store.stages(scope, req.run_id) if resumed else {}
        if 'research' not in saved and not agent._wikipedia_registered:
            from tool_registry import ToolMetadata
            try:
                from trace_scope import trace_scope
                with trace_scope(run_id=req.run_id, agent='supervisor', stage='discovery'):
                    agent.registry.register_group(agent.wikipedia.discovered_definitions(), agent.wikipedia.execute_tool,
                                                  metadata=ToolMetadata(source='Wikipedia', cost='free', read_only=True))
                agent._wikipedia_registered = True
            except Exception:
                trace.emit('mcp_unavailable', status='error')
        agents = build_specialists(model=agent.local, registry=agent.registry, trace=trace,
                                   username=self.environ.get('LISTENBRAINZ_USER',''))
        pipeline = Pipeline(store=store, registry=agent.registry, agents=agents, trace=trace)
        binding = account_binding(req,self.environ)
        if resumed:
            outcome = pipeline.resume(scope, req.run_id, account_binding=binding)
        else:
            outcome = pipeline.start(scope, req, max_steps=agent.max_steps,
                                     max_tool_calls=agent.max_tool_calls, account_binding=binding, on_started=self.announce)
        if agent.planning:
            trace.emit('plan_update', completed=list(outcome.completed), remaining=[s for s in STAGES if s not in outcome.completed], status=outcome.status)
        result = render(req, outcome, pipeline.tool_log)
        evidence = validator_evidence(req, outcome)
        from episodic import OutcomeTrace
        from validator import FinalAnswerValidator, violations
        from execution import RunStatus
        validation_trace = OutcomeTrace(trace)
        judge = None
        cloud_model = None
        if agent.validator_enabled and result.status in {RunStatus.ANSWERED,RunStatus.LOW_CONFIDENCE}:
            try:
                if self.judge == 'openai':
                    if not cloud_allowed(req,agent,allow_cloud):
                        raise ValueError('cloud policy denied')
                    from llm import LLM
                    cloud_model = LLM('openai')
                    judge = JudgeModel(cloud_model, trace, 'openai')
                else:
                    judge = JudgeModel(agent.local, trace, 'ollama')
                # Always use canonical public request and typed verified evidence,
                # never original prose, raw provider responses or memory.
                original = replace(result, sources=list(result.sources))
                result = FinalAnswerValidator(judge, validation_trace).validate(
                    result, canonical_prompt(req), evidence, historical_revision=lambda: replace(original))
            except Exception as exc:
                trace.emit('validator_error', stage='supervisor', error_type=type(exc).__name__, fail_open=True)
                validation_trace.emit('validator_outcome', outcome='fail_open', revisions=0)
            finally:
                if cloud_model is not None:
                    try: cloud_model.close()
                    except Exception: trace.emit('cloud_close_error')
        else:
            validation_trace.emit('validator_outcome', outcome='disabled' if not agent.validator_enabled else 'skipped', revisions=0)
        # An independently detected hard violation is never exposed as a certified answer.
        if violations(result,evidence):
            result = replace(result, status=RunStatus.LOW_CONFIDENCE if result.status in {RunStatus.ANSWERED,RunStatus.LOW_CONFIDENCE} else result.status, confidence='low', sources=[],
                             answer='I could not validate the historical claims. Unsupported details were withheld.')
            validation_trace.emit('validator_outcome',outcome='blocked',revisions=0)
        result.used_openai = bool(self.judge == 'openai' and judge and judge.calls)
        agent.session_context.observe_evidence(evidence)
        agent._history.extend([{'role':'user','content':prompt},{'role':'assistant','content':result.answer}])
        # The supervisor alone can write episodic memory. Resumed turns never
        # write a second episode; partial/private/unvalidated runs are not saved.
        if agent.episodic is not None:
            if resumed or agent.session_context.private or result.status != RunStatus.ANSWERED or validation_trace.outcome != 'pass':
                agent.last_episodic_status = 'skipped'
                trace.emit('episodic_skip',reason='resume_or_unvalidated_result')
            else:
                try:
                    agent.last_episodic_status = agent.episodic.remember(prompt,result,validation_trace.outcome,result.tool_log,trace)
                except Exception as exc:
                    agent.last_episodic_status = 'error'
                    trace.emit('episodic_error',operation='write',error_type=type(exc).__name__)
        self.last_metadata = {'run_id':req.run_id,'architecture':'multi_agent','steps':result.steps,
                              'tool_calls':store.run_settings(scope,req.run_id)[1],
                              'completed_stages':list(outcome.completed),'resumed':resumed,
                              'used_openai':result.used_openai,'judge':self.judge}
        trace.emit('turn_result', status=result.status.value, confidence=result.confidence,
                   source_count=len(result.sources), **{k:v for k,v in self.last_metadata.items() if k!='run_id'})
        return result

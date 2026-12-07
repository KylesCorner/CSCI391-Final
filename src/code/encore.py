"""Ensemble-aware Encore entry point. agent.py stays the single-agent control.

Run: uv run python src/code/encore.py --local-only "On This Day ..."
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import sys

from ensemble.checkpoints import Checkpoints, CheckpointError
from ensemble.supervisor import DEFAULT_CHECKPOINTS, Supervisor, scope_for


def validate_args(parser, args):
    if getattr(args,"inject",None) and (not args.local_only or args.mode != "online" or
            args.resume or args.forget or args.memory or args.interactive or args.deep or
            args.fault or args.ensemble_judge != "local" or args.offline_model is not None or not args.prompt):
        parser.error("--inject requires one online --local-only prompt; incompatible with resume, admin, interactive, deep, offline and other faults")
    if args.forget or args.memory:
        if (args.mode != 'online' or args.offline_model is not None or args.prompt or args.interactive
                or args.deep or args.fault or args.ensemble_judge != 'local'):
            parser.error('--forget/--memory are standalone local operations; no inference or prompt')
    if args.resume:
        if (not re.fullmatch(r'[0-9a-f]{32}', args.resume) or args.prompt or args.interactive
                or args.mode != 'online' or args.deep or 'multi_agent' in args.disable or args.offline_model is not None or args.fault):
            parser.error('--resume requires a 32-character run ID, online ensemble mode, and no prompt/interactive/deep/fault options')
    if args.ensemble_judge == 'openai' and (args.local_only or args.mode != 'online' or args.deep
            or set(args.disable).intersection({'validator','multi_agent'}) or 'episodic' not in args.disable):
        parser.error('--ensemble-judge openai requires online mode and --disable episodic; no --local-only, --deep, --disable validator or --disable multi_agent')
    if args.offline_model is not None and args.mode != 'offline':
        parser.error('--offline-model requires --mode offline')
    if args.deep and (args.local_only or args.mode == 'offline'):
        parser.error('--deep cannot be combined with --local-only or --mode offline')
    if args.max_steps < 1 or args.max_tool_calls < 1:
        parser.error('Budgets must be positive')
    if not (args.prompt or args.interactive or args.resume or args.memory or args.forget):
        parser.error('Provide a prompt, --resume, or --interactive')


def admin_operation(memory_path, scope, checkpoint_path, *, forget, json_output=False,
                    clear_session=None, trace=None, confirm=None):
    """Preview and approve both stores; explicitly report a partial commit."""
    from memory_admin import inspect_memory, forget_memory, MemoryAdminError
    path = Path(checkpoint_path)
    confirm = input if confirm is None else confirm
    operation = 'forget' if forget else 'memory'
    notices = sys.stderr if json_output else sys.stdout
    def report(status, memory=None, checkpoint_runs=None, error=None):
        result = {'status':status,'operation':operation}
        if memory is not None:
            result.update(memory.as_dict(), memory_total=memory.total)
        if checkpoint_runs is not None: result['checkpoint_runs'] = checkpoint_runs
        if error: result['error'] = error
        if json_output:
            print(json.dumps(result))
        elif error:
            print(error)
        elif status == 'cancelled':
            print('Cancelled; no memory or checkpoint changes made.')
        elif status == 'deleted':
            print(f'Deleted {memory.total} recall records and {checkpoint_runs} checkpoint runs; preserved {memory.creations} playlist safety ledger records.')
        else:
            print(f'Preferences: {memory.preferences}; entries: {memory.entries}; episodes: {memory.episodes_v1}; checkpoint runs: {checkpoint_runs}; retained playlist ledger: {memory.creations}.')
    try:
        preview = inspect_memory(memory_path, scope)
        count = Checkpoints.preview_count(path,scope)
        if not forget:
            report('inspected',preview,count); return True
        print(f'Delete {preview.total} recall records and {count} ensemble checkpoint runs for the configured user?',file=notices)
        print(f'Preserve {preview.creations} playlist safety ledger records, other users and remote data. Stop other Encore processes first. Only the selected checkpoint database is included; logs and backups are not erased.',file=notices)
        try:
            if json_output: print('Type yes to confirm: ',file=notices,end='',flush=True)
            approved = confirm('' if json_output else 'Type yes to confirm: ')
        except (EOFError,KeyboardInterrupt): approved = ''
        if approved.strip().casefold() != 'yes':
            report('cancelled'); return False
        # Check both previews before committing either deletion. Independent DB
        # commits cannot be atomic; a failure in the second must be explicit.
        if Checkpoints.preview_count(path,scope) != count:
            raise CheckpointError('checkpoint store changed after preview; repeat forget')
        deleted = forget_memory(memory_path,scope,expected=preview)
    except (MemoryAdminError,CheckpointError,OSError) as exc:
        report('error',error=str(exc)); return False
    try:
        if clear_session is not None: clear_session()
        removed = Checkpoints(path).forget(scope,expected_count=count) if path.exists() else 0
        if removed != count: raise CheckpointError('checkpoint store changed after preview')
    except Exception as exc:
        report('partial',deleted,error=f'Recall memory deletion committed; checkpoint deletion or session reset could not be confirmed ({type(exc).__name__}). Stop other Encore processes and repeat --forget.')
        return False
    if trace is not None:
        try:
            trace.emit('memory_forget',deleted_preferences=deleted.preferences,deleted_entries=deleted.entries,
                       deleted_episodes=deleted.episodes_v1,preserved_creations=deleted.creations,
                       session_cleared=clear_session is not None)
            trace.emit('checkpoint_forget',deleted_runs=removed)
        except Exception:
            print('Deletion committed; audit trace unavailable.',file=notices)
    report('deleted',deleted,removed); return True


def display(supervisor, agent, result, *, json_output, debug):
    metadata = supervisor.last_metadata or {'architecture':'single_agent','steps':result.steps,
                                            'used_openai':result.used_openai}
    if json_output:
        print(json.dumps({**result.final_answer, **metadata}, ensure_ascii=False))
    else:
        print(result.answer)
        if result.status.value != 'answered' and not debug:
            print(f'[{result.status.value}; confidence: {result.confidence}]')
    if agent.last_episodic_status == 'error':
        print('Episodic memory: this turn was not saved because memory processing failed.', file=sys.stderr)
    elif agent.last_episodic_status == 'verify_before_using':
        print('Episodic memory: summary quarantined; it will not be used as recall evidence.', file=sys.stderr)
    elif debug and agent.last_episodic_status is not None:
        print(f'Episodic memory: {agent.last_episodic_status}', file=sys.stderr)
    if debug:
        print(f"Trace: {agent.trace.path}", file=sys.stderr)
        print(f"Architecture: {metadata['architecture']} | Steps: {result.steps} | OpenAI used: {result.used_openai}", file=sys.stderr)
        print(f'Status: {result.status.value} | Confidence: {result.confidence}', file=sys.stderr)
        if supervisor.last_metadata:
            print('Ensemble: ' + json.dumps(metadata), file=sys.stderr)
        from history_composites import expand_history_log
        for event in expand_history_log(result.tool_log):
            name = event.get('tool','unknown')
            status = 'ok' if event.get('result',{}).get('ok') else 'error'
            # Don't echo account arguments, private observations or provider error prose.
            print(f'  {name}: {status}', file=sys.stderr)


def main(argv=None):
    from dotenv import load_dotenv
    from cli import build_parser, resolve_features
    load_dotenv()
    parser = build_parser(ensemble=True)
    args = parser.parse_args(argv)
    validate_args(parser,args)
    fault_spec = None
    if args.inject:
        from mcp_faults import load_fault
        try:
            fault_spec = load_fault(args.inject)
        except (OSError, ValueError, TypeError) as exc:
            parser.error(str(exc))
        # Explicit experimental mode uses isolated memory and no account writes.
        args.disable = list(dict.fromkeys([*args.disable, "episodic", "semantic"]))
        print("MCP FAULT EXPERIMENT: local inference, isolated recall, writes denied; provider reads remain live.", file=sys.stderr)
    path = Path(args.checkpoint_db) if args.checkpoint_db else DEFAULT_CHECKPOINTS
    if fault_spec is not None and not args.checkpoint_db:
        from uuid import uuid4
        path = DEFAULT_CHECKPOINTS.parent / ("fault-" + uuid4().hex) / "ensemble.sqlite3"
        print(f"Fault experiment checkpoint database: {path}", file=sys.stderr)
    if args.forget or args.memory:
        from memory_admin import DEFAULT_PATH
        from tracing import Trace
        scope = scope_for(os.environ)
        if not scope: parser.error('Configure ENCORE_USER_ID or LISTENBRAINZ_USER for memory administration')
        try:
            success = admin_operation(DEFAULT_PATH, scope, path, forget=args.forget,
                                      json_output=args.json, trace=Trace() if args.forget else None)
        except (CheckpointError, OSError) as exc:
            parser.error(str(exc))
        if not success: raise SystemExit(1)
        return
    args = resolve_features(parser,args,os.environ)
    if args.resume and not scope_for(os.environ):
        parser.error('Resume requires ENCORE_USER_ID or LISTENBRAINZ_USER')
    if args.debug:
        logger = logging.getLogger('encore.ollama')
        logger.setLevel(logging.INFO)
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter('%(message)s'))
        logger.addHandler(handler)
        logger.propagate = False
    from working_memory import CompressionConfig
    try:
        working_memory = CompressionConfig(enabled=args.working_memory, threshold=args.compression_threshold,
                                           keep_recent=args.compression_keep_recent)
    except ValueError as exc:
        parser.error(str(exc))
    from runtime_modes import runtime_agent, loopback_url
    if args.mode == 'offline':
        if args.offline_model == 'ollama':
            try: loopback_url(os.getenv('OLLAMA_BASE_URL','http://127.0.0.1:11434'))
            except ValueError as exc: parser.error(str(exc))
        print('OFFLINE: synthetic fixtures only; original single-agent runtime; no live music data or account writes.', file=sys.stderr)
    allow_cloud = args.mode == 'online' and not args.local_only and not args.episodic

    def approve(name, arguments):
        # Only the existing single-agent executor can invoke this callback.
        from tracing import scrub
        print(f'Proposed change: {name} {json.dumps(scrub(arguments), ensure_ascii=False)}', file=sys.stderr)
        try: return input('Approve this exact change? Type yes: ').strip().casefold() == 'yes'
        except (EOFError,KeyboardInterrupt): return False

    from agent import EncoreAgent
    from functools import partial
    runtime = partial(runtime_agent, EncoreAgent)
    if fault_spec is not None:
        from mcp_faults import fault_runtime
        runtime = partial(fault_runtime, fault_spec, EncoreAgent, runtime_agent)
    with runtime(mode=args.mode, offline_model=args.offline_model or 'scripted',
                       fault=args.fault, retries=args.retries, max_steps=args.max_steps,
                       max_tool_calls=args.max_tool_calls, approve=approve,
                       history_composites=args.history_composites, planning=args.planning,
                       validator='validator' not in args.disable, enable_episodic=args.episodic,
                       enable_semantic=args.semantic, working_memory=working_memory) as agent:
        supervisor = Supervisor(agent, checkpoint_path=path, enabled='multi_agent' not in args.disable,
                                judge=args.ensemble_judge,
                                announce=lambda run_id: print(f'Ensemble run ID: {run_id}', file=sys.stderr, flush=True))
        def ask(prompt):
            return supervisor.ask(prompt, deep=args.deep, allow_cloud=allow_cloud)
        def show(result):
            display(supervisor,agent,result,json_output=args.json,debug=args.debug)
        try:
            if args.resume: show(supervisor.resume(args.resume,allow_cloud=allow_cloud))
            elif args.prompt: show(ask(' '.join(args.prompt)))
        except (CheckpointError, ValueError, OSError) as exc:
            parser.error(str(exc))
        while args.interactive:
            try: prompt = input('You (/exit, /clear, /memory, /forget): ').strip()
            except (EOFError,KeyboardInterrupt): break
            if prompt == '/exit': break
            if prompt == '/clear': agent.clear_conversation(); continue
            if prompt in {'/memory','/forget'}:
                if args.mode == 'offline':
                    print('Memory administration is unavailable in isolated offline mode.',file=sys.stderr); continue
                scope = scope_for(os.environ)
                if not scope:
                    print('Configure a user identity for memory administration.',file=sys.stderr); continue
                try:
                    admin_operation(agent.music.memory_path,scope,path,forget=prompt=='/forget',json_output=args.json,
                                    clear_session=agent.clear_after_forget if prompt=='/forget' else None,
                                    trace=agent.trace if prompt=='/forget' else None)
                except (CheckpointError,OSError) as exc: print(str(exc),file=sys.stderr)
                continue
            if prompt:
                try: show(ask(prompt))
                except (CheckpointError,ValueError,OSError) as exc: print(str(exc),file=sys.stderr)


if __name__ == '__main__':
    main()

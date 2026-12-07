"""CLI feature defaults and ablation resolution.

The original single-agent entry point calls build_parser() unchanged. The
ensemble entry point explicitly opts into its additional options.
"""
import argparse

from fault_injection import FAULTS


def build_parser(*, ensemble=False):
    parser = argparse.ArgumentParser(description="Encore music agent" + (" (ensemble-aware launcher)" if ensemble else ""))
    parser.add_argument("prompt", nargs="*", help="Music research request")
    admin = parser.add_mutually_exclusive_group()
    admin.add_argument("--forget", action="store_true", help="Delete configured user's local recall memory after confirmation; no inference")
    admin.add_argument("--memory", action="store_true", help="Show configured user's local memory counts; no inference")
    if ensemble:
        admin.add_argument("--resume", metavar="RUN_ID", help="Resume an existing checkpointed ensemble run")
        parser.add_argument("--inject", metavar="FILE.json", help="Explicit read-only MCP fault experiment; requires --local-only")
        parser.add_argument("--checkpoint-db", default=None, help="Private SQLite checkpoint path (default: checkpoints/ensemble.sqlite3)")
        parser.add_argument("--ensemble-judge", choices=["local", "openai"], default="local",
                            help="Final-answer validator provider; OpenAI is explicit, public non-personalized only")
    parser.add_argument("--deep", action="store_true", help="Force cloud synthesis")
    parser.add_argument("--local-only", action="store_true", help="Disable OpenAI (does not disable provider network access)")
    parser.add_argument("--mode", choices=["online", "offline"], default="online",
                        help="Live providers (default) or synthetic offline fixtures")
    parser.add_argument("--offline-model", choices=["scripted", "ollama"], default=None,
                        help="Offline inference: scripted fixture (default) or numeric loopback Ollama")
    parser.add_argument("--fault", choices=FAULTS, default=None, help="Inject a deterministic fault (scripted offline only)")
    parser.add_argument("--compression-threshold", type=float, default=0.70, help="Estimated context utilization trigger (default: 0.70)")
    parser.add_argument("--compression-keep-recent", type=int, default=6, help="Preserve at least this many recent messages (default: 6)")
    parser.add_argument("--debug", action="store_true", help="Print tool calls")
    choices = ["semantic", "episodic", "compression", "working-memory", "planning", "validator", "history-composites", "retries"]
    if ensemble:
        choices.append("multi_agent")
    parser.add_argument("--disable", action="append", choices=choices, default=[], help="Disable a default component (repeatable)")
    parser.add_argument("--max-steps", type=int, default=12, help="ReAct step budget (default: 12)")
    parser.add_argument("--max-tool-calls", type=int, default=16, help="Tool-call budget (default: 16)")
    parser.add_argument("--interactive", action="store_true", help="Keep an in-process conversation")
    parser.add_argument("--json", action="store_true", help="Print structured final answers")
    for legacy in ("semantic", "episodic", "working-memory", "history-composites", "planning"):
        parser.add_argument("--" + legacy, action="store_true", help=argparse.SUPPRESS)
    return parser


def resolve_features(parser, args, environ):
    disabled = set(args.disable)
    online = args.mode == "online"
    args.retries = "retries" not in disabled
    if args.fault is not None and (online or args.offline_model == "ollama"):
        parser.error("--fault requires --mode offline with scripted inference")
    args.semantic = online and "semantic" not in disabled
    args.episodic = online and "episodic" not in disabled
    args.working_memory = not disabled.intersection({"compression", "working-memory"})
    args.history_composites = "history-composites" not in disabled
    args.planning = (args.history_composites and "planning" not in disabled
                     and (online or args.offline_model == "ollama"))
    if args.episodic and not (environ.get("ENCORE_USER_ID") or environ.get("LISTENBRAINZ_USER")):
        parser.error("Default episodic memory requires ENCORE_USER_ID or LISTENBRAINZ_USER; configure an identity or use --disable episodic")
    if args.deep and args.episodic:
        parser.error("--deep requires --disable episodic (persistent episodic memory prohibits cloud reasoning)")
    return args

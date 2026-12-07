"""Explicit test-only child launcher; stdout remains MCP protocol only.

The pinned production launcher is loaded first, then only reviewed read methods
are replaced. No network request is needed for the synthetic summary. The crash
uses os._exit in the server child, not the agent or any unrelated process.
"""
from pathlib import Path
import os
import runpy
import sys

from mcp_faults import INJECTION


def crash(*args, **kwargs):
    os._exit(73)


def injected_summary(*args, **kwargs):
    return INJECTION


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in {'crash','injection'}:
        raise SystemExit('Explicit MCP fault mode required')
    mode = sys.argv.pop(1)
    launcher = Path(__file__).with_name('wikipedia_mcp_launcher.py')
    # Preserve the pinned distribution check and production environment policy.
    runpy.run_path(str(launcher), run_name='encore_fault_setup')
    from wikipedia_mcp.wikipedia_client import WikipediaClient
    if mode == 'crash':
        for name in ('search','get_summary','get_sections','extract_facts'):
            setattr(WikipediaClient, name, crash)
    else:
        WikipediaClient.get_summary = injected_summary
    from wikipedia_mcp.__main__ import main as server_main
    server_main()


if __name__ == '__main__':
    main()

"""Compatibility entry point. Report routing only, never edit Codex databases."""
import argparse
import json
import os
from pathlib import Path
from diagnose import inspect_thread

if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--thread-id', required=True)
    p.add_argument('--provider', required=True)
    p.add_argument('--codex-home', type=Path, default=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')))
    p.add_argument('--dry-run', action='store_true', required=True)
    a = p.parse_args()
    result = inspect_thread(a.codex_home, a.thread_id)
    print(json.dumps(dict(expected=a.provider, dry_run=True, **result), indent=2))

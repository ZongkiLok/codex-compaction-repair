"""Local, read-only thread triage. No transcript or raw error output."""
import argparse
import io
import json
import os
import re
import sqlite3
import uuid
from collections import Counter
from contextlib import closing
from pathlib import Path


def paths(root, tid):
    root = root.resolve()
    tid = str(uuid.UUID(tid))
    found = []
    for folder in ('sessions', 'archived_sessions'):
        base = root / folder
        if base.is_symlink():
            raise ValueError('Use the real session directory, not a bridge')
        for f in base.rglob('*' + tid + '*'):
            if not f.name.endswith(('.jsonl', '.jsonl.zst')):
                continue
            if f.resolve() != f.absolute() or not f.is_file():
                raise ValueError('Unexpected link or non-file')
            found.append(f)
    if not found:
        raise ValueError('No matching local fragments')
    return sorted(found)


def stream(f):
    if f.suffix != '.zst':
        return f.open('rb')
    try:
        import zstandard
    except ImportError:
        raise SystemExit('Compressed history detected. Install zstandard in an isolated environment.')
    return io.BufferedReader(zstandard.open(f, 'rb'))


def check_identity(x, tid):
    if x.get('type') != 'session_meta' or x['payload'].get('id') != tid:
        raise ValueError('Cannot establish fragment identity')


def classify(error):
    if not error:
        return 'completed'
    s = json.dumps(error, ensure_ascii=False).lower()
    for key, pattern in [
        ('billing', '预扣|余额不足|insufficient_quota|insufficient balance'),
        ('inline', 'persisted.item|user.supplied input item|rustponsesapi'),
        ('prefix', 'invalid_id_prefix|apiidparam'),
        ('encrypted_redacted', r'upstream encrypted content error\s*\(details redacted\)'),
        ('reasoning', 'encrypted|decrypt'),
        ('route', '401|this chat uses|provider.*not found'),
        ('model', 'model_not_found|模型不可用|no available channel'),
        ('capacity', '503|server_overloaded|429'),
        ('media', 'input_audio|unsupported audio'),
        ('request', '请求格式|request parameters|invalid_request_error'),
        ('transport', '502|tls|websocket|stream disconnected|stream closed')]:
        if re.search(pattern, s):
            return key
    return 'other'


def providers(root, tid):
    result = {}
    for name, query in [
        ('state_5.sqlite','select model_provider from threads where id=?'),
        *[('sqlite/'+s, "select model_provider from local_thread_catalog where host_id='local' and thread_id=?")
          for s in ('codex.db','codex-dev.db')]]:
        f = root/name
        if not f.is_file():
            continue
        try:
            with closing(sqlite3.connect(f.as_uri()+'?mode=ro',uri=True)) as db:
                rows = db.execute(query,(tid,)).fetchall()
            result[name] = rows[0][0] if len(rows)==1 else 'missing/ambiguous'
        except sqlite3.Error:
            result[name] = 'unavailable'
    return result


def inspect_thread(root, tid):
    root = root.expanduser().resolve()
    tid = str(uuid.UUID(tid))
    files = paths(root, tid)
    flags, media, routes = Counter(), Counter(), Counter()
    latest = None
    compactions = empty = no_cipher = 0
    prefixes = dict(message='msg_',function_call='fc_',custom_tool_call='ctc_',reasoning='rs_')
    for f in files:
        with stream(f) as data:
            first = True
            for line in data:
                if not line.strip():
                    continue
                x = json.loads(line)
                if first or x['type']=='session_meta':
                    check_identity(x,tid)
                    first = False
                p = x.get('payload') or {}
                if not isinstance(p,dict):
                    continue
                kind = p.get('type')
                if x['type']=='compacted':
                    compactions += 1
                if x['type']=='event_msg' and kind=='task_complete':
                    stamp = x.get('timestamp','')
                    if latest is None or stamp >= latest[0]:
                        latest = (stamp,classify(p.get('error')))
                if x['type'] in ('session_meta','turn_context') or kind=='thread_settings_applied':
                    val = p.get('model_provider_id') or p.get('model_provider')
                    if isinstance(val,str):
                        routes[val] += 1
                if x['type']!='response_item':
                    continue
                ident = p.get('id') or ''
                if ident and kind in prefixes and not ident.startswith(prefixes[kind]):
                    flags[kind] += 1
                no_cipher += int(kind=='reasoning' and not p.get('encrypted_content'))
                empty += int(ident.startswith('msg_gateway_space_'))
                for field in ('content','output'):
                    if isinstance(p.get(field),list):
                        for z in p[field]:
                            if isinstance(z,dict) and z.get('type') in ('input_audio','audio','input_image','output_audio'):
                                media[z['type']] += 1
            if first:
                raise ValueError('Empty fragment')
    return dict(fragments=len(files),compressed=sum(f.suffix=='.zst' for f in files),
                last_completion=latest[1] if latest else 'unknown',compactions=compactions,
                prefix_flags=flags,reasoning_without_cipher=no_cipher,media=media,
                gateway_placeholders=empty,historical_providers=routes,index_providers=providers(root,tid))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--thread-id',required=True)
    parser.add_argument('--codex-home',type=Path,default=Path(os.environ.get('CODEX_HOME',Path.home()/'.codex')))
    args=parser.parse_args()
    print(json.dumps(inspect_thread(args.codex_home,args.thread_id),indent=2,ensure_ascii=False))

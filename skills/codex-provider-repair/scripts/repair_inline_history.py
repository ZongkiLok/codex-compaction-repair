#!/usr/bin/env python3
"""Clear optional remote response-item IDs for unsupported persisted-item lookup.

Dry-run by default. Never changes provider, call_id, content, or SQLite rows.
"""
import argparse
import hashlib
from diagnose import paths as discover, check_identity, stream
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

INLINE_TYPES = {'message', 'reasoning', 'function_call', 'function_call_output',
                'custom_tool_call', 'custom_tool_call_output', 'web_search_call'}


def inline_history(raw):
    if not raw.strip():
        return raw
    expected = json.loads(raw)
    if expected.get('type') != 'response_item':
        return raw
    payload = expected['payload']
    # Non-Responses collaboration records are already local; they are not
    # persisted Responses items and must pass through unchanged.
    if payload.get('type') in {'additional_tools', 'agent_message'}:
        return raw
    if payload.get('type') == 'item_reference':
        raise ValueError('ID-only item_reference requires full local content; stop and inspect')
    item_id = payload.get('id')
    if item_id is None:
        return raw
    if payload.get('type') not in INLINE_TYPES or not isinstance(item_id, str):
        raise ValueError('Unsupported response-item type or ID; stop and inspect')
    if payload['type'] == 'web_search_call' and not isinstance(payload.get('action'), dict):
        raise ValueError('Web search lacks inline action content; stop and inspect')
    kind = payload['type']
    field = {'message':'content','reasoning':'encrypted_content','function_call':'arguments',
             'custom_tool_call':'input','function_call_output':'output',
             'custom_tool_call_output':'output','web_search_call':'action'}[kind]
    if payload.get(field) is None or (kind in ('message','reasoning','web_search_call') and not payload[field]):
        raise ValueError('Incomplete inline item. Inspect the original without rewriting IDs.')
    if 'tool_call' in kind or 'function_call' in kind:
        if not payload.get('call_id'):
            raise ValueError('Missing call_id')
    literal = json.dumps(item_id).encode()
    matches = list(re.finditer(rb'("id"\s*:\s*)' + re.escape(literal), raw))
    if len(matches) != 1:
        raise ValueError('Ambiguous item ID span; nothing written')
    match = matches[0]
    start, end = match.start() + len(match.group(1)), match.end()
    if end - start < 4:
        raise ValueError('ID too short for an equal-byte null replacement')
    changed = raw[:start] + b'null' + b' ' * (end - start - 4) + raw[end:]
    payload['id'] = None
    if len(changed) != len(raw) or json.loads(changed) != expected:
        raise ValueError('Transformation changed non-ID data')
    return changed


def rollout_paths(root, thread_id):
    found = discover(root, thread_id)
    db = root / 'state_5.sqlite'
    if db.exists():
        con = sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)
        try:
            row = con.execute('select rollout_path from threads where id=?',(thread_id,)).fetchone()
        finally:
            con.close()
        if row:
            path = Path(row[0]).resolve()
            if path not in found and Path(str(path)+'.zst') not in found:
                raise ValueError('Runtime points outside identified fragments')
    if len({f.name for f in found}) != len(found):
        raise ValueError('Duplicate backup filename')
    for f in found:
        if f.stat().st_nlink != 1:
            raise ValueError('Refusing linked history')
        with stream(f) as data:
            first = next((json.loads(line) for line in data if line.strip()), {})
            check_identity(first,thread_id)
    return found


def holders(paths):
    # lsof protects idle local rollouts; use native thread unload, never a force flag.
    result = subprocess.run(['lsof', '-t', *map(str, paths)], capture_output=True, text=True)
    if result.returncode not in (0, 1) or result.stderr:
        raise RuntimeError('Cannot verify target file holders; stop before mutation')
    return sorted(set(result.stdout.split()))


def backup(root, paths, thread_id):
    directory = root / 'backups' / ('inline-history-' + thread_id + '-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    directory.mkdir(parents=True, mode=0o700)
    for path in paths:
        shutil.copy2(path, directory / path.name)
    for relative in ('state_5.sqlite', 'sqlite/codex-dev.db', 'sqlite/codex.db', 'turn_metadata_1.sqlite', 'thread_history_1.sqlite'):
        path = root / relative
        if not path.exists():
            continue
        source = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
        target = sqlite3.connect(str(directory / path.name))
        try:
            source.backup(target)
            if target.execute('pragma integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('SQLite backup integrity failed')
        finally:
            source.close()
            target.close()
        (directory / path.name).chmod(0o600)
    with (directory / 'SHA256SUMS').open('x') as sums:
        for entry in sorted(directory.iterdir()):
            if entry.name.endswith(('.jsonl','.zst','.db','.sqlite')):
                digest = hashlib.sha256()
                with entry.open('rb') as src:
                    for block in iter(lambda:src.read(1048576),b''):
                        digest.update(block)
                print(digest.hexdigest(), entry.name, sep='  ', file=sums)
    return directory


def repair(root, thread_id, apply=False, backup_only=False):
    root = root.expanduser().resolve()
    thread_id = str(uuid.UUID(thread_id))
    paths = rollout_paths(root, thread_id)
    if backup_only:
        if apply:
            raise ValueError('Choose one mode')
        return {'rollouts':len(paths),'backup_dir':str(backup(root,paths,thread_id))}
    if any(f.suffix=='.zst' for f in paths):
        raise ValueError('Compressed history: use native recovery, never rewrite a subset')
    originals = {path: path.read_bytes() for path in paths}
    for raw in originals.values():
        for line in raw.splitlines():
            if line.strip():
                item = json.loads(line)
                if item.get('type') == 'session_meta':
                    check_identity(item, thread_id)
    expected = {path: b''.join(inline_history(line) for line in raw.splitlines(keepends=True))
                for path, raw in originals.items()}
    count = sum(a != b for path in paths
                for a, b in zip(originals[path].splitlines(keepends=True), expected[path].splitlines(keepends=True)))
    active = holders(paths)
    report = {'thread_id': thread_id, 'rollouts': len(paths), 'ids_to_clear': count,
              'active_holders': active, 'apply': apply, 'backup_dir': None}
    if apply and active:
        raise RuntimeError('Target is loaded: unload it through the supported app lifecycle, then rerun')
    if apply:
        directory = backup(root, paths, thread_id)
        report['backup_dir'] = str(directory)
        if rollout_paths(root,thread_id) != paths or holders(paths) or any(path.read_bytes() != originals[path] for path in paths):
            raise RuntimeError('Target changed during backup; nothing written')
        for path in paths:
            if (directory / path.name).read_bytes() != originals[path]:
                raise RuntimeError('Rollout backup mismatch; nothing written')
        for path in paths:
            offset = 0
            with path.open('r+b') as stream:
                for old, new in zip(originals[path].splitlines(keepends=True), expected[path].splitlines(keepends=True)):
                    if old != new:
                        stream.seek(offset)
                        if stream.read(len(old)) != old:
                            raise RuntimeError('Concurrent change; stop and inspect the backup')
                        stream.seek(offset)
                        stream.write(new)
                    offset += len(old)
                stream.flush()
                os.fsync(stream.fileno())
            if path.read_bytes() != expected[path]:
                raise RuntimeError('Post-write verification failed; backup is available')
        report['verified'] = 'Equal-byte metadata-only repair; content, call_id, and projections preserved'
    return report


def self_test():
    # One isolated check covers every supported type, byte offsets, scope, backup, and idempotence.
    with tempfile.TemporaryDirectory(prefix='codex-inline-test-') as temp:
        root = Path(temp)
        thread_id = str(uuid.uuid4())
        directory = root / 'sessions'
        directory.mkdir()
        path = directory / f'rollout-{thread_id}.jsonl'
        unrelated = directory / f'rollout-{uuid.uuid4()}.jsonl'
        rows = [{'type': 'response_item', 'payload': {'type': kind, 'id': 'remote_id_123',
                 'call_id': 'call_keep', 'content': '保留原文', 'arguments':'{}', 'input':'x', 'output':'ok', 'encrypted_content': 'opaque'}} for kind in sorted(INLINE_TYPES)]
        for row in rows:
            if row['payload']['type'] == 'web_search_call':
                row['payload'].update(status='completed', action={'type': 'search', 'query': '保留搜索'})
        rows.insert(0,{'type':'session_meta','payload':{'id':thread_id}})
        rows.append({'type': 'event_msg', 'payload': {'id': 'keep_event', 'message': 'keep audit'}})
        original = b'\n' + b''.join(json.dumps(row, ensure_ascii=False).encode() + b'\n' for row in rows)
        path.write_bytes(original)
        unrelated.write_bytes(original)
        connection = sqlite3.connect(str(root / 'state_5.sqlite'))
        connection.execute('create table threads (id text, rollout_path text, model_provider text)')
        connection.execute('insert into threads values (?,?,?)', (thread_id, str(path), 'unchanged'))
        connection.commit()
        connection.close()
        assert repair(root, thread_id)['ids_to_clear'] == len(INLINE_TYPES)
        report = repair(root, thread_id, apply=True)
        changed = path.read_bytes()
        assert len(changed) == len(original)
        assert [len(x) for x in changed.splitlines(keepends=True)] == [len(x) for x in original.splitlines(keepends=True)]
        assert unrelated.read_bytes() == original
        assert (Path(report['backup_dir']) / path.name).read_bytes() == original
        assert repair(root, thread_id)['ids_to_clear'] == 0
        assert inline_history(b'{"type":"event_msg","payload":{"id":"keep"}}\n') == b'{"type":"event_msg","payload":{"id":"keep"}}\n'
        try:
            inline_history(b'{"type":"response_item","payload":{"type":"item_reference","id":"remote"}}\n')
        except ValueError:
            pass
        else:
            raise AssertionError('ID-only references must fail closed')
        try:
            inline_history(b'{"type":"response_item","payload":{"type":"web_search_call","id":"remote"}}\n')
        except ValueError:
            pass
        else:
            raise AssertionError('Web search without inline content must fail closed')
        connection = sqlite3.connect(str(root / 'state_5.sqlite'))
        assert connection.execute('select model_provider from threads').fetchone()[0] == 'unchanged'
        connection.close()
    print('Self-test passed: bytes, content, call_id, scope, backup, idempotence, and provider preservation')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--thread-id')
    parser.add_argument('--codex-home', type=Path, default=Path(os.environ.get('CODEX_HOME', Path.home() / '.codex')))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--backup-only', action='store_true')
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        if not args.thread_id:
            parser.error('--thread-id is required')
        thread_id = str(uuid.UUID(args.thread_id))
        print(json.dumps(repair(args.codex_home.expanduser().resolve(), thread_id, args.apply, args.backup_only), ensure_ascii=False, indent=2))

#!/usr/bin/env python3
"""Antigravity CLI session transcripts as a dev-hours source.

Antigravity CLI stores one conversation per UUID under
`~/.gemini/antigravity-cli/brain/<cid>/.system_generated/logs/`:

- `transcript_full.jsonl` (preferred; untruncated) or `transcript.jsonl`
  (fallback; long fields may be truncated with `truncated_fields`).
- `chunks/` under the same directory contains overlapping slices and is never
  scanned.

Transcript lines do not carry a per-event `cwd`, so session-level workspace
ownership is read (read-only) from `<root>/conversation_summaries.db`
(`workspace_uris`, plus subagent metadata `parent_conversation_id`,
`nesting_depth`, `agent_name`) and `<root>/history.jsonl` (`conversationId ->
workspace`), while `PLANNER_RESPONSE.tool_calls` (`write_file`, `edit_file`,
`run_command`, `invoke_subagent`) provides event-level repository hints and a
fallback when metadata files are absent.

Token semantics: `PLANNER_RESPONSE.input_tokens` already excludes
`cache_read_tokens` (same convention as Claude Code; do not subtract).
"""
from itertools import chain
import json
import os
from pathlib import Path, PurePath
import re
import sqlite3
import sys
from urllib.parse import unquote, urlparse

from . import claude, codex
from .text import is_background_prompt, strip_host_text

NAME = 'antigravity'
PARSE_VERSION = 1
DEFAULT_ROOT = os.path.expanduser('~/.gemini/antigravity-cli')

WRITE_TOOLS = ('write_file', 'edit_file')
_USER_REQ = re.compile(r'<USER_REQUEST>(.*?)</USER_REQUEST>', re.S)
_META_TAGS = re.compile(
    r'<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE|SKILL)\b[^>]*>.*?</\1>',
    re.S,
)
_META_OPEN = re.compile(r'<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|SYSTEM_MESSAGE|SKILL)\b')

_DB_CACHE = {}       # db_path -> (stat_sig, {cid: {'workspaces': [...], 'is_subagent': bool}}, ok)
_DB_WARNINGS = set() # (db_path, stat_sig, reason) already warned in this run
_HISTORY_CACHE = {}  # history_path -> (stat_sig, {cid: [workspace, ...]})


def reset_caches():
    """Clear per-run metadata caches and warning deduplication state."""
    _DB_CACHE.clear()
    _DB_WARNINGS.clear()
    _HISTORY_CACHE.clear()


def conversation_id_for(path):
    """Extract the conversation UUID from an Antigravity transcript path."""
    parts = os.path.normpath(path).split(os.sep)
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] == 'brain' and i + 1 < len(parts):
            cid = parts[i + 1]
            if cid and cid not in ('.', '..'):
                return cid
    if len(parts) >= 4 and parts[-2] == 'logs' and parts[-3] == '.system_generated':
        return parts[-4]
    return os.path.basename(path)


def _root_for_transcript(path):
    """Locate `<root>` above `brain/<cid>/.system_generated/logs/...`, if any."""
    parts = os.path.normpath(path).split(os.sep)
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] == 'brain' and i > 0:
            return os.sep.join(parts[:i]) or os.sep
    return None


def _uri_to_path(uri):
    if not isinstance(uri, str) or not uri:
        return None
    if uri.startswith('file://'):
        try:
            parsed = urlparse(uri)
        except ValueError:
            return None
        if parsed.netloc.lower() not in ('', 'localhost'):
            return None
        path = unquote(parsed.path or '')
        if len(path) >= 3 and path[0] == '/' and path[2] == ':':
            path = path[1:]
        return path if os.path.isabs(path) else None
    return uri if os.path.isabs(uri) else None


def _dedup_paths(paths):
    """Deduplicate workspace paths by resolved real path while keeping first spelling."""
    out, seen = [], set()
    for p in paths:
        if not isinstance(p, str) or not p:
            continue
        key = os.path.normcase(os.path.realpath(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _parse_workspace_uris(raw):
    if not raw:
        return []
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        try:
            decoded = json.loads(raw)
        except ValueError:
            decoded = [raw]
        items = decoded if isinstance(decoded, list) else [decoded]
    else:
        return []
    return _dedup_paths(_uri_to_path(item) for item in items)


def _stat_sig(path, include_wal=False):
    path = os.fspath(path)
    try:
        st = os.stat(path)
    except OSError:
        return None
    sig = [st.st_mtime_ns, st.st_size]
    if include_wal:
        try:
            wst = os.stat(f'{path}-wal')
            sig.extend([wst.st_mtime_ns, wst.st_size])
        except OSError:
            sig.extend([None, None])
    return tuple(sig)


def _sqlite_readonly_uris(db_path):
    """Build SQLite read-only file URIs compatible with POSIX and Windows paths."""
    base = (db_path.as_uri() if isinstance(db_path, PurePath)
            else Path(os.path.abspath(os.fspath(db_path))).as_uri())
    return (f'{base}?mode=ro', f'{base}?mode=ro&immutable=1')


def _warn_db(db_path, sig, reason):
    key = (db_path, sig, reason)
    if key not in _DB_WARNINGS:
        _DB_WARNINGS.add(key)
        print(f'warning: antigravity DB {db_path}: {reason}', file=sys.stderr)


def _query_summaries_db(db_path, sig=None):
    """Read conversation metadata from conversation_summaries.db without creating or modifying it.

    Returns `(meta, ok)`. When reading fails (e.g. transient lock or corrupt DB)
    or an immutable fallback skips a non-empty `-wal`, warns to stderr once per
    `(db_path, sig, reason)` and returns `ok=False` so callers skip caching.
    """
    db_str = os.fspath(db_path)
    if sig is None:
        sig = _stat_sig(db_str, include_wal=True)
    first_err = None
    last_err = None
    for idx, uri in enumerate(_sqlite_readonly_uris(db_path)):
        conn = None
        try:
            conn = sqlite3.connect(uri, uri=True, timeout=0.1)
            cur = conn.cursor()
            cols = {row[1] for row in cur.execute('PRAGMA table_info(conversation_summaries)')}
            if 'conversation_id' not in cols:
                _warn_db(db_str, sig, 'missing conversation_summaries.conversation_id column; skipping DB metadata')
                return {}, False
            wanted = [c for c in ('conversation_id', 'workspace_uris',
                                  'parent_conversation_id', 'nesting_depth', 'agent_name')
                      if c in cols]
            rows = cur.execute('SELECT ' + ', '.join(wanted) + ' FROM conversation_summaries')
            meta = {}
            for row in rows:
                rec = dict(zip(wanted, row))
                cid = rec.get('conversation_id')
                if not isinstance(cid, str) or not cid:
                    continue
                parent = (rec.get('parent_conversation_id') or '').strip() if isinstance(
                    rec.get('parent_conversation_id'), str) else ''
                agent = (rec.get('agent_name') or '').strip() if isinstance(
                    rec.get('agent_name'), str) else ''
                depth = rec.get('nesting_depth') or 0
                try:
                    depth = int(depth)
                except (TypeError, ValueError):
                    depth = 0
                meta[cid] = {
                    'workspaces': _parse_workspace_uris(rec.get('workspace_uris')),
                    'is_subagent': bool(parent or depth > 0 or agent),
                }
            wal_pending = False
            if idx > 0:
                try:
                    wal_pending = os.path.getsize(f'{db_str}-wal') > 0
                except OSError:
                    wal_pending = False
            if wal_pending:
                _warn_db(
                    db_str,
                    sig,
                    f'read-only open failed ({first_err}); fell back to immutable=1 with '
                    'non-empty -wal (metadata may be stale, skipping cache)',
                )
            return meta, not wal_pending
        except (sqlite3.Error, OSError) as exc:
            if idx == 0:
                first_err = exc
            last_err = exc
            continue
        finally:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
    _warn_db(
        db_str,
        sig,
        f'failed to read SQLite database ({last_err}); falling back to history/tool hints',
    )
    return {}, False


def _load_db_state(root):
    """Return `(meta_by_cid, ok)` for `<root>/conversation_summaries.db`.

    Stores `(sig, meta, ok)` in `_DB_CACHE` to avoid retry storms within a run;
    `reset_caches()` clears it at the start of each `dev_hours.main()` run.
    """
    if not root:
        return {}, True
    db_path = os.path.join(os.fspath(root), 'conversation_summaries.db')
    if not os.path.isfile(db_path):
        _DB_CACHE.pop(db_path, None)
        return {}, True
    sig = _stat_sig(db_path, include_wal=True)
    if sig is None:
        return {}, False
    cached = _DB_CACHE.get(db_path)
    if cached and cached[0] == sig:
        return cached[1], cached[2]
    meta, ok = _query_summaries_db(db_path, sig=sig)
    _DB_CACHE[db_path] = (sig, meta, ok)
    return meta, ok


def _load_db_meta(root):
    return _load_db_state(root)[0]


def _load_history_meta(root):
    if not root:
        return {}
    hist_path = os.path.join(os.fspath(root), 'history.jsonl')
    if not os.path.isfile(hist_path):
        _HISTORY_CACHE.pop(hist_path, None)
        return {}
    sig = _stat_sig(hist_path)
    if sig is None:
        return {}
    cached = _HISTORY_CACHE.get(hist_path)
    if cached and cached[0] == sig:
        return cached[1]
    mapping = {}
    try:
        with open(hist_path, errors='replace') as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                cid = ev.get('conversationId')
                ws = ev.get('workspace')
                if isinstance(cid, str) and cid and isinstance(ws, str) and os.path.isabs(ws):
                    bucket = mapping.setdefault(cid, [])
                    if ws not in bucket:
                        bucket.append(ws)
    except OSError:
        return {}
    _HISTORY_CACHE[hist_path] = (sig, mapping)
    return mapping


def _session_meta(root, cid):
    db_meta, db_ok = _load_db_state(root)
    db_entry = db_meta.get(cid) or {}
    hist_ws = _load_history_meta(root).get(cid) or []
    workspaces = _dedup_paths(chain(db_entry.get('workspaces') or (), hist_ws))
    return {
        'workspaces': workspaces,
        'is_subagent': bool(db_entry.get('is_subagent')),
        'db_ok': db_ok,
    }


def cache_sig(path, is_subagent=False):
    """External metadata fingerprint so events-cache.json invalidates on DB/history updates.

    Returns None when DB metadata is degraded/untrusted so callers parse live
    without writing stale metadata into events-cache.json.
    """
    cid = conversation_id_for(path)
    meta = _session_meta(_root_for_transcript(path), cid)
    if not meta['db_ok']:
        return None
    return [bool(is_subagent) or meta['is_subagent'], meta['workspaces']]


def tool_dir(item):
    """The working directory one tool call explicitly targeted, if any.

    Matches the other sources' evidence rules: edits, file writes, `cd /abs` in
    commands, and explicit subagent workspaces count; `read_file` and `git -C`
    are read-only and do not claim ownership.
    """
    if not isinstance(item, dict):
        return None
    args = item.get('args')
    if not isinstance(args, dict):
        return None
    name = (item.get('name') or '').lower()
    if name in WRITE_TOOLS:
        path = args.get('Path') or args.get('path')
        if isinstance(path, str) and os.path.isabs(path):
            return os.path.dirname(path)
    if name == 'run_command':
        return claude.command_dir(args.get('CommandLine') or args.get('command'))
    if name == 'invoke_subagent':
        ws = args.get('Workspace') or args.get('workspace')
        if isinstance(ws, str) and os.path.isabs(ws):
            return ws
    return None


def event_ref_dir(ev):
    """The directory this PLANNER_RESPONSE's tool calls worked in -- last wins."""
    calls = ev.get('tool_calls')
    if not isinstance(calls, list):
        return None
    ref = None
    for item in calls:
        ref = tool_dir(item) or ref
    return ref


def _extract_user_text(raw):
    """Strip Antigravity envelope tags and host notes, leaving the user's words."""
    if not isinstance(raw, str):
        return None
    matches = _USER_REQ.findall(raw)
    if matches:
        text = '\n'.join(m.strip() for m in matches if m.strip())
    elif '<USER_REQUEST>' in raw:
        # Handle truncated transcript.jsonl where the closing tag was clipped.
        body = raw.split('<USER_REQUEST>', 1)[1]
        cut = _META_OPEN.search(body)
        if cut:
            body = body[:cut.start()]
        text = body.strip()
    else:
        text = _META_TAGS.sub('', raw)
    return strip_host_text(text)


def _is_jsonl_subagent(path):
    """Fallback subagent detection when DB metadata is absent or unmarked.

    A non-empty transcript whose first event is not USER_INPUT and contains no
    USER_INPUT event is a subagent session.
    """
    saw_event = False
    try:
        with open(path, errors='replace') as f:
            for line in f:
                if saw_event and 'USER_INPUT' not in line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue
                saw_event = True
                if ev.get('type') == 'USER_INPUT':
                    return False
    except OSError:
        return False
    return saw_event


def _transcript_path(cid_dir):
    logs_dir = os.path.join(cid_dir, '.system_generated', 'logs')
    for fname in ('transcript_full.jsonl', 'transcript.jsonl'):
        cand = os.path.join(logs_dir, fname)
        if os.path.isfile(cand):
            return cand
    return None


def _work_dir_needles(root_dir):
    from projects import linked_worktree_dirs
    needles = set()
    for d in chain((root_dir,), linked_worktree_dirs(root_dir)):
        for cand in (os.path.normpath(d), os.path.realpath(d)):
            base = os.path.basename(cand)
            if base:
                needles.add(base)
    return needles


def work_dirs(path, root_dir, needles=None):
    """Explicit tool-call directory hints inside a transcript matching root_dir."""
    if needles is None:
        needles = _work_dir_needles(root_dir)
    try:
        with open(path, errors='replace') as f:
            for line in f:
                if needles and not any(n in line for n in needles):
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict) or ev.get('type') != 'PLANNER_RESPONSE':
                    continue
                calls = ev.get('tool_calls')
                if not isinstance(calls, list):
                    continue
                for item in calls:
                    d = tool_dir(item)
                    if d:
                        yield d
    except OSError:
        return


def _safe_project_for(path, root_dir, prefix):
    try:
        return codex.project_for(path, root_dir, prefix)
    except ValueError:
        return None


def _project_for(d, root_dir, prefix, owner_cache):
    """Project name for `d` in `root_dir`, following external linked git worktrees."""
    project = _safe_project_for(d, root_dir, prefix)
    if project is not None:
        return project
    if not isinstance(d, str) or not os.path.isabs(d):
        return None
    if d not in owner_cache:
        from projects import enclosing_worktree_owner
        owner_cache[d] = enclosing_worktree_owner(d)
    owner = owner_cache[d]
    return _safe_project_for(owner, root_dir, prefix) if owner else None


def iter_sessions(root, root_dir, prefix):
    """(path, project, is_subagent) for every Antigravity session in root_dir."""
    brain_dir = os.path.join(root, 'brain')
    if not os.path.isdir(brain_dir):
        return
    try:
        entries = sorted(os.listdir(brain_dir))
    except OSError:
        return
    needles = _work_dir_needles(root_dir)
    owner_cache = {}
    for cid in entries:
        cid_dir = os.path.join(brain_dir, cid)
        if not os.path.isdir(cid_dir):
            continue
        tpath = _transcript_path(cid_dir)
        if not tpath:
            continue
        meta = _session_meta(root, cid)
        for d in chain(meta['workspaces'], work_dirs(tpath, root_dir, needles=needles)):
            project = _project_for(d, root_dir, prefix, owner_cache)
            if project is not None:
                is_sub = meta['is_subagent'] or _is_jsonl_subagent(tpath)
                yield tpath, project, is_sub
                break


def parse(path, is_subagent=False):
    """Parse one Antigravity transcript into compact, JSON-cacheable records."""
    events, usage, dirs = [], [], []
    seen_dirs = {}
    background = False

    def dir_idx(d):
        if not isinstance(d, str) or not d:
            return -1
        if d not in seen_dirs:
            seen_dirs[d] = len(dirs)
            dirs.append(d)
        return seen_dirs[d]

    cid = conversation_id_for(path)
    meta = _session_meta(_root_for_transcript(path), cid)
    subagent = bool(is_subagent) or meta['is_subagent']
    workspaces = meta['workspaces']
    # Only pin a session-wide cwd when there is one unique workspace; with
    # multiple workspaces leave event cwd unset so tool hints win and pure Q&A
    # falls back to the matched project instead of an unrelated workspaces[0].
    session_cwd = workspaces[0] if len(workspaces) == 1 else None
    cwd_idx = dir_idx(session_cwd)

    with open(path, errors='replace') as f:
        for line_no, line in enumerate(f, start=1):
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            ts = ev.get('created_at')
            if not isinstance(ts, str) or not ts:
                continue

            typ = ev.get('type')
            src = ev.get('source')
            is_user_input = typ == 'USER_INPUT' and src not in ('SYSTEM', 'MODEL')

            text = None
            if is_user_input and not subagent:
                extracted = _extract_user_text(ev.get('content'))
                if extracted is not None:
                    if is_background_prompt(extracted):
                        background = True
                    else:
                        text = ' '.join(extracted.split()) or None

            ref = event_ref_dir(ev) if typ == 'PLANNER_RESPONSE' else None
            events.append([ts, text is not None, text, cwd_idx, dir_idx(ref)])

            if typ == 'PLANNER_RESPONSE':
                model = ev.get('model')
                inp = ev.get('input_tokens', 0) or 0
                out = ev.get('output_tokens', 0) or 0
                cread = ev.get('cache_read_tokens', 0) or 0
                c5m = (ev.get('cache_creation_tokens', 0)
                       or ev.get('cache_write_tokens', 0) or 0)
                if isinstance(model, str) and model and (inp or out or cread or c5m):
                    step = ev.get('step_index')
                    req_key = (f'antigravity:{cid}#{step}' if step is not None
                               else f'antigravity:{cid}#line{line_no}')
                    # input_tokens already excludes cache_read_tokens.
                    usage.append([req_key, ts, model, inp, out, c5m, 0, cread])

    return {
        'events': events,
        'usage': usage,
        'dirs': dirs,
        'background': (not subagent) and background and not any(ev[1] for ev in events),
    }

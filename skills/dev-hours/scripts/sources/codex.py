#!/usr/bin/env python3
"""Codex session rollouts as a dev-hours source.

Codex stores one JSONL rollout per session under
`~/.codex/sessions/YYYY/MM/DD/rollout-<iso>-<uuid>.jsonl` (plus
`~/.codex/archived_sessions/`), named by date rather than by workspace, so the
project a session belongs to has to be read out of the file: `session_meta`
carries the `cwd` and the `workspace_roots`, and every `turn_context` repeats
them. Archiving copies or moves the rollout, so the same session can appear
under both directories -- under the same filename, which is what identifies it.

Three things differ from Claude Code and are handled here:

- **Subagents have their own rollouts.** Their inherited instructions are not
  human input; each child contributes only its own timeline.
- **Human input is mixed with injected context.** Depending on the CLI version a
  hand-typed message shows up as `event_msg`/`user_message`, or only as
  `response_item`/`message` with `role == "user"` -- the same channel the app
  uses to inject `<environment_context>`, `<recommended_plugins>`, AGENTS.md and
  friends. Both are read, injected blocks are dropped, and a message that
  appears on both channels is credited once.
- **The working directory moves.** `turn_context` reissues the `cwd` whenever
  the session is retargeted, and each shell call may name a `workdir` of its
  own, so a rollout started in a workspace that merely holds several
  repositories still says which one each turn was about. Both are collected as
  directory hints; turning a directory into a project is `projects.py`'s job.
- **Usage arrives as running totals.** `event_msg`/`token_count` reports
  `last_token_usage` (this turn) alongside `total_token_usage` (the session so
  far). The per-turn value is used, guarded by the running total actually having
  moved, so a repeated snapshot is not counted twice. Codex counts cached input
  inside `input_tokens` and reasoning inside `output_tokens`, and never writes
  cache, so the mapping is `in = input - cached`, `cache_read = cached`,
  `out = output`, `cache_write = 0`.
"""
import glob
import json
import os
import re
from itertools import chain

from . import claude
from .text import strip_host_text, is_background_prompt

NAME = 'codex'
# 2 = every event carries the directories it worked in.
# 3 = Cindy text cleanup, completed user items, child/background classification.
# 4 = only absolute workdir literals are evidence; decode JSON arguments first.
PARSE_VERSION = 4
DEFAULT_ROOT = os.path.expanduser(os.environ.get('CODEX_HOME') or '~/.codex')

# Model when no turn_context named one (very early rollouts).
FALLBACK_MODEL = 'gpt-5'

# How far into a rollout to look for the directories it ran in. A fresh rollout
# names them on its first line, but a session resumed from an earlier one
# replays that transcript first, so the scan has to reach past it -- while still
# refusing to read a huge rollout to the end when the records are simply absent.
SCAN_LINES = 500

# Blocks the app injects on the user channel. The generic rule below catches
# anything wrapped in a single XML-ish tag; these are the ones that are not
# (or that are worth naming for the reader).
#
# The Codex agent history one is the review/approval harness replaying the whole
# transcript back on the user channel to have it assessed. It carries no tag and
# runs to tens of thousands of characters, so left in it reads as a human typing
# for hours. Two wordings are in the wild -- "... whose request action you are
# assessing" for the first assessment, "... added since your last approval
# assessment" for each delta -- and the shared opening covers both.
INJECTED_PREFIXES = (
    '# AGENTS.md instructions',
    'The following is the Codex agent history',
    '<recommended_plugins',
    '<app-context',
    '<environment_context',
    '<user_instructions',
    '<turn_aborted',
    '<multi_agent_mode',
    '<system-reminder',
    '<heartbeat',
    '<skill',
    '<INSTRUCTIONS',
)
_TAG = re.compile(r'^<([A-Za-z][A-Za-z0-9_.-]*)[^>]*>')

# A shell call names its directory as a `workdir` argument -- as JSON for the
# older `function_call` form, embedded in a snippet of JavaScript for the newer
# `custom_tool_call` one, which is why this reads the raw text either way. A
# `cd` inside the command itself is the same statement of intent.
_WORKDIR = re.compile(r'''["']?workdir["']?\s*:\s*(["'])((?:\\.|(?!\1).)*)\1''')


def call_dir(text):
    """The directory a shell call worked in, if it named one."""
    if not isinstance(text, str):
        return None
    try:
        args = json.loads(text)
    except ValueError:
        args = None
    if isinstance(args, dict):
        workdir = args.get('workdir')
        if isinstance(workdir, str) and os.path.isabs(workdir):
            return workdir
        return claude.command_dir(args.get('cmd') or args.get('command'))
    hits = list(_WORKDIR.finditer(text))
    if not hits:
        # JSON-encoded commands escape their quotes and newlines.
        return claude.command_dir(text.replace('\\"', '"').replace('\\n', '\n'))
    raw = hits[-1].group(2)
    try:
        path = json.loads('"%s"' % raw)
    except ValueError:
        path = raw
    return path if os.path.isabs(path) else None


def _is_injected(text):
    """True when this 'user' message is context the app injected, not typing."""
    s = text.lstrip()
    if s.startswith(INJECTED_PREFIXES):
        return True
    m = _TAG.match(s)
    return bool(m and f'</{m.group(1)}>' in s)


def _clean(text):
    if not isinstance(text, str):
        return None
    text = strip_host_text(text)
    if _is_injected(text) or is_background_prompt(text):
        return None
    return ' '.join(text.split()) or None


def _message_text(payload):
    return ''.join(x.get('text', '') for x in (payload.get('content') or [])
                   if isinstance(x, dict) and isinstance(x.get('text'), str))


def project_for(cwd, root_dir, prefix):
    """Project name of a session working directory, or None if out of scope.

    Codex records a real path where Claude Code records the same path flattened
    into a directory name. Running that path through the Claude naming rules is
    what makes `ullrai/AgentCut` land in the same `ullrai-AgentCut` row for both
    sources instead of two rows that have to be reconciled by hand.

    Containment is decided on resolved paths, so a workspace reached through a
    symlink (on macOS `/tmp/x` really is `/private/tmp/x`) is still recognised;
    the name is then built from `root_dir` as the caller spelled it, which is
    the spelling `prefix` and the Claude Code directory names use.
    """
    if not cwd or not os.path.isabs(cwd):
        return None
    root = os.path.abspath(root_dir)
    rel = os.path.relpath(os.path.realpath(cwd), os.path.realpath(root))
    if rel == os.pardir or rel.startswith(os.pardir + os.sep) or os.path.isabs(rel):
        return None
    return claude.proj_name(
        claude.prefix_for(os.path.normpath(os.path.join(root, rel))), prefix)


def session_dirs(path):
    """Directories a rollout ran in: its cwd first, then its workspace_roots.

    Both `session_meta` and `turn_context` carry the pair, and the first record
    naming either wins. `workspace_roots` matters when Codex was started outside
    the workspace but given it to work in -- the cwd is then out of scope while
    the session is not.
    """
    try:
        with open(path, errors='replace') as f:
            for _, line in zip(range(SCAN_LINES), f):
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get('type') not in ('session_meta', 'turn_context'):
                    continue
                payload = ev.get('payload') or {}
                roots = (payload.get('workspace_roots') or []) + (payload.get('runtime_workspace_roots') or [])
                dirs = [d for d in [payload.get('cwd'), *roots] if isinstance(d, str) and d]
                if dirs:
                    return dirs
    except OSError:
        return []
    return []


def iter_sessions(root, root_dir, prefix):
    """(path, project, False) for every rollout that ran inside root_dir.

    `sessions/` and `archived_sessions/` are both scanned; archiving copies or
    moves the rollout, so the same filename can be in both and only one copy is
    read (dev_hours.py applies the same filename identity to cached entries
    whose path has gone away).
    """
    by_name = {}
    for sub in ('archived_sessions', 'sessions'):   # later wins
        for jf in glob.glob(os.path.join(root, sub, '**', '*.jsonl'), recursive=True):
            by_name[os.path.basename(jf)] = jf
    for _, jf in sorted(by_name.items()):
        for d in chain(session_dirs(jf), work_dirs(jf, root_dir)):
            project = project_for(d, root_dir, prefix)
            if project is not None:
                yield jf, project, False
                break


def work_dirs(path, root_dir):
    """Explicit directory evidence also finds work launched in a Cindy dialogue.

    Most unrelated lines need no JSON decoding. Reads and tool output are never
    evidence that work belongs to a repository.
    """
    needle = os.path.basename(os.path.normpath(root_dir))
    with open(path, errors='replace') as f:
        for line in f:
            if needle not in line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            payload = ev.get('payload') or {}
            if ev.get('type') in ('session_meta', 'turn_context'):
                for d in [payload.get('cwd'), *(payload.get('workspace_roots') or []),
                          *(payload.get('runtime_workspace_roots') or [])]:
                    if isinstance(d, str):
                        yield d
            elif ev.get('type') == 'response_item' and payload.get('type') in ('custom_tool_call', 'function_call'):
                ref = call_dir(payload.get('input') or payload.get('arguments'))
                if ref:
                    yield ref


def parse(path, is_subagent=False):
    """Parse one rollout into compact, JSON-cacheable records."""
    events, usage, dirs = [], [], []
    seen_dirs = {}
    cwd = None            # the directory the session is currently pointed at
    candidates = []       # (event index, channel, ts, text) hand-typed candidates
    model = FALLBACK_MODEL
    seen_model = False    # turns recorded before the first turn_context get its model
    prev_total = None
    turn = 0
    background = False
    auxiliary = False
    child_started = None

    def dir_idx(d):
        """Intern a directory into `dirs`; -1 when there is none."""
        if not isinstance(d, str) or not d:
            return -1
        if d not in seen_dirs:
            seen_dirs[d] = len(dirs)
            dirs.append(d)
        return seen_dirs[d]

    with open(path, errors='replace') as f:
        for line in f:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = ev.get('timestamp')
            if not ts:
                continue
            typ, payload = ev.get('type'), ev.get('payload') or {}
            ptype = payload.get('type')

            if typ in ('session_meta', 'turn_context'):
                roots = (payload.get('workspace_roots') or []) + (payload.get('runtime_workspace_roots') or [])
                for d in [payload.get('cwd'), *roots]:
                    if isinstance(d, str) and d:
                        cwd = d
                        break
            if typ == 'session_meta':
                source = payload.get('source')
                child = source.get('subagent') if isinstance(source, dict) else None
                is_subagent = is_subagent or bool(child) or bool(payload.get('parent_thread_id'))
                if is_subagent:
                    child_started = payload.get('timestamp') or child_started
                if isinstance(child, dict) and child.get('other') == 'guardian':
                    background = True
            # Forks can replay parent history with its original timestamps.
            if child_started and ts < child_started:
                continue
            ref = None
            if ptype == 'custom_tool_call':
                ref = call_dir(payload.get('input'))
            elif ptype == 'function_call':
                ref = call_dir(payload.get('arguments'))

            if typ == 'turn_context' and payload.get('model'):
                model = payload['model']
                if not seen_model:
                    seen_model = True
                    for rec in usage:      # a rollout that named its model late
                        rec[2] = model

            text, channel = None, None
            raw_text = None
            if typ == 'event_msg' and ptype == 'user_message':
                raw_text, channel = payload.get('message'), 'user_message'
            elif typ == 'event_msg' and ptype == 'item_completed' and (payload.get('item') or {}).get('type') == 'UserMessage':
                raw_text, channel = _message_text(payload['item']), 'user_message'
            elif typ == 'response_item' and ptype == 'message' and payload.get('role') == 'user':
                raw_text, channel = _message_text(payload), 'response_item'
            if raw_text is not None:
                auxiliary = auxiliary or is_background_prompt(raw_text)
                if not is_subagent:
                    text = _clean(raw_text)

            if text is not None:
                candidates.append((len(events), channel, ts, text))
            events.append([ts, False, None, dir_idx(cwd), dir_idx(ref)])

            if typ == 'event_msg' and ptype == 'token_count':
                info = payload.get('info') or {}
                last = info.get('last_token_usage')
                if not isinstance(last, dict):
                    continue
                total = (info.get('total_token_usage') or {}).get('total_tokens')
                # A repeated snapshot re-reports the same turn; only count when
                # the running total actually moved.
                if total is not None and prev_total is not None and total <= prev_total:
                    continue
                if total is not None:
                    prev_total = total
                inp = last.get('input_tokens', 0) or 0
                cached = min(last.get('cached_input_tokens', 0) or 0, inp)
                out = last.get('output_tokens', 0) or 0
                if not (inp or out):
                    continue
                turn += 1
                # The rollout filename survives moves between homes/archives.
                usage.append([f'codex:{os.path.basename(path)}#{turn}', ts, model, inp - cached, out, 0, 0, cached])

    # Older rollouts record a hand-typed message twice -- once as a
    # user_message event and once as the response_item that went to the model;
    # newer ones dropped user_message entirely. Trust user_message when the file
    # has any, and fall back to the response_item copies otherwise.
    channel = 'user_message' if any(c == 'user_message' for _, c, _, _ in candidates) \
        else 'response_item'
    seen = set()
    for i, chan, ts, text in candidates:
        if chan != channel or (ts, text) in seen:
            continue
        seen.add((ts, text))
        events[i][1], events[i][2] = True, text

    return {'events': events, 'usage': usage, 'dirs': dirs,
            'background': background or (auxiliary and not candidates)}

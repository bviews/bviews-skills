#!/usr/bin/env python3
"""Claude Code session transcripts as a dev-hours source.

Claude Code encodes the workspace path into the directory name under
`~/.claude/projects`, so both discovery and project attribution are pure path
arithmetic: the workspace `/Users/me/Team` becomes the prefix
`-Users-me-Team`, and `-Users-me-Team-api` is the `api` project inside it.
"""
import glob
import json
import os
import re

NAME = 'claude'
# Cache entries written before sources existed carry no version field and are
# read back as version 1. Bump this whenever parsing changes, or cached entries
# keep serving the old result: 2 = slash commands are read as typing.
PARSE_VERSION = 2
DEFAULT_ROOT = os.path.expanduser('~/.claude/projects')

EVENT_TYPES = ('user', 'assistant', 'attachment', 'system', 'progress')


def prefix_for(root_dir):
    """Workspace path -> the directory prefix Claude Code derives from it."""
    return re.sub(r'[^A-Za-z0-9]', '-', root_dir)


def proj_name(dirname, prefix):
    rest = dirname[len(prefix):]
    if not rest:
        return '(root)'
    rest = rest.lstrip('-')
    for marker in ('--claude-worktrees', '-worktrees'):
        if marker in rest:
            rest = rest.split(marker)[0].rstrip('-')
    return rest


def is_human(ev):
    if ev.get('type') != 'user':
        return False
    origin = ev.get('origin') or {}
    if origin.get('kind') == 'human':
        return True
    if 'origin' not in ev and ev.get('promptSource'):
        return True
    return False


def human_text(ev):
    """Hand-typed text of an event, cleaned of command wrappers and reminders."""
    msg = ev.get('message') or {}
    c = msg.get('content')
    if isinstance(c, list):
        c = ' '.join(x.get('text', '') for x in c if isinstance(x, dict) and x.get('type') == 'text')
    if not isinstance(c, str):
        return None
    if '<local-command-stdout>' in c:
        return None
    # A slash command carries <command-message> and <command-name> in the same
    # message, so the name has to be read first: matching on <command-message>
    # would drop the whole thing, and a session opened with a command and left
    # to run bills no user time at all. The arguments are hand-typed, so they
    # stay in the text and count towards the typing estimate.
    m = re.search(r'<command-name>(.*?)</command-name>', c)
    if m:
        a = re.search(r'<command-args>(.*?)</command-args>', c, flags=re.S)
        args = ' '.join(a.group(1).split()) if a else ''
        return ('[command] %s %s' % (m.group(1).strip(), args)).strip()
    if '<command-message>' in c:
        return None
    c = re.sub(r'<system-reminder>.*?</system-reminder>', '', c, flags=re.S)
    c = ' '.join(c.split())
    return c or None


def parse(path, is_subagent=False):
    """Parse one session transcript into compact, JSON-cacheable records."""
    events, usage = [], []
    with open(path) as f:
        for line in f:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = ev.get('timestamp')
            if not ts or ev.get('type') not in EVENT_TYPES:
                continue
            # In a subagent transcript, 'user' messages are the parent agent's
            # instructions -- not a human typing.
            h = (not is_subagent) and is_human(ev)
            events.append([ts, h, human_text(ev) if h else None])
            if ev.get('type') == 'assistant':
                msg = ev.get('message') or {}
                model, u = msg.get('model'), msg.get('usage')
                if model and model != '<synthetic>' and u:
                    rid = ev.get('requestId') or msg.get('id') or ev.get('uuid')
                    cc = u.get('cache_creation') or {}
                    c5, c1 = cc.get('ephemeral_5m_input_tokens'), cc.get('ephemeral_1h_input_tokens')
                    if c5 is None and c1 is None:  # older format has no 5m/1h split
                        c5, c1 = u.get('cache_creation_input_tokens', 0) or 0, 0
                    usage.append([rid, ts, model,
                                  u.get('input_tokens', 0) or 0, u.get('output_tokens', 0) or 0,
                                  c5 or 0, c1 or 0, u.get('cache_read_input_tokens', 0) or 0])
    return {'events': events, 'usage': usage}


def iter_sessions(root, root_dir, prefix):
    """(path, project, is_subagent) for every transcript of this workspace.

    `root_dir` is only in the signature because the source interface has it:
    here the workspace is already baked into `prefix`.
    """
    for d in sorted(glob.glob(os.path.join(root, prefix + '*'))):
        if not os.path.isdir(d):
            continue
        pname = proj_name(os.path.basename(d), prefix)
        # Top level = main sessions. <sessionId>/subagents/ holds background
        # subagent runs and may nest (subagents/workflows/wf_xxx/agent-*.jsonl),
        # hence the recursive glob; the set guards against double counting.
        session_files = [(jf, False) for jf in sorted(glob.glob(os.path.join(d, '*.jsonl')))]
        sub_files = set(glob.glob(os.path.join(d, '*', 'subagents', '**', '*.jsonl'), recursive=True))
        session_files += [(jf, True) for jf in sorted(sub_files)]
        for jf, is_subagent in session_files:
            yield jf, pname, is_subagent


def project_of_path(path, root, prefix):
    """Project of a transcript path -- works for files that are gone, too."""
    return proj_name(os.path.relpath(path, root).split(os.sep)[0], prefix)

#!/usr/bin/env python3
"""Claude Code session transcripts as a dev-hours source.

Claude Code encodes the workspace path into the directory name under
`~/.claude/projects`, so both discovery and project attribution are pure path
arithmetic: the workspace `/Users/me/Team` becomes the prefix
`-Users-me-Team`, and `-Users-me-Team-api` is the `api` project inside it.

That name only says where the session was *started*, though. A session opened
in a workspace that merely holds several repositories works across them, so
every event also carries the directory it happened in -- the `cwd` field, which
follows the shell as the agent moves around -- and the tool calls that write
files or run commands elsewhere name their own. Both are collected here as
directory hints; turning a directory into a project is `projects.py`'s job.

The two disagree more often than one would think. `cwd` follows the shell, but
only when the shell actually moves: `cd x && make` in one command, or an edit
written to an absolute path, leaves it exactly where it was while the work
happens somewhere else entirely. That is why both are recorded.
"""
import glob
import html
import json
import os
import re
from .text import strip_host_text, is_background_prompt

NAME = 'claude'
# Cache entries written before sources existed carry no version field and are
# read back as version 1. Bump this whenever parsing changes, or cached entries
# keep serving the old result: 2 = slash commands are read as typing,
# 3 = every event carries the directories it worked in,
# 4 = `git -C` no longer counts as working there,
# 5 = a Claude Code Project's <wake> is read for the people's words only, and
#     the harness's own prompts (relays, loop and scheduled wake-ups) are not typing.
# 6 = Cindy text cleanup, SDK human messages and background classification.
PARSE_VERSION = 6
DEFAULT_ROOT = os.path.expanduser('~/.claude/projects')

EVENT_TYPES = ('user', 'assistant', 'attachment', 'system', 'progress')

# Tools that say "the work is here" rather than "I looked at this". A read or a
# grep wanders into other repositories all the time; an edit does not.
WRITE_TOOLS = ('Edit', 'Write', 'MultiEdit', 'NotebookEdit')

# `cd /abs/path` inside a shell command: the agent saying where it means to
# work. `git -C` is deliberately not here -- it is nearly always a status or a
# log read from somewhere else, and reading is not working there.
_CD = re.compile(r'''\bcd\s+(?:-[\w-]+\s+)*(?:"(/[^"\n]+)"|'(/[^'\n]+)'|(/[^\s"';|&)]+))''')


def command_dir(command):
    """The last directory a shell command pointed itself at, if any."""
    if not isinstance(command, str):
        return None
    found = [next(x for x in m.groups() if x is not None) for m in _CD.finditer(command)]
    return found[-1] if found else None


def tool_dir(item):
    """The directory one tool call worked in, if it named one."""
    inp = item.get('input')
    if not isinstance(inp, dict):
        return None
    if item.get('name') in WRITE_TOOLS:
        for key in ('file_path', 'notebook_path'):
            v = inp.get(key)
            if isinstance(v, str) and os.path.isabs(v):
                return os.path.dirname(v)
    if item.get('name') == 'Bash':
        return command_dir(inp.get('command'))
    return None


def event_ref_dir(ev):
    """The directory this event's tool calls worked in -- the last one wins."""
    content = (ev.get('message') or {}).get('content')
    if not isinstance(content, list):
        return None
    ref = None
    for x in content:
        if isinstance(x, dict) and x.get('type') == 'tool_use':
            ref = tool_dir(x) or ref
    return ref


def prefix_for(root_dir):
    """Workspace path -> the directory prefix Claude Code derives from it."""
    return re.sub(r'[^A-Za-z0-9]', '-', root_dir)


# How a worktree says which checkout it belongs to. `.claude/worktrees/x` and
# `<repo>.worktrees/x` are what the tooling makes; `<repo>-wt-x` is the sibling
# directory people make by hand. All three are the repository, not a project of
# their own -- an issue branch is not something a client is billed for
# separately.
WORKTREE_MARKERS = ('--claude-worktrees', '-worktrees', '-wt-')


def proj_name(dirname, prefix):
    rest = dirname[len(prefix):]
    if not rest:
        return '(root)'
    rest = rest.lstrip('-')
    for marker in WORKTREE_MARKERS:
        if marker in rest:
            head = rest.split(marker)[0].rstrip('-')
            if head:
                rest = head
                break
    return rest


def is_human(ev):
    if ev.get('type') != 'user':
        return False
    origin = ev.get('origin') or {}
    if origin.get('kind') == 'human':
        return True
    # Without an origin, a prompt the harness wrote itself still says so: a
    # Project coordinator's <relay>, a /loop tick, a scheduled task resuming.
    if 'origin' not in ev and ev.get('promptSource') and not ev.get('isMeta') \
            and ev.get('promptSource') != 'system':
        return True
    # SDK/CLI transcripts can omit promptSource and origin entirely.
    if not origin and not ev.get('promptSource') and not ev.get('isMeta'):
        msg = ev.get('message') or {}
        content = msg.get('content') or []
        return msg.get('role') == 'user' and not any(
            isinstance(x, dict) and x.get('type') == 'tool_result' for x in content)
    return False


# A Claude Code Project hands work to a session as a <wake>: the messages that
# woke it, each wrapped in the project and thread it was sent in. Only what
# people wrote there is typing -- not the envelope, and not a message from
# anyone else in the thread.
_WAKE_MSG = re.compile(r'<message\b([^>]*)>(.*?)</message>', re.S)


def wake_text(c):
    """What people wrote in a <wake>, or None when `c` is not one."""
    if not c.lstrip().startswith('<wake'):
        return None
    said = [html.unescape(body) for attrs, body in _WAKE_MSG.findall(c)
            if 'from="human"' in attrs]
    return ' '.join(' '.join(said).split())


def human_text(ev):
    """Hand-typed text of an event, cleaned of command wrappers and reminders."""
    msg = ev.get('message') or {}
    c = msg.get('content')
    if isinstance(c, list):
        c = ' '.join(x.get('text', '') for x in c if isinstance(x, dict) and x.get('type') == 'text')
    if not isinstance(c, str):
        return None
    c = strip_host_text(c)
    if is_background_prompt(c):
        return None
    if '<local-command-stdout>' in c:
        return None
    said = wake_text(c)
    if said is not None:
        return said or None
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
    events, usage, dirs = [], [], []
    seen_dirs = {}
    background = False

    def dir_idx(d):
        """Intern a directory into `dirs`; -1 when there is none."""
        if not isinstance(d, str) or not d:
            return -1
        if d not in seen_dirs:
            seen_dirs[d] = len(dirs)
            dirs.append(d)
        return seen_dirs[d]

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
            h = (not is_subagent) and not ev.get('isSidechain') and is_human(ev)
            text = human_text(ev) if h else None
            if h:
                content = (ev.get('message') or {}).get('content')
                if isinstance(content, list):
                    content = ' '.join(x.get('text', '') for x in content if isinstance(x, dict))
                if isinstance(content, str):
                    background = background or is_background_prompt(content)
            events.append([ts, h and text is not None, text,
                           dir_idx(ev.get('cwd')), dir_idx(event_ref_dir(ev))])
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
    return {'events': events, 'usage': usage, 'dirs': dirs,
            'background': background and not any(ev[1] for ev in events)}


def iter_sessions(root, root_dir, prefix):
    """(path, project, is_subagent) for every transcript of this workspace.

    The directory prefix finds sessions opened here. Explicit working-directory
    evidence also finds sessions opened elsewhere that worked here.
    """
    from . import codex
    for d in sorted(glob.glob(os.path.join(root, '*'))):
        if not os.path.isdir(d):
            continue
        dirname = os.path.basename(d)
        in_scope = dirname == prefix or dirname.startswith(prefix + '-')
        pname = proj_name(dirname, prefix) if in_scope else None
        # Top level = main sessions. <sessionId>/subagents/ holds background
        # subagent runs and may nest (subagents/workflows/wf_xxx/agent-*.jsonl),
        # hence the recursive glob; the set guards against double counting.
        session_files = [(jf, False) for jf in sorted(glob.glob(os.path.join(d, '*.jsonl')))]
        sub_files = set(glob.glob(os.path.join(d, '*', 'subagents', '**', '*.jsonl'), recursive=True))
        session_files += [(jf, True) for jf in sorted(sub_files)]
        for jf, is_subagent in session_files:
            if in_scope:
                yield jf, pname, is_subagent
                continue
            # A dialogue directory can drive edits in a different repository.
            for ref in work_dirs(jf, root_dir):
                project = codex.project_for(ref, root_dir, prefix)
                if project is not None:
                    yield jf, project, is_subagent
                    break


def work_dirs(path, root_dir):
    needle = os.path.basename(os.path.normpath(root_dir))
    with open(path, errors='replace') as f:
        for line in f:
            if needle not in line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get('cwd'):
                yield ev['cwd']
            ref = event_ref_dir(ev)
            if ref:
                yield ref


def project_of_path(path, root, prefix):
    """Project of a transcript path -- works for files that are gone, too."""
    return proj_name(os.path.relpath(path, root).split(os.sep)[0], prefix)

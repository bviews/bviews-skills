"""Pi JSONL sessions, including Cindy's durable subagent sessions."""
import glob
import json
import os

from . import claude, codex
from .text import is_background_prompt

NAME = 'pi'
PARSE_VERSION = 1
DEFAULT_ROOT = os.path.expanduser(os.environ.get('PI_CODING_AGENT_DIR') or '~/.pi/agent')


def tool_dir(item):
    args = item.get('arguments') or {}
    name = item.get('name', '').lower()
    if name in ('write', 'edit'):
        path = args.get('path') or args.get('file_path')
        if isinstance(path, str) and os.path.isabs(path):
            return os.path.dirname(path)
    if name in ('bash', 'exec_command'):
        return args.get('workdir') or claude.command_dir(args.get('command') or args.get('cmd'))
    return None


def read_entries(path):
    with open(path, errors='replace') as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def iter_sessions(root, root_dir, prefix):
    paths = [(p, False) for p in glob.glob(os.path.join(root, 'sessions', '**', '*.jsonl'), recursive=True)]
    paths += [(p, True) for p in glob.glob(os.path.join(
        root, 'runtime', 'pi-subagent-runs', '**', 'sessions', '**', '*.jsonl'), recursive=True)]
    for path, child in sorted(set(paths)):
        for ev in read_entries(path):
            refs = [ev.get('cwd')]
            msg = ev.get('message') or {}
            if msg.get('role') == 'assistant':
                refs += [tool_dir(item) for item in msg.get('content', [])
                         if isinstance(item, dict) and item.get('type') == 'toolCall']
            project = next((p for d in refs if d
                            for p in [codex.project_for(d, root_dir, prefix)] if p is not None), None)
            if project is not None:
                yield path, project, child
                break


def parse(path, is_subagent=False):
    events, usage, dirs = [], [], []
    cwd, model, session_id = None, 'unknown', os.path.basename(path)
    background = False
    fork_started = None

    def dir_idx(value):
        if not value:
            return -1
        if value not in dirs:
            dirs.append(value)
        return dirs.index(value)

    for ev in read_entries(path):
        ts = ev.get('timestamp')
        if not ts:
            continue
        typ = ev.get('type')
        if typ == 'session':
            cwd = ev.get('cwd')
            session_id = ev.get('id') or session_id
            if ev.get('parentSession'):
                fork_started = ts
            events.append([ts, False, None, dir_idx(cwd), -1])
            continue
        if fork_started and ts < fork_started:
            continue
        if typ == 'model_change':
            model = ev.get('modelId') or model
        if typ != 'message':
            continue
        msg = ev.get('message') or {}
        role = msg.get('role')
        if role not in ('user', 'assistant', 'toolResult'):
            continue
        content = msg.get('content') or []
        text = content if isinstance(content, str) else ''.join(
            x.get('text', '') for x in content if isinstance(x, dict) and x.get('type') == 'text')
        human = role == 'user' and not is_subagent
        if human:
            background = background or is_background_prompt(text)
        text = codex._clean(text) if human else None
        ref = None
        if role == 'assistant' and isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get('type') == 'toolCall':
                    ref = tool_dir(item) or ref
        events.append([ts, text is not None, text, dir_idx(ev.get('cwd') or cwd), dir_idx(ref)])
        u = msg.get('usage')
        if role == 'assistant' and u and u.get('totalTokens', 0):
            # Pi input/output exclude cache tokens; reasoning is already in output.
            usage.append([f'pi:{session_id}:{msg.get("responseId") or ev["id"]}', ts,
                          msg.get('model') or model, u.get('input', 0), u.get('output', 0),
                          u.get('cacheWrite', 0), 0, u.get('cacheRead', 0)])
    return {'events': events, 'usage': usage, 'dirs': dirs,
            'background': background and not any(ev[1] for ev in events)}

"""Find installed histories, including Cindy's private agent homes."""
import os
import sys
from pathlib import Path


def unique_dirs(paths, existing=True):
    found = {}
    for path in paths:
        if path:
            path = os.path.abspath(os.path.expanduser(str(path)))
            if not existing or os.path.isdir(path):
                found.setdefault(os.path.normcase(os.path.realpath(path)), path)
    return list(found.values())


def cindy_dirs(explicit=None, existing=True):
    if explicit is not None:
        return unique_dirs(explicit, existing)
    home = Path.home()
    if sys.platform == 'darwin':
        appdata = home / 'Library' / 'Application Support'
    elif sys.platform == 'win32':
        appdata = Path(os.environ.get('APPDATA', home / 'AppData' / 'Roaming'))
    else:
        appdata = Path(os.environ.get('XDG_CONFIG_HOME', home / '.config'))
    candidates = [os.environ.get('XDT_USER_DATA_DIR'), home / '.xdt-server' / 'v1']
    for pattern in ('Cindy*', 'cindy*'):
        candidates.extend(appdata.glob(pattern))
    return unique_dirs(candidates, existing)


def discover_roots(overrides=None, cindy=None, include_cindy=True, existing=True):
    """Explicit source roots replace discovery for that format; flags can repeat."""
    home = Path.home()
    roots = {
        'claude': [home / '.claude' / 'projects'],
        'codex': [home / '.codex'],
        'pi': [home / '.pi' / 'agent'],
        'antigravity': [home / '.gemini' / 'antigravity-cli'],
    }
    for source, env in [('claude', 'CLAUDE_CONFIG_DIR'), ('codex', 'CODEX_HOME'),
                        ('pi', 'PI_CODING_AGENT_DIR'),
                        ('antigravity', 'ANTIGRAVITY_HOME'),
                        ('antigravity', 'ANTIGRAVITY_EXECUTABLE_DATA_DIR')]:
        path = os.environ.get(env)
        if path:
            roots[source].append(Path(path) / 'projects' if source == 'claude' else path)
    if include_cindy:
        for base in cindy_dirs(cindy, existing):
            roots['claude'].append(Path(base) / 'claude-home' / 'projects')
            roots['codex'].append(Path(base) / 'codex-home')
            roots['pi'].append(Path(base) / 'pi-agent-home')
    return {source: unique_dirs((overrides or {}).get(source) or paths, existing)
            for source, paths in roots.items()}

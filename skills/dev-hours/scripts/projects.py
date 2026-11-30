#!/usr/bin/env python3
"""Which project inside the workspace a piece of work belongs to.

A session directory is not a project. A workspace like `~/projects/RiverTeam`
is often just a folder holding several repositories: an agent started there so
that it can work across `RiverTeam/api` and `RiverTeam/web` in one go. Filing
those hours under "RiverTeam root" is technically where the session lived, and
useless on an invoice.

So the directories a session actually worked in are read out of its transcript
(the recorded cwd of each event, plus the working directory of the edits and
shell commands it ran) and mapped here to the repository they belong to: the
*shallowest* directory under the workspace that carries a marker -- `.git` by
default. Shallowest rather than nearest, so a vendored dependency or a worktree
parked inside a repository still counts as that repository rather than becoming
a project of its own.

Two of those repositories being siblings changes nothing: the hour belongs to
the one the work happened in, whichever of them the session was started in. What
keeps a stray path from moving hours is not a rule about names, it is what
counts as evidence -- where the shell was, what an edit wrote, where a command
cd-ed. Reading a file in the repository next door leaves no trace here.

Worktrees are pruned as fast as they are made, and a directory that is gone
cannot be asked whether it is a repository. So when the disk has no answer the
name is asked instead: `api.worktrees/issue-4`, `api-wt-issue-4` and
`api/frontend` all shorten to `api`, and the answer is accepted only if `api` is
a repository of this workspace that still exists. A name matching nothing is
still nothing.

Nothing is invented: a directory that resolves to no repository -- work in the
workspace root itself, or a workspace that is one plain repository -- says
nothing, and the caller keeps the project the session directory already gave it.

The same reading answers the opposite question. A session opened in this
workspace can spend an hour in a repository somewhere else entirely, and that
hour is not this workspace's to bill: a directory that belongs to a repository
*outside* the workspace resolves to OUTSIDE and the caller drops it. Only a
repository counts as "somewhere else" -- a scratch file, a temp directory or the
agent's own state directory says nothing about whose work this is, so those
never move an hour anywhere.
"""
import os

from sources import antigravity, claude, codex

ROOT_PROJECT = '(root)'
# Work that happened in a repository outside the workspace: not ours to count.
OUTSIDE = '(outside)'
DEFAULT_MARKERS = ('.git',)


def _agent_state_dirs():
    """Where the agents keep their own state, which is never a project.

    A git checkout under one of these is the tooling working on itself -- the
    cloned gist an image upload pushes to, say -- not another project of the
    user's, so it must not be read as work done elsewhere. Scratch and temp
    directories need no such rule: they are not repositories, so they never
    answer the question in the first place.
    """
    dirs = [
        claude.DEFAULT_ROOT,
        os.path.dirname(claude.DEFAULT_ROOT),
        codex.DEFAULT_ROOT,
        antigravity.DEFAULT_ROOT,
        os.path.expanduser('~/.gemini/antigravity'),
        os.environ.get('ANTIGRAVITY_HOME'),
        os.environ.get('ANTIGRAVITY_EXECUTABLE_DATA_DIR'),
    ]
    return tuple(sorted({os.path.realpath(os.path.expanduser(d)) for d in dirs if d}))


TRANSIENT_DIRS = _agent_state_dirs()


def _is_transient(real):
    return any(real == d or real.startswith(d + os.sep) for d in TRANSIENT_DIRS)


class ProjectResolver:
    """Directory -> the project inside `root_dir` it belongs to, or None.

    Naming goes through the Claude Code rules (`api/frontend` -> `api-frontend`,
    worktree suffixes stripped) so a repository found this way lands in the same
    row as the sessions that were started inside it, whichever agent recorded
    them.
    """

    def __init__(self, root_dir, prefix, markers=DEFAULT_MARKERS, enabled=True,
                 drop_outside=True):
        self.base = os.path.abspath(root_dir)      # as the caller spelled it
        self.real = os.path.realpath(self.base)    # what containment is decided on
        self.prefix = prefix
        self.markers = tuple(markers or ())
        self.enabled = bool(enabled) and bool(self.markers)
        self.drop_outside = bool(drop_outside)
        self._cache = {}
        self._repo_names = None

    def __call__(self, dirpath):
        if not self.enabled or not dirpath or not os.path.isabs(dirpath):
            return None
        if dirpath not in self._cache:
            self._cache[dirpath] = self._resolve(dirpath)
        return self._cache[dirpath]

    @property
    def repo_names(self):
        """The project names of the repositories this workspace still holds.

        Only used to check a name against reality, so it is built once and
        never descends into a repository -- what is inside one is that
        repository, not a project of its own.
        """
        if self._repo_names is None:
            self._repo_names = set()
            self._collect(self.base, 2)
        return self._repo_names

    def _collect(self, path, depth):
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if e.name.startswith('.') or not e.is_dir(follow_symlinks=False):
                continue
            if any(os.path.exists(os.path.join(e.path, m)) for m in self.markers):
                self._repo_names.add(self._repo_project(e.path))
            elif depth > 1:
                self._collect(e.path, depth - 1)

    def _resolve(self, dirpath):
        try:
            real = os.path.realpath(dirpath)
            rel = os.path.relpath(real, self.real)
        except (OSError, ValueError):
            return None
        if rel == os.curdir:
            return None      # the workspace root itself is not a sub-project
        if os.path.isabs(rel) or rel == os.pardir or rel.startswith(os.pardir + os.sep):
            return self._outside(real)
        parts = [p for p in rel.split(os.sep) if p not in ('', os.curdir)]
        for depth in range(1, len(parts) + 1):
            cand = os.path.join(self.base, *parts[:depth])
            if any(os.path.exists(os.path.join(cand, m)) for m in self.markers):
                return self._repo_project(cand)
        return self._by_name(os.path.join(self.base, *parts))

    def _repo_project(self, path):
        """A linked worktree's .git points back to its owning repository."""
        dotgit = os.path.join(path, '.git')
        if '.git' in self.markers and os.path.isfile(dotgit):
            try:
                with open(dotgit) as f:
                    pointer = f.read().strip()
                if pointer.startswith('gitdir:'):
                    gitdir = os.path.join(path, pointer[len('gitdir:'):].strip())
                    with open(os.path.join(gitdir, 'commondir')) as f:
                        common = os.path.realpath(os.path.join(gitdir, f.read().strip()))
                    if os.path.basename(common) == '.git':
                        owner = os.path.dirname(common)
                        if owner == self.real:
                            return ROOT_PROJECT
                        return self(owner)
            except OSError:
                pass  # A removed worktree may leave a stale .git pointer.
        return claude.proj_name(claude.prefix_for(path), self.prefix)

    def _by_name(self, path):
        """Nothing on disk answered -- the directory is gone. Ask the name.

        The flattened name already loses a `.worktrees/x` suffix on the way in;
        the other conventions (`-wt-x`, or plain subdirectories of a checkout
        that went with it) come off one trailing segment at a time. The first
        name that is a repository this workspace still has wins, so a guess can
        only ever land on something real.
        """
        name = claude.proj_name(claude.prefix_for(path), self.prefix)
        while name and name != ROOT_PROJECT:
            if name in self.repo_names:
                return name
            if '-' not in name:
                return None
            name = name.rsplit('-', 1)[0]
        return None

    def _outside(self, real):
        """A directory beyond the workspace: another project, or just scratch?

        Only a repository answers "another project". Everything else out here --
        a scratch file, /tmp, the agent's own state -- is where work *about* this
        workspace spills, and says nothing about whose hour this is.
        """
        if not self.drop_outside or _is_transient(real):
            return None
        cur = real
        while True:
            if any(os.path.exists(os.path.join(cur, m)) for m in self.markers):
                return OUTSIDE
            parent = os.path.dirname(cur)
            if parent == cur or _is_transient(parent):
                return None
            cur = parent


def fill(hints, default):
    """Per-event project hints -> a project for every event.

    A hint only appears on the events that named a directory; the ones in
    between belong to whatever was being worked on around them. Gaps take the
    preceding hint, and the events before the first hint take that first hint --
    a session opens with the user typing, and the repository they meant is
    named by what the agent does next, not by the workspace they launched in.

    `default` is where the session lived, and it is what an event falls back to
    only when the whole session named no directory at all.
    """
    out = list(hints)
    last = None
    for i, p in enumerate(out):
        if p is None:
            out[i] = last
        else:
            last = p
    first = next((p for p in out if p is not None), None)
    for i, p in enumerate(out):
        if p is not None:
            break
        out[i] = first
    return [p or default for p in out]

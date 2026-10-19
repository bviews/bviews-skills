#!/usr/bin/env python3
"""Hand-logged work as a dev-hours source.

Not everything that is work leaves a transcript. A design session in a web
tool, a meeting, a call with the client, an afternoon reading a spec -- none of
it touches a coding agent, so none of it is in `~/.claude/projects` or
`~/.codex/sessions`. This source is where that work is written down, one line
per entry, in `<data-dir>/<workspace>/manual.jsonl`:

    {"id": "m-20260917-3f2a", "date": "2026-09-17", "start": "14:00", "end": "16:00",
     "project": "qagent-desktop", "kind": "design", "note": "Settings page in Claude Design",
     "refs": [["qagent-desktop#170", "https://github.com/..."]],
     "origin": "hand", "created_at": "2026-09-17T16:05:12+08:00"}

An entry either has a `start` and an `end` (local time in the configured
timezone; an end before the start rolls into the next day), or only `minutes`.
The distinction matters downstream: an anchored entry is an interval like any
agent or user interval and takes part in the billable union, so a meeting held
while a subagent kept running is not charged twice. A duration alone has no
position on the clock, so it can only be *added* -- it is counted, and the
report says it could not be deduplicated.

`project` must be a project name the rest of dev-hours already files hours
under (a repository of the workspace, or `(root)`): a name of its own would
become a row of its own on the invoice. `log_hours.py` checks that on the way
in; this module trusts the file.

The file is written by `log_hours.py` and is deliberately plain: one JSON
object per line, so a wrong entry can be fixed with a text editor, and the
whole thing diffs cleanly when kept in version control.
"""
import json
import os
import re
from datetime import datetime, timedelta

NAME = 'manual'
FILENAME = 'manual.jsonl'

# What kind of work an entry is. Free text would fragment the report into
# "meeting", "Meeting" and "mtg"; a short fixed list keeps one column readable.
KINDS = ('design', 'meeting', 'research', 'review', 'ops', 'support', 'writing', 'other')
# Where an entry came from: typed in by hand, or imported from a calendar, a
# recording tool, etc. Reports do not care yet; the field is there so a later
# importer can tell its own entries apart from the person's.
ORIGINS = ('hand', 'calendar', 'recording', 'import')

_HHMM = re.compile(r'^([01]\d|2[0-3]):([0-5]\d)$')
_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def path_for(scope_dir):
    return os.path.join(scope_dir, FILENAME)


def load(scope_dir):
    """Every entry in the file, in file order. A malformed line is reported,
    not skipped silently: a timesheet that quietly drops a line is worse than
    one that refuses to run."""
    path = path_for(scope_dir)
    if not os.path.exists(path):
        return []
    out = []
    with open(path) as f:
        for n, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                ent = json.loads(line)
            except ValueError as e:
                raise ValueError(f'{path}:{n}: not JSON ({e})')
            err = validate(ent)
            if err:
                raise ValueError(f'{path}:{n}: {err}')
            out.append(ent)
    return out


def save(scope_dir, entries):
    """Rewrite the whole file (used to remove an entry). Appending is the
    normal path and goes through `append`."""
    path = path_for(scope_dir)
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        for ent in entries:
            f.write(json.dumps(ent, ensure_ascii=False) + '\n')
    os.replace(tmp, path)


def append(scope_dir, entry):
    os.makedirs(scope_dir, exist_ok=True)
    with open(path_for(scope_dir), 'a') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def validate(ent):
    """None when the entry is well-formed, otherwise what is wrong with it."""
    if not isinstance(ent, dict):
        return 'entry is not an object'
    for key in ('id', 'date', 'project', 'kind', 'note'):
        if not isinstance(ent.get(key), str) or not ent[key].strip():
            return f'missing {key}'
    if not _DATE.match(ent['date']):
        return f'bad date {ent["date"]!r} (want YYYY-MM-DD)'
    try:
        datetime.strptime(ent['date'], '%Y-%m-%d')
    except ValueError:
        return f'bad date {ent["date"]!r}'
    if ent['kind'] not in KINDS:
        return f'unknown kind {ent["kind"]!r} (one of {", ".join(KINDS)})'
    anchored = 'start' in ent or 'end' in ent
    if anchored:
        for key in ('start', 'end'):
            if not isinstance(ent.get(key), str) or not _HHMM.match(ent[key]):
                return f'bad {key} {ent.get(key)!r} (want HH:MM)'
        if ent['start'] == ent['end']:
            return 'start and end are the same minute'
        if 'minutes' in ent:
            return 'an entry has start/end or minutes, not both'
    else:
        m = ent.get('minutes')
        if not isinstance(m, (int, float)) or isinstance(m, bool) or m <= 0:
            return 'an entry needs start/end, or a positive minutes'
    refs = ent.get('refs', [])
    if not isinstance(refs, list) or any(
            not (isinstance(r, list) and len(r) == 2 and all(isinstance(x, str) for x in r))
            for r in refs):
        return 'refs must be a list of [label, url] pairs'
    if ent.get('origin', 'hand') not in ORIGINS:
        return f'unknown origin {ent["origin"]!r} (one of {", ".join(ORIGINS)})'
    return None


def is_anchored(ent):
    return 'start' in ent


def interval(ent, tz):
    """(start, end) as aware datetimes in `tz`, or None for a duration-only
    entry. An end at or before the start is the next morning."""
    if not is_anchored(ent):
        return None
    day = datetime.strptime(ent['date'], '%Y-%m-%d').replace(tzinfo=tz)
    sh, sm = (int(x) for x in ent['start'].split(':'))
    eh, em = (int(x) for x in ent['end'].split(':'))
    s = day + timedelta(hours=sh, minutes=sm)
    e = day + timedelta(hours=eh, minutes=em)
    if e <= s:
        e += timedelta(days=1)
    return s, e


def seconds(ent):
    """How long the entry says it was, whichever way it was written."""
    if is_anchored(ent):
        s, e = interval(ent, None)
        return (e - s).total_seconds()
    return float(ent['minutes']) * 60


def new_id(date, existing=()):
    """m-<date>-<n>: readable, sortable, and unique within the file."""
    taken = set(existing)
    n = 1
    while True:
        cand = f'm-{date.replace("-", "")}-{n}'
        if cand not in taken:
            return cand
        n += 1

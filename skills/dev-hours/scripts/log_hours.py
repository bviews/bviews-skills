#!/usr/bin/env python3
"""Write down work that no coding agent saw.

dev-hours reads its hours out of agent transcripts. A design session in a web
tool, a meeting, a call, an afternoon with a spec -- none of that leaves one,
so it is logged here instead and counted by dev_hours.py alongside the rest
(see sources/manual.py for the file format and how the two are merged).

    # a stretch with a time of day -- the normal case, lets it dedup
    python3 log_hours.py add --date 2026-09-17 --start 14:00 --end 16:00 \
        --project qagent-desktop --kind design --note "Settings page in Claude Design" \
        --ref "qagent-desktop#170=https://github.com/org/qagent-desktop/issues/170"

    # a duration without a time of day -- counted, but cannot be deduplicated
    python3 log_hours.py add --date today --minutes 45 --project qagent-saas \
        --kind meeting --note "Weekly sync with the client"

    python3 log_hours.py list [--since D] [--until D] [--project P]
    python3 log_hours.py remove m-20260917-1
    python3 log_hours.py projects          # names an entry may be filed under

The workspace is the current directory, exactly as for dev_hours.py, so run it
from the same place (or pass --root-dir). `--project` must be a project the
workspace already has -- a repository in it, or `(root)` -- otherwise the
entry would open a row of its own on the invoice; `projects` lists them and
--force overrides the check when a new name really is wanted.
"""
import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import load_config, resolve_lang  # noqa: E402
from i18n import t  # noqa: E402
from projects import DEFAULT_MARKERS, ROOT_PROJECT, ProjectResolver  # noqa: E402
from sources import claude as claude_src, manual  # noqa: E402


def build_parser():
    # The workspace/data options belong to every subcommand, and are accepted
    # after it -- `add --data-dir X` reads more naturally than `--data-dir X add`.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--root-dir', default=os.getcwd(),
                        help='workspace the entry belongs to (default: cwd)')
    common.add_argument('--data-dir', default=os.path.expanduser('~/.dev-hours'),
                        help='local data directory (default: ~/.dev-hours)')
    common.add_argument('--config', help='path to a config file (see config.example.json)')
    common.add_argument('--lang', choices=['auto', 'en', 'zh'], help='message language')
    common.add_argument('--tz', type=float, help='hours east of UTC (default: config, then 8)')

    ap = argparse.ArgumentParser(description='Log work that touched no coding agent.')
    sub = ap.add_subparsers(dest='cmd', required=True)

    add = sub.add_parser('add', help='append an entry', parents=[common])
    add.add_argument('--date', default='today', help='YYYY-MM-DD, or today / yesterday')
    add.add_argument('--start', help='HH:MM local time')
    add.add_argument('--end', help='HH:MM local time (before --start = next day)')
    add.add_argument('--minutes', type=float, help='duration instead of start/end')
    add.add_argument('--project', required=True, help='project to file it under')
    add.add_argument('--kind', required=True, choices=manual.KINDS)
    add.add_argument('--note', required=True, help='what the work was, one line')
    add.add_argument('--ref', action='append', default=[], metavar='LABEL=URL',
                     help='a reference link; repeatable')
    add.add_argument('--origin', default='hand', choices=manual.ORIGINS)
    add.add_argument('--force', action='store_true',
                     help='file under a project name the workspace does not know')

    ls = sub.add_parser('list', help='print entries as JSON lines', parents=[common])
    ls.add_argument('--since', help='YYYY-MM-DD, inclusive')
    ls.add_argument('--until', help='YYYY-MM-DD, inclusive')
    ls.add_argument('--project')

    rm = sub.add_parser('remove', help='delete an entry by id', parents=[common])
    rm.add_argument('id')

    sub.add_parser('projects', help='names an entry may be filed under', parents=[common])
    return ap


def known_projects(root_dir, data_dir, scope_dir, markers):
    """Project names this workspace already files hours under.

    The repositories on disk are the usual answer. The summary store adds the
    names of projects that were worked on and since removed, and `(root)` is
    always allowed: it is where work that names no repository lands.
    """
    prefix = claude_src.prefix_for(root_dir)
    resolver = ProjectResolver(root_dir, prefix, markers=markers)
    names = set(resolver.repo_names)
    sm_path = os.path.join(scope_dir, 'summaries.json')
    if os.path.exists(sm_path):
        try:
            with open(sm_path) as f:
                for projs in json.load(f).values():
                    names.update(projs)
        except (OSError, ValueError):
            pass
    for ent in manual.load(scope_dir):
        names.add(ent['project'])
    names.add(ROOT_PROJECT)
    return sorted(names)


def resolve_date(s, tz):
    if s in ('today', 'yesterday'):
        d = datetime.now(tz).date()
        if s == 'yesterday':
            d -= timedelta(days=1)
        return d.strftime('%Y-%m-%d')
    datetime.strptime(s, '%Y-%m-%d')   # raises on garbage
    return s


def overlaps(a, b, tz):
    ia, ib = manual.interval(a, tz), manual.interval(b, tz)
    if not ia or not ib:
        return False
    return ia[0] < ib[1] and ib[0] < ia[1]


def main():
    args = build_parser().parse_args()
    cfg, _ = load_config(args.config, args.data_dir)
    if args.lang:
        cfg['lang'] = args.lang
    lang = resolve_lang(cfg['lang'])
    tz = timezone(timedelta(hours=cfg['timezone'] if args.tz is None else args.tz))
    root_dir = os.path.abspath(args.root_dir)
    scope_dir = os.path.join(args.data_dir, os.path.basename(root_dir))
    markers = (cfg.get('projects') or {}).get('markers') or DEFAULT_MARKERS

    if args.cmd == 'projects':
        for name in known_projects(root_dir, args.data_dir, scope_dir, markers):
            print(name)
        return

    if args.cmd == 'list':
        entries = manual.load(scope_dir)
        if args.since:
            entries = [e for e in entries if e['date'] >= args.since]
        if args.until:
            entries = [e for e in entries if e['date'] <= args.until]
        if args.project:
            entries = [e for e in entries if e['project'] == args.project]
        if not entries:
            print(t('log.empty', lang), file=sys.stderr)
        for e in sorted(entries, key=lambda e: (e['date'], e.get('start') or '', e['id'])):
            print(json.dumps(e, ensure_ascii=False))
        return

    if args.cmd == 'remove':
        entries = manual.load(scope_dir)
        keep = [e for e in entries if e['id'] != args.id]
        if len(keep) == len(entries):
            sys.exit(t('log.not_found', lang, id=args.id))
        manual.save(scope_dir, keep)
        print(t('log.removed', lang, id=args.id))
        return

    # add
    try:
        date = resolve_date(args.date, tz)
    except ValueError:
        sys.exit(f'bad --date {args.date!r} (want YYYY-MM-DD, today or yesterday)')
    if (args.start is None) != (args.end is None):
        sys.exit('--start and --end go together')
    if args.start is None and args.minutes is None:
        sys.exit('give --start/--end, or --minutes')
    if args.start is not None and args.minutes is not None:
        sys.exit('--start/--end and --minutes are alternatives, not both')

    known = known_projects(root_dir, args.data_dir, scope_dir, markers)
    if args.project not in known and not args.force:
        sys.exit(t('log.unknown_project', lang, project=args.project, known=', '.join(known)))

    refs = []
    for r in args.ref:
        label, sep, url = r.partition('=')
        if not sep or not label or not url:
            sys.exit(f'bad --ref {r!r} (want LABEL=URL)')
        refs.append([label, url])

    existing = manual.load(scope_dir)
    ent = {'id': manual.new_id(date, (e['id'] for e in existing)), 'date': date}
    if args.start is not None:
        ent['start'], ent['end'] = args.start, args.end
    else:
        ent['minutes'] = int(args.minutes) if float(args.minutes).is_integer() else args.minutes
    ent.update({'project': args.project, 'kind': args.kind, 'note': args.note.strip(),
                'refs': refs, 'origin': args.origin,
                'created_at': datetime.now(tz).replace(microsecond=0).isoformat()})
    err = manual.validate(ent)
    if err:
        sys.exit(err)
    for other in existing:
        if other['date'] == date and other['project'] == ent['project'] and overlaps(ent, other, tz):
            print(t('log.overlap', lang, id=other['id'],
                    slot=f'{other["start"]}~{other["end"]}', kind=other['kind'],
                    note=other['note']), file=sys.stderr)
    manual.append(scope_dir, ent)
    when = f' {ent["start"]}~{ent["end"]}' if manual.is_anchored(ent) else ''
    print(t('log.added', lang, h=manual.seconds(ent) / 3600, project=ent['project'],
            date=date, when=when, note=ent['note']))
    print(json.dumps(ent, ensure_ascii=False))


if __name__ == '__main__':
    main()

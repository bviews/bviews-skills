#!/usr/bin/env python3
"""Measure development hours from Claude Code session transcripts.

Reads the JSONL transcripts under ~/.claude/projects and reports, per day and
per project, how much time was actually spent -- plus the token usage and its
equivalent API cost.

Three figures are produced, because "how long did that take" has three honest
answers when an agent does the typing:

[Agent hours] Per session: the gap between consecutive events is counted when
  the later event comes from the agent side (assistant replies, tool results).
  A gap larger than `agent_gap_max` means the session was parked, and is
  dropped. Foreground subagents (sidechains) live in the same transcript file
  and are merged by timestamp, so they are never counted twice; background
  subagents keep their own transcripts under <sessionId>/subagents/ (including
  nested directories such as workflows/wf_xxx/) and form their own timelines.
  Two flavours are reported:
    - sum   (throughput): parallel agents add up. Five agents for an hour = 5h.
    - dedup (wall clock): parallel intervals are merged. Same hour = 1h.

[User hours] Per *global* timeline rather than per session, because there is
  only one human and their attention is not split by session boundaries. Each
  hand-typed message costs the gap since the previous message anywhere (reading
  output, watching the agent, thinking, typing) and is attributed to the project
  that message belongs to.
    - a gap over `user_gap_max` means the human left: only
      max(`user_away_credit`, typing estimate) is credited;
    - every message credits at least a typing estimate (`typing_speed`), so the
      first message of a session is never free;
    - identical messages within 5 minutes in the same project are retries and
      are deduplicated.

[Billable hours] The union of the deduplicated agent intervals and the user
  intervals: the wall clock this work actually occupied. Time spent watching the
  agent work is counted once, so
  max(agent dedup, user) <= billable <= agent dedup + user. The TOTAL row merges
  across projects again, so it is smaller than the sum of its rows. This is the
  number to put on an invoice.

[Usage and cost] Token counts come from the usage field of assistant events,
  deduplicated by requestId, and are priced against the public LiteLLM table,
  fetched on every run (with a local cache as fallback). A model the table does
  not know is flagged rather than silently priced at zero.

Scope: by default the sessions of the current directory tree, i.e. the workspace
you run this in. --root-dir points somewhere else without cd-ing.

Cache and history: parse results are cached per session file under
<data-dir>/<workspace>/events-cache.json, invalidated by mtime+size. Claude Code
prunes old transcripts; when a file disappears its cached entry is kept and
still counted, so history that was once measured does not evaporate. Only
--prune-missing deletes those entries; --no-cache recomputes from what is on
disk (and does not write back).

Output: a console report by default, --json for machine-readable data (with the
user prompts of each day, so an LLM can summarise what was delivered), --xlsx
for a client-facing Excel workbook and --html for a standalone report page.
"""
import argparse
import glob
import json
import os
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import load_config, resolve_lang, symbol_for  # noqa: E402
from i18n import t  # noqa: E402

PRICING_URL = 'https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json'
PRICING_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pricing_cache.json')
PRICING_MAX_AGE = 24 * 3600  # cache older than this still works, but says so

PROMPT_MAX_LEN = 200       # each prompt is truncated to this many characters
PROMPTS_PER_DAY_MAX = 40   # prompts kept per day per project in --json output


def parse_ts(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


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
    if '<local-command-stdout>' in c or '<command-message>' in c:
        return None
    m = re.search(r'<command-name>(.*?)</command-name>', c)
    if m:
        return f'[command] {m.group(1)}'
    c = re.sub(r'<system-reminder>.*?</system-reminder>', '', c, flags=re.S)
    c = ' '.join(c.split())
    return c or None


def typing_est(text, th):
    return min(max(len(text) * th['typing_speed'], th['typing_min']), th['typing_max'])


def load_pricing(lang):
    """Fetch the latest price table, falling back to the local cache.

    Returns (prices, human-readable source description).
    """
    if os.environ.get('DEV_HOURS_NO_PRICING'):
        return None, 'pricing disabled (DEV_HOURS_NO_PRICING)'
    try:
        with urllib.request.urlopen(PRICING_URL, timeout=20) as r:
            full = json.load(r)
        fresh = {k: v for k, v in full.items()
                 if 'claude' in k and isinstance(v, dict) and 'input_cost_per_token' in v}
        with open(PRICING_CACHE, 'w') as f:
            json.dump({'fetched_at': datetime.now(timezone.utc).isoformat(), 'prices': fresh}, f)
        return fresh, t('price.online', lang)
    except Exception as e:
        if os.path.exists(PRICING_CACHE):
            with open(PRICING_CACHE) as f:
                cache = json.load(f)
            age_h = (datetime.now(timezone.utc) - parse_ts(cache['fetched_at'])).total_seconds() / 3600
            note = t('price.cache', lang, age=age_h)
            if age_h * 3600 > PRICING_MAX_AGE:
                note += t('price.cache.stale', lang)
            return cache['prices'], t('price.fetch_failed', lang, note=note, err=type(e).__name__)
        return None, t('price.none', lang, err=type(e).__name__)


def resolve_price(pricing, model):
    """Model id -> price entry, or None. Never guesses a price."""
    if not pricing:
        return None
    for k in (model, f'anthropic.{model}', f'anthropic/{model}', f'claude-{model}'):
        if k in pricing:
            return pricing[k]
    cands = [k for k in pricing if model in k]
    return pricing[min(cands, key=len)] if cands else None


def usage_cost(p, u):
    """u: {in, out, c5m, c1h, cread} -> USD"""
    pin = p.get('input_cost_per_token', 0)
    return (u['in'] * pin
            + u['out'] * p.get('output_cost_per_token', 0)
            + u['c5m'] * p.get('cache_creation_input_token_cost', pin * 1.25)
            + u['c1h'] * p.get('cache_creation_input_token_cost_above_1hr', pin * 2)
            + u['cread'] * p.get('cache_read_input_token_cost', pin * 0.1))


def fmt_tok(n):
    if n >= 1e6:
        return f'{n/1e6:.1f}M'
    if n >= 1e3:
        return f'{n/1e3:.0f}k'
    return str(int(n))


def parse_file(path, is_subagent):
    """Parse one session transcript into compact, JSON-cacheable records."""
    events, usage = [], []
    with open(path) as f:
        for line in f:
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            ts = ev.get('timestamp')
            if not ts or ev.get('type') not in ('user', 'assistant', 'attachment', 'system', 'progress'):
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


def build_parser():
    ap = argparse.ArgumentParser(
        description='Measure development hours from Claude Code session transcripts.')
    ap.add_argument('--since', help='YYYY-MM-DD, inclusive')
    ap.add_argument('--until', help='YYYY-MM-DD, inclusive')
    ap.add_argument('--json', action='store_true',
                    help='machine-readable output, including each day\'s prompts and time blocks')
    ap.add_argument('--slots', action='store_true',
                    help='console output: list the working blocks of each day')
    ap.add_argument('--xlsx', metavar='PATH', help='write a client-facing Excel workbook')
    ap.add_argument('--html', metavar='PATH', help='write a standalone HTML report')
    ap.add_argument('--summaries', metavar='PATH',
                    help='daily delivery summaries to embed in the xlsx/html report '
                         '(default: <data-dir>/<workspace>/summaries.json)')
    ap.add_argument('--root-dir', default=os.getcwd(),
                    help='workspace to measure; decides which sessions are scanned (default: cwd)')
    ap.add_argument('--root', default=os.path.expanduser('~/.claude/projects'),
                    help='where Claude Code keeps its session transcripts')
    ap.add_argument('--prefix', help='session directory prefix (derived from --root-dir by default)')
    ap.add_argument('--data-dir', default=os.path.expanduser('~/.dev-hours'),
                    help='local data directory for the cache and summaries')
    ap.add_argument('--config', help='path to a config file (see config.example.json)')
    ap.add_argument('--lang', choices=['auto', 'en', 'zh'],
                    help="output language (default: zh, or the config's lang; "
                         "'auto' follows the shell locale)")
    ap.add_argument('--rate', type=float, help='hourly rate for the Excel invoice sheet')
    ap.add_argument('--currency', help='currency code for the Excel invoice sheet, e.g. EUR')
    ap.add_argument('--client', help='client name to print on the report')
    ap.add_argument('--title', help='report title')
    ap.add_argument('--tz', type=float, help='hours east of UTC used to split days (e.g. 8, -5)')
    ap.add_argument('--no-cache', action='store_true',
                    help='ignore the cache; only counts sessions still on disk, does not write back')
    ap.add_argument('--prune-missing', action='store_true',
                    help='drop cached sessions whose file is gone (permanently loses that history)')
    return ap


def main():
    args = build_parser().parse_args()
    cfg, cfg_path = load_config(args.config, args.data_dir)
    if args.lang:
        cfg['lang'] = args.lang
    lang = resolve_lang(cfg['lang'])
    for key, val in (('rate', args.rate), ('currency', args.currency),
                     ('client', args.client), ('report_title', args.title),
                     ('timezone', args.tz)):
        if val is not None:
            cfg[key] = val
    th = cfg['thresholds']
    TZ = timezone(timedelta(hours=cfg['timezone']))

    since = datetime.strptime(args.since, '%Y-%m-%d').replace(tzinfo=TZ) if args.since else None
    until = datetime.strptime(args.until, '%Y-%m-%d').replace(tzinfo=TZ) + timedelta(days=1) if args.until else None

    root_dir = os.path.abspath(args.root_dir)
    prefix = args.prefix or re.sub(r'[^A-Za-z0-9]', '-', root_dir)
    scope = os.path.basename(root_dir)
    scope_dir = os.path.join(args.data_dir, scope)
    os.makedirs(scope_dir, exist_ok=True)
    cache_path = os.path.join(scope_dir, 'events-cache.json')
    cache, cache_dirty = {}, False
    if not args.no_cache and os.path.exists(cache_path):
        try:
            with open(cache_path) as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    def proj_name(dirname):
        rest = dirname[len(prefix):]
        if not rest:
            return '(root)'
        rest = rest.lstrip('-')
        for marker in ('--claude-worktrees', '-worktrees'):
            if marker in rest:
                rest = rest.split(marker)[0].rstrip('-')
        return rest

    days = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))  # day -> proj -> [agent, user]
    human_msgs = []    # (t, project, full text) global timeline
    intervals = []     # (start, end, project, kind) active intervals, for the block view
    usage_by_req = {}  # requestId -> (t, proj, model, usage); later events win

    def consume(pname, data):
        """Fold one parsed session into the totals (from disk or from the cache)."""
        for rid, ts, model, i, o, c5, c1, cr in data['usage']:
            usage_by_req[rid] = (parse_ts(ts), pname, model,
                                 {'in': i, 'out': o, 'c5m': c5, 'c1h': c1, 'cread': cr})
        evs = [(parse_ts(ts), h, txt) for ts, h, txt in data['events']]
        if not evs:
            return
        evs.sort(key=lambda e: e[0])
        if since and evs[-1][0] < since:
            return
        if until and evs[0][0] >= until:
            return
        for (ts, h, txt) in evs:
            if h and txt and (not since or ts >= since) and (not until or ts < until):
                human_msgs.append((ts, pname, txt))
        for (t0, _, _), (t1, human1, _) in zip(evs, evs[1:]):
            if human1:
                continue  # user hours are computed on the global timeline instead
            if since and t1 < since:
                continue
            if until and t1 >= until:
                continue
            gap = (t1 - t0).total_seconds()
            if 0 < gap <= th['agent_gap_max']:
                days[t1.astimezone(TZ).strftime('%Y-%m-%d')][pname][0] += gap
                intervals.append((t0, t1, pname, 'agent'))

    def path_meta(path):
        """(project, is_subagent) from a transcript path -- works for deleted files too."""
        parts = os.path.relpath(path, args.root).split(os.sep)
        return proj_name(parts[0]), ('subagents' in parts)

    # Pass A: agent hours per session, and collect human messages (parsing is cached)
    scanned = set()
    for d in sorted(glob.glob(os.path.join(args.root, prefix + '*'))):
        if not os.path.isdir(d):
            continue
        pname = proj_name(os.path.basename(d))
        # Top level = main sessions. <sessionId>/subagents/ holds background
        # subagent runs and may nest (subagents/workflows/wf_xxx/agent-*.jsonl),
        # hence the recursive glob; the set guards against double counting.
        session_files = [(jf, False) for jf in glob.glob(os.path.join(d, '*.jsonl'))]
        sub_files = set(glob.glob(os.path.join(d, '*', 'subagents', '**', '*.jsonl'), recursive=True))
        session_files += [(jf, True) for jf in sorted(sub_files)]
        for jf, is_subagent in session_files:
            scanned.add(jf)
            st = os.stat(jf)
            ent = cache.get(jf)
            if ent and ent.get('mtime') == st.st_mtime and ent.get('size') == st.st_size:
                data = ent['data']   # unchanged -> reuse; changed -> reparse and overwrite
            else:
                data = parse_file(jf, is_subagent)
                cache[jf] = {'mtime': st.st_mtime, 'size': st.st_size, 'data': data}
                cache_dirty = True
            consume(pname, data)

    # Claude Code prunes old transcripts. A missing file does not mean the work
    # never happened: entries already parsed are kept and still counted, so
    # rerunning the same range does not silently erase history.
    archived = sorted(k for k in cache if k not in scanned)
    if archived and args.prune_missing:
        for k in archived:
            del cache[k]
        cache_dirty = True
        archived = []
    else:
        for k in archived:
            pname, _ = path_meta(k)
            consume(pname, cache[k]['data'])
    if cache_dirty and not args.no_cache:
        tmp = cache_path + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(cache, f)
        os.replace(tmp, cache_path)

    # Pass B: user hours on the global timeline
    human_msgs.sort(key=lambda m: m[0])
    deduped, last_seen = [], {}
    for ts, p, txt in human_msgs:  # same text, same project, within 5 min = a retry
        key = (p, txt)
        if key in last_seen and (ts - last_seen[key]).total_seconds() < 300:
            continue
        last_seen[key] = ts
        deduped.append((ts, p, txt))

    prompts = defaultdict(lambda: defaultdict(list))  # day -> proj -> [prompts]
    prev_t = None
    for ts, p, txt in deduped:
        day = ts.astimezone(TZ).strftime('%Y-%m-%d')
        short = txt[:PROMPT_MAX_LEN] + ('…' if len(txt) > PROMPT_MAX_LEN else '')
        prompts[day][p].append(short)
        est = typing_est(txt, th)
        gap = (ts - prev_t).total_seconds() if prev_t else None
        if gap is None or gap > th['user_gap_max']:
            credit = max(th['user_away_credit'], est)
        else:
            credit = max(gap, est)
        days[day][p][1] += credit
        intervals.append((ts - timedelta(seconds=credit), ts, p, 'user'))
        prev_t = ts

    # Working blocks: per day and project, agent and user merged separately
    # (adjacent intervals closer than slot_merge_gap become one block).
    slots = defaultdict(lambda: defaultdict(lambda: {'agent': [], 'user': []}))
    by_key = defaultdict(list)
    for s, e, p, kind in intervals:
        by_key[(p, kind)].append((s, e))
    for (p, kind), ivs in by_key.items():
        ivs.sort()
        cur = None
        for s, e in ivs:
            if cur and (s - cur['end']).total_seconds() <= th['slot_merge_gap']:
                cur['end'] = max(cur['end'], e)
            else:
                if cur:
                    slots[cur['end'].astimezone(TZ).strftime('%Y-%m-%d')][p][kind].append(cur)
                cur = {'start': s, 'end': e}
        if cur:
            slots[cur['end'].astimezone(TZ).strftime('%Y-%m-%d')][p][kind].append(cur)

    def union_secs(ivs):
        """Total length of a set of intervals after merging the overlaps."""
        tot, cs, ce = 0.0, None, None
        for s, e in sorted(ivs):
            if ce is None or s > ce:
                if ce is not None:
                    tot += (ce - cs).total_seconds()
                cs, ce = s, e
            else:
                ce = max(ce, e)
        if ce is not None:
            tot += (ce - cs).total_seconds()
        return tot

    aiv = defaultdict(lambda: defaultdict(list))   # day -> proj -> [(s,e)]  agent only
    aiv_day = defaultdict(list)                    # day -> [(s,e)]  across projects
    tiv = defaultdict(lambda: defaultdict(list))   # day -> proj -> [(s,e)]  agent + user
    tiv_day = defaultdict(list)
    for s, e, p, kind in intervals:
        day = e.astimezone(TZ).strftime('%Y-%m-%d')
        tiv[day][p].append((s, e))
        tiv_day[day].append((s, e))
        if kind == 'agent':
            aiv[day][p].append((s, e))
            aiv_day[day].append((s, e))
    dedup = {day: {p: union_secs(v) for p, v in aiv[day].items()} for day in aiv}
    dedup_day = {day: union_secs(v) for day, v in aiv_day.items()}
    # Billable: agent-dedup intervals unioned with user intervals, so watching
    # the agent work is counted once.
    total = {day: {p: union_secs(v) for p, v in tiv[day].items()} for day in tiv}
    total_day = {day: union_secs(v) for day, v in tiv_day.items()}

    # Token usage aggregated per day/project/model (already deduped by requestId)
    ZERO = {'in': 0, 'out': 0, 'c5m': 0, 'c1h': 0, 'cread': 0, 'reqs': 0}
    mu = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: dict(ZERO))))
    for ts, p, model, u in usage_by_req.values():
        if since and ts < since:
            continue
        if until and ts >= until:
            continue
        rec = mu[ts.astimezone(TZ).strftime('%Y-%m-%d')][p][model]
        for k in ('in', 'out', 'c5m', 'c1h', 'cread'):
            rec[k] += u[k]
        rec['reqs'] += 1

    pricing, pricing_src = load_pricing(lang)

    def rec_cost(model, rec):
        p = resolve_price(pricing, model)
        return usage_cost(p, rec) if p else None

    def hhmm(dt):
        return dt.astimezone(TZ).strftime('%H:%M')

    # ---- assemble the payload shared by --json / --xlsx / --html ----
    def payload(with_prompts):
        out = {'scope': scope, 'since': args.since, 'until': args.until,
               'pricing_source': pricing_src, 'archived_sessions': len(archived),
               'config': {'lang': lang, 'currency': cfg['currency'],
                          'currency_symbol': symbol_for(cfg['currency'], cfg['currency_symbol']),
                          'rate': cfg['rate'],
                          'client': cfg['client'], 'report_title': cfg['report_title'],
                          'timezone': cfg['timezone'], 'thresholds': th},
               'day_agent_dedup_hours': {day: round(v / 3600, 2) for day, v in sorted(dedup_day.items())},
               'day_total_hours': {day: round(v / 3600, 2) for day, v in sorted(total_day.items())},
               'total_hours': round(sum(total_day.values()) / 3600, 2),
               'days': {}}
        for day in sorted(days):
            out['days'][day] = {}
            for p in sorted(days[day]):
                a, u = days[day][p]
                models_out = {}
                for model, rec in mu[day][p].items():
                    c = rec_cost(model, rec)
                    models_out[model] = {
                        'requests': rec['reqs'], 'input': rec['in'], 'output': rec['out'],
                        'cache_write_5m': rec['c5m'], 'cache_write_1h': rec['c1h'],
                        'cache_read': rec['cread'],
                        'cost_usd': round(c, 2) if c is not None else None,
                    }
                day_cost = sum(v['cost_usd'] for v in models_out.values() if v['cost_usd'] is not None)
                entry = {
                    'models': models_out,
                    'cost_usd': round(day_cost, 2),
                    'agent_hours': round(a / 3600, 2),
                    'agent_hours_dedup': round(dedup.get(day, {}).get(p, 0) / 3600, 2),
                    'user_hours': round(u / 3600, 2),
                    'total_hours': round(total.get(day, {}).get(p, 0) / 3600, 2),
                    'agent_slots': [f'{hhmm(s["start"])}~{hhmm(s["end"])}' for s in slots[day][p]['agent']],
                    'user_slots': [f'{hhmm(s["start"])}~{hhmm(s["end"])}' for s in slots[day][p]['user']],
                }
                if with_prompts:
                    ps = prompts[day][p][:PROMPTS_PER_DAY_MAX]
                    entry['prompts'] = ps
                    entry['prompts_truncated'] = len(prompts[day][p]) > len(ps)
                out['days'][day][p] = entry
        return out

    def load_summaries():
        path = args.summaries or os.path.join(scope_dir, 'summaries.json')
        if os.path.exists(path):
            with open(path) as f:
                return json.load(f)
        return {}

    wrote_file = False
    if args.xlsx:
        from export_xlsx import write_workbook
        write_workbook(payload(False), load_summaries(), args.xlsx)
        print(t('con.wrote', lang, path=args.xlsx))
        wrote_file = True
    if args.html:
        from gen_report import write_report
        write_report(payload(False), load_summaries(), args.html)
        print(t('con.wrote', lang, path=args.html))
        wrote_file = True
    if args.json:
        json.dump(payload(True), sys.stdout, ensure_ascii=False, indent=1)
        print()
        return
    if wrote_file:
        return

    # ---- console report ----
    def fmt(sec):
        return f'{sec/3600:6.1f}h'

    print(t('con.header', lang, scope=scope, root_dir=root_dir,
            since=args.since or t('con.earliest', lang), until=args.until or t('con.latest', lang)))
    print(t('con.header.method', lang, agent_gap=th['agent_gap_max'] // 60,
            user_gap=th['user_gap_max'] // 60, away=th['user_away_credit'] // 60,
            typing=th['typing_speed']))
    print(t('con.header.pricing', lang, src=pricing_src))
    if cfg_path:
        print(f'config: {cfg_path}')
    if archived:
        print(t('con.header.archived', lang, n=len(archived)))
    elif args.no_cache:
        print(t('con.header.nocache', lang))
    print()

    print(t('con.sec.daily', lang))
    for day in sorted(days):
        da = sum(v[0] for v in days[day].values())
        du = sum(v[1] for v in days[day].values())
        print(t('con.day.line', lang, day=day, a=fmt(da), d=fmt(dedup_day.get(day, 0)),
                u=fmt(du), t=fmt(total_day.get(day, 0))))
        for p in sorted(days[day], key=lambda p: -sum(days[day][p])):
            a, u = days[day][p]
            dd = dedup.get(day, {}).get(p, 0)
            tt = total.get(day, {}).get(p, 0)
            print(f'    {p:<26}' + t('con.row', lang, a=fmt(a), d=fmt(dd), u=fmt(u), t=fmt(tt)))
            if args.slots:
                for kind in ('agent', 'user'):
                    ranges = '  '.join(f'{hhmm(s["start"])}~{hhmm(s["end"])}' for s in slots[day][p][kind])
                    if ranges:
                        print(f'        {t("con.slot." + kind, lang)}: {ranges}')
            for model, rec in sorted(mu[day][p].items()):
                c = rec_cost(model, rec)
                cost_s = f'≈${c:.2f}' if c is not None else t('con.noprice', lang)
                print('        ' + t('con.usage', lang, model=model, reqs=rec['reqs'],
                                     i=fmt_tok(rec['in']), o=fmt_tok(rec['out']),
                                     cw=fmt_tok(rec['c5m'] + rec['c1h']), cr=fmt_tok(rec['cread']),
                                     cost=cost_s))

    proj_cost = defaultdict(float)
    for day in mu:
        for p in mu[day]:
            for model, rec in mu[day][p].items():
                c = rec_cost(model, rec)
                if c is not None:
                    proj_cost[p] += c

    print('\n' + t('con.sec.project', lang))
    proj = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # [sum, user, dedup, billable]
    for day in days:
        for p, (a, u) in days[day].items():
            proj[p][0] += a
            proj[p][1] += u
            proj[p][2] += dedup.get(day, {}).get(p, 0)
            proj[p][3] += total.get(day, {}).get(p, 0)
    ta = tu = 0
    for p in sorted(proj, key=lambda p: -(proj[p][0] + proj[p][1])):
        a, u, dd, tt = proj[p]
        ta += a
        tu += u
        print(f'{p:<28}' + t('con.row', lang, a=fmt(a), d=fmt(dd), u=fmt(u), t=fmt(tt))
              + t('con.row.cost', lang, c=proj_cost[p]))
    total_dedup = sum(dedup_day.values())   # the TOTAL row merges across projects
    grand_total = sum(total_day.values())
    print(f'{t("con.total", lang):<28}'
          + t('con.row', lang, a=fmt(ta), d=fmt(total_dedup), u=fmt(tu), t=fmt(grand_total))
          + t('con.row.cost', lang, c=sum(proj_cost.values())))
    print(t('con.note.dedup', lang))

    print('\n' + t('con.sec.model', lang))
    mtot = defaultdict(lambda: dict(ZERO))
    for day in mu:
        for p in mu[day]:
            for model, rec in mu[day][p].items():
                for k in ZERO:
                    mtot[model][k] += rec[k]
    for model in sorted(mtot, key=lambda m: -(rec_cost(m, mtot[m]) or 0)):
        rec = mtot[model]
        c = rec_cost(model, rec)
        cost_s = f'≈ ${c:.2f}' if c is not None else t('con.noprice.long', lang)
        print(t('con.usage', lang, model=f'{model:<22}', reqs=f"{rec['reqs']:>5}",
                i=f"{fmt_tok(rec['in']):>7}", o=f"{fmt_tok(rec['out']):>7}",
                cw=f"{fmt_tok(rec['c5m'] + rec['c1h']):>7}", cr=f"{fmt_tok(rec['cread']):>8}",
                cost=cost_s))

    print('\n' + t('con.sec.week', lang))
    weekly = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
    for day in days:
        dt = datetime.strptime(day, '%Y-%m-%d')
        wk = (dt - timedelta(days=dt.weekday())).strftime('%Y-%m-%d')
        weekly[wk][2] += dedup_day.get(day, 0)
        weekly[wk][3] += total_day.get(day, 0)
        for p, (a, u) in days[day].items():
            weekly[wk][0] += a
            weekly[wk][1] += u
    for wk in sorted(weekly):
        a, u, dd, tt = weekly[wk]
        print(f'{wk:<16}' + t('con.row', lang, a=fmt(a), d=fmt(dd), u=fmt(u), t=fmt(tt)))


if __name__ == '__main__':
    main()

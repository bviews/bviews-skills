#!/usr/bin/env python3
"""Measure development hours from coding-agent session transcripts.

Reads the JSONL history of Claude Code, Codex, Pi and Antigravity CLI, automatically discovering
standalone and Cindy homes, and reports, per day and per project, how much time was
actually spent -- plus the token usage and its equivalent API cost. All sources
are scanned by default and merged per project, so a workspace worked on with
multiple agents is one set of numbers (see --source).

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
  Work that touched no agent at all -- a design session in a web tool, a
  meeting, a call -- leaves no transcript to measure, so it is written down by
  hand instead (log_hours.py, <data-dir>/<workspace>/manual.jsonl) and counted
  here rather than in a column of its own: it is the same person doing the same
  kind of work. An entry with a start and an end is an interval like the rest
  and merges with them, so an hour of meeting held while an agent kept running
  is one hour and not two; an entry that is only a duration has no position on
  the clock and is added on top. The notes of those entries are kept (they are
  the only record of that work), the hours are not held apart.

[Billable hours] The union of the deduplicated agent intervals and the user
  intervals: the wall clock this work actually occupied. Time spent watching
  the agent work is counted once, so max(agent dedup, user) <= billable <=
  agent dedup + user. The TOTAL row merges across projects again, so it is
  smaller than the sum of its rows. This is the number to put on an invoice.

[Usage and cost] Token counts come from the usage field of assistant events
  (Claude Code) or the per-turn token_count events (Codex), deduplicated by
  request, and are priced against the public LiteLLM table, fetched on every run
  (with a local cache and a small built-in table as fallback). A model the table
  does not know is flagged rather than silently priced at zero. Codex is sold as
  a subscription, so its figure is the equivalent API list price, not a bill.

Scope: by default the sessions of the current directory tree, i.e. the workspace
you run this in. --root-dir points somewhere else without cd-ing.

Projects: a session directory is not a project. A workspace that merely holds
several repositories is worked on from its root, so the repository each stretch
of a session actually belonged to is read out of the transcript -- the recorded
cwd of every event, and the working directory of the edits and shell commands
it ran -- and the hours are filed under it (see projects.py). Work that points
at no repository stays under the workspace root, and where the work happened
beats where the session was started -- a session opened in one repository that
spends the afternoon in the one next door spent it there. The reverse also
holds: a
session of this workspace that spends an hour in a repository *outside* it is
working on something else, and that hour is dropped rather than banked under
the workspace root (--keep-outside-work keeps it).

Cache and history: parse results are cached per session file under
<data-dir>/<workspace>/events-cache.json, invalidated by mtime+size and by the
parser version of the source that wrote them. Agents prune old transcripts; when
a file disappears its cached entry is kept and still counted, so history that was
once measured does not evaporate. Only --prune-missing deletes those entries;
--no-cache recomputes from what is on disk (and does not write back).

Output: a console report by default, --json for machine-readable data (with the
user prompts of each day, so an LLM can summarise what was delivered), --xlsx
for a client-facing Excel workbook and --html for a standalone report page.
"""
import argparse
import bisect
import json
import os
import re
import sys
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import load_config, resolve_lang, symbol_for  # noqa: E402
from i18n import t, week_span  # noqa: E402
from projects import (DEFAULT_MARKERS, OUTSIDE,  # noqa: E402
                      ProjectResolver, fill as fill_projects)
from sources import (antigravity as antigravity_src, claude as claude_src,  # noqa: E402
                     codex as codex_src, pi as pi_src, manual as manual_src)
from sources.discovery import discover_roots  # noqa: E402

# The agent histories. Hand-logged work (sources/manual.py) is not one of
# these: it has no transcript to scan and no cache to keep, it is read straight
# from <data-dir>/<workspace>/manual.jsonl further down and folded into the
# user hours.
SOURCES = {mod.NAME: mod for mod in (claude_src, codex_src, pi_src, antigravity_src)}

PRICING_URL = 'https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json'
PRICING_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'pricing_cache.json')
PRICING_MAX_AGE = 24 * 3600  # cache older than this still works, but says so

# Offline floor, so a Codex run without network still prices its tokens instead
# of reporting zero. LiteLLM (fetched or cached) always wins over this.
# USD per token, mirroring the LiteLLM field names. The figures are a snapshot
# of LiteLLM's model_prices_and_context_window.json taken on 2026-08-27; refresh
# them from that file when it has drifted.
def _p(inp, out, read):
    return {'input_cost_per_token': inp, 'output_cost_per_token': out,
            'cache_read_input_token_cost': read}


BUILTIN_PRICES = {
    'gpt-5': _p(1.25e-06, 1e-05, 1.25e-07),
    'gpt-5-codex': _p(1.25e-06, 1e-05, 1.25e-07),
    'gpt-5-mini': _p(2.5e-07, 2e-06, 2.5e-08),
    'gpt-5-nano': _p(5e-08, 4e-07, 5e-09),
    'gpt-5.1': _p(1.25e-06, 1e-05, 1.25e-07),
    'gpt-5.1-codex': _p(1.25e-06, 1e-05, 1.25e-07),
    'gpt-5.1-codex-max': _p(1.25e-06, 1e-05, 1.25e-07),
    'gpt-5.1-codex-mini': _p(2.5e-07, 2e-06, 2.5e-08),
    'gpt-5.2': _p(1.75e-06, 1.4e-05, 1.75e-07),
    'gpt-5.2-codex': _p(1.75e-06, 1.4e-05, 1.75e-07),
    'gpt-5.3-codex': _p(1.75e-06, 1.4e-05, 1.75e-07),
    'gpt-5.4': _p(2.5e-06, 1.5e-05, 2.5e-07),
    'gpt-5.4-mini': _p(7.5e-07, 4.5e-06, 7.5e-08),
    'gpt-5.4-nano': _p(2e-07, 1.25e-06, 2e-08),
    'gpt-5.5': _p(5e-06, 3e-05, 5e-07),
    'gpt-5.6': _p(4e-06, 2e-05, 4e-07),
    'gpt-5.6-luna': _p(2e-07, 1.2e-06, 2e-08),
    'gpt-5.6-sol': _p(4e-06, 2e-05, 4e-07),
    'gpt-5.6-terra': _p(2e-06, 1.2e-05, 2e-07),
    'gpt-5.6-cyber': _p(1.25e-05, 7.5e-05, 1.25e-06),
}

PROMPT_MAX_LEN = 200       # each prompt is truncated to this many characters
PROMPTS_PER_DAY_MAX = 40   # prompts kept per day per project in --json output


def parse_ts(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


def typing_est(text, th):
    return min(max(len(text) * th['typing_speed'], th['typing_min']), th['typing_max'])


def load_pricing(lang):
    """Fetch the latest price table, falling back to the local cache.

    Returns (prices, human-readable source description).
    """
    if os.environ.get('DEV_HOURS_NO_PRICING'):
        return None, 'pricing disabled (DEV_HOURS_NO_PRICING)'

    def merged(prices):
        """LiteLLM on top of the built-in floor, so a miss there still prices."""
        out = dict(BUILTIN_PRICES)
        out.update(prices)
        return out

    try:
        with urllib.request.urlopen(PRICING_URL, timeout=20) as r:
            full = json.load(r)
        # Pi can use providers beyond Anthropic/OpenAI; retain all token prices.
        fresh = full
        fresh = {k: v for k, v in fresh.items()
                 if isinstance(v, dict) and isinstance(v.get('input_cost_per_token'), (int, float))}
        with open(PRICING_CACHE, 'w') as f:
            json.dump({'fetched_at': datetime.now(timezone.utc).isoformat(), 'prices': fresh}, f)
        return merged(fresh), t('price.online', lang)
    except Exception as e:
        if os.path.exists(PRICING_CACHE):
            with open(PRICING_CACHE) as f:
                cache = json.load(f)
            age_h = (datetime.now(timezone.utc) - parse_ts(cache['fetched_at'])).total_seconds() / 3600
            note = t('price.cache', lang, age=age_h)
            if age_h * 3600 > PRICING_MAX_AGE:
                note += t('price.cache.stale', lang)
            return merged(cache['prices']), t('price.fetch_failed', lang, note=note,
                                              err=type(e).__name__)
        return dict(BUILTIN_PRICES), t('price.builtin', lang, err=type(e).__name__)


def _norm_model(name):
    return re.sub(r'[.\-_@]', '', name.split('/')[-1]).lower()


_EFFORT_SUFFIXES = ('-minimal', '-low', '-medium', '-high', '-xhigh')


def resolve_price(pricing, model):
    """Model id -> price entry, or None. Never guesses a price."""
    if not pricing or not model:
        return None

    def lookup(name, allow_substring=True):
        if not name:
            return None
        for k in (name, f'anthropic.{name}', f'anthropic/{name}', f'claude-{name}',
                  f'openai/{name}', f'gpt-{name}',
                  f'gemini/{name}', f'google/{name}', f'vertex_ai/{name}'):
            if k in pricing:
                return pricing[k]
        # Providers spell the same model differently (gpt-5.2-codex / gpt-5-2-codex,
        # vendor prefixes); compare on a normalised form before giving up.
        norm = _norm_model(name)
        cands = [k for k in pricing if _norm_model(k) == norm]
        if not cands and allow_substring:
            cands = [k for k in pricing if name in k]
        return pricing[min(cands, key=lambda k: (len(k), k))] if cands else None

    hit = lookup(model)
    if hit is not None:
        return hit
    low = model.lower()
    for suffix in _EFFORT_SUFFIXES:
        if low.endswith(suffix):
            base = model[:-len(suffix)]
            leaf = base.split('/')[-1]
            if len(leaf) >= 3:
                return lookup(base, allow_substring=False)
    return None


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


def last_summary_day(path):
    """The latest date with a delivery summary, or None when there is none."""
    try:
        with open(path) as f:
            days = [d for d, projs in json.load(f).items() if projs]
    except (OSError, ValueError):
        return None
    return max(days) if days else None


def build_parser():
    ap = argparse.ArgumentParser(
        description='Measure development hours from Claude Code, Codex, Pi and Antigravity CLI, including Cindy.')
    ap.add_argument('--since', help="YYYY-MM-DD, inclusive; 'last' = from the last day that "
                                    'already has a delivery summary (the incremental run)')
    ap.add_argument('--until', help='YYYY-MM-DD, inclusive')
    ap.add_argument('--json', action='store_true',
                    help='machine-readable output, including each day\'s prompts and time blocks')
    ap.add_argument('--slots', action='store_true',
                    help='console output: list the working blocks of each day')
    ap.add_argument('--xlsx', metavar='PATH', help='write a client-facing Excel workbook')
    ap.add_argument('--xlsx-detail', action='store_true',
                    help='workbook: add the agent/user hour breakdown and the token columns '
                         '(default: billable hours and cost only)')
    ap.add_argument('--html', metavar='PATH', help='write a standalone HTML report')
    ap.add_argument('--summaries', metavar='PATH',
                    help='daily delivery summaries to embed in the xlsx/html report '
                         '(default: <data-dir>/<workspace>/summaries.json)')
    ap.add_argument('--root-dir', default=os.getcwd(),
                    help='workspace to measure; decides which sessions are scanned (default: cwd)')
    ap.add_argument('--source', choices=['claude', 'codex', 'pi', 'antigravity', 'auto'], default='auto',
                    help='which history format to read (default: auto = all, merged per project)')
    ap.add_argument('--root', action='append',
                    help='Claude projects directory; repeat for multiple roots (replaces discovery)')
    ap.add_argument('--codex-root', action='append',
                    help='Codex home; repeat for multiple roots (replaces discovery)')
    ap.add_argument('--pi-root', action='append',
                    help='Pi agent home; repeat for multiple roots (replaces discovery)')
    ap.add_argument('--antigravity-root', action='append',
                    help='Antigravity CLI data directory; repeat for multiple roots (replaces discovery)')
    ap.add_argument('--cindy-root', action='append',
                    help='Cindy user-data directory; repeat for multiple installations')
    ap.add_argument('--no-cindy', action='store_true', help='disable automatic Cindy discovery')
    ap.add_argument('--include-background', action='store_true',
                    help='include automatic titles and approval checks (never human typing)')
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
    ap.add_argument('--keep-outside-work', action='store_true',
                    help='count time a session spent in repositories outside this workspace '
                         '(default: drop it -- it belongs to whatever it was working on)')
    ap.add_argument('--no-subprojects', action='store_true',
                    help='file every session under its session directory, without reading '
                         'the repositories it worked in out of the transcript')
    ap.add_argument('--no-manual', action='store_true',
                    help='leave out the hand-logged work in <data-dir>/<workspace>/manual.jsonl '
                         '(default: counted as user hours, like the rest of the human work)')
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

    root_dir = os.path.abspath(args.root_dir)
    prefix = args.prefix or claude_src.prefix_for(root_dir)
    pcfg = cfg.get('projects') or {}
    resolver = ProjectResolver(root_dir, prefix, markers=pcfg.get('markers') or DEFAULT_MARKERS,
                               enabled=pcfg.get('detect_subprojects', True)
                               and not args.no_subprojects,
                               drop_outside=pcfg.get('drop_outside_work', True)
                               and not args.keep_outside_work)
    scope = os.path.basename(root_dir)
    scope_dir = os.path.join(args.data_dir, scope)
    os.makedirs(scope_dir, exist_ok=True)
    summaries_path = args.summaries or os.path.join(scope_dir, 'summaries.json')

    # `--since last` is the incremental run: from the last day that already has
    # a delivery summary (inclusive -- that day may have grown since it was
    # written) up to now. A workspace with no summaries yet has nothing to
    # continue from, so it is measured in full, and the console says so.
    if args.since == 'last':
        args.since = last_summary_day(summaries_path)
        if args.since is None:
            print(t('con.since_last.none', lang), file=sys.stderr)
        else:
            print(t('con.since_last', lang, day=args.since), file=sys.stderr)
    since = datetime.strptime(args.since, '%Y-%m-%d').replace(tzinfo=TZ) if args.since else None
    until = datetime.strptime(args.until, '%Y-%m-%d').replace(tzinfo=TZ) + timedelta(days=1) if args.until else None
    cache_path = os.path.join(scope_dir, 'events-cache.json')
    cache, cache_dirty = {}, False
    if not args.no_cache and os.path.exists(cache_path):
        try:
            with open(cache_path) as f:
                cache = json.load(f)
        except Exception:
            cache = {}

    days = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))  # day -> proj -> [agent, user]
    outside = [0.0, 0]   # [seconds, messages] spent on projects beyond this workspace
    human_msgs = []    # (t, project, full text) global timeline
    intervals = []     # (start, end, project, kind) active intervals, for the block view
    usage_by_req = {}  # (source, requestId) -> usage; later events win

    def consume(pname, data, source):
        """Fold one parsed session into the totals (from disk or from the cache).

        `pname` is where the session lived; the directories it recorded say
        which repository inside the workspace each stretch of it was actually
        about, so every event carries its own project and one session can
        contribute to two of them. Records cached before this existed carry no
        directories and simply stay under `pname`.
        """
        # Each distinct directory of this session -> the project it belongs to.
        recorded_dirs = data.get('dirs') or []
        external = recorded_dirs and codex_src.project_for(recorded_dirs[0], root_dir, prefix) is None
        named = []
        for d in recorded_dirs:
            p = resolver(d)
            # A session discovered by an edit/command can start in a dialogue
            # outside this workspace. The workspace itself must then be an
            # explicit hint, rather than falling back to the dialogue's name.
            if external and p is None:
                local = codex_src.project_for(d, root_dir, prefix)
                if local is not None:
                    p = '(root)' if any(os.path.exists(os.path.join(root_dir, m)) for m in resolver.markers) else local
            named.append(p)

        def hint(idx):
            return named[idx] if 0 <= idx < len(named) else None

        evs = []
        for ev in data['events']:
            # What the event named itself comes first -- an edit written there,
            # a command that cd-ed there. The shell's own directory is the
            # fallback: it is where the terminal happens to be, and it stays put
            # while `cd x && make` or an absolute path does the work elsewhere.
            p = hint(ev[4] if len(ev) > 4 else -1)
            if p is None:
                p = hint(ev[3] if len(ev) > 3 else -1)
            evs.append((parse_ts(ev[0]), ev[1], ev[2], p))
        evs.sort(key=lambda e: e[0])
        ev_projects = fill_projects([e[3] for e in evs], pname)
        ev_times = [e[0] for e in evs]

        def project_at(ts):
            """The project this session was working on at a point in time."""
            if not evs:
                return pname
            return ev_projects[max(bisect.bisect_right(ev_times, ts) - 1, 0)]

        for rid, ts, model, i, o, c5, c1, cr in data['usage']:
            at = parse_ts(ts)
            proj = project_at(at)
            if proj == OUTSIDE:
                continue      # another project's tokens
            usage_by_req[(source, rid)] = (
                at, proj, model, {'in': i, 'out': o, 'c5m': c5, 'c1h': c1, 'cread': cr}, source)
        if not evs:
            return
        if since and evs[-1][0] < since:
            return
        if until and evs[0][0] >= until:
            return
        # A message on a project beyond this workspace stays on the timeline --
        # it is still the same person, and the next message's gap is measured
        # from it -- but nothing is credited to this workspace for it.
        for (ts, h, txt, _), proj in zip(evs, ev_projects):
            if h and txt and (not since or ts >= since) and (not until or ts < until):
                human_msgs.append((ts, proj, txt))
        for (t0, _, _, _), (t1, human1, _, _), proj in zip(evs, evs[1:], ev_projects[1:]):
            if human1:
                continue  # user hours are computed on the global timeline instead
            if since and t1 < since:
                continue
            if until and t1 >= until:
                continue
            gap = (t1 - t0).total_seconds()
            if not 0 < gap <= th['agent_gap_max']:
                continue
            if proj == OUTSIDE:
                outside[0] += gap
                continue
            days[t1.astimezone(TZ).strftime('%Y-%m-%d')][proj][0] += gap
            intervals.append((t0, t1, proj, 'agent'))

    overrides = {'claude': args.root, 'codex': args.codex_root, 'pi': args.pi_root,
                 'antigravity': args.antigravity_root}
    selected_roots = discover_roots(overrides, cindy=args.cindy_root,
                                    include_cindy=not args.no_cindy, existing=False)
    roots = {source: [p for p in paths if os.path.isdir(p)] for source, paths in selected_roots.items()}
    requested = [n for n in SOURCES if args.source in (n, 'auto')]
    source_inventory = []

    def entry_source(ent):
        """Cache entries written before --source existed are Claude Code's."""
        return ent.get('source', claude_src.NAME)

    def session_key(source, path, project):
        """What makes two records the same session, when the path cannot say.

        Codex names a rollout after its session and archives it by copying or
        moving the file into archived_sessions/, so one session shows up under
        two paths -- and the cache, keyed by path, would count it twice: once
        from disk and once from the entry the old path left behind. The
        filename is the identity there. Claude copies produced by config-home
        migration also share a filename, but unrelated projects can legitimately
        use the same name, so the project participates in that identity.
        """
        if source == claude_src.NAME:
            return (source, project, os.path.basename(path))
        if source == antigravity_src.NAME:
            return (source, antigravity_src.conversation_id_for(path))
        return (source, os.path.basename(path))

    def legacy_project(path):
        return claude_src.project_of_path(path, (args.root or [claude_src.DEFAULT_ROOT])[0], prefix)

    def selected_archive(path, source):
        # An explicit source/root filter applies to cached history too. Without
        # filters, a removed app home must still keep its already measured work.
        if not (overrides[source] or args.no_cindy or args.cindy_root):
            return True
        real = os.path.normcase(os.path.realpath(path))
        return any(real.startswith(os.path.normcase(os.path.realpath(root)) + os.sep)
                   for root in selected_roots[source])

    # Reset per-run source caches so a new run retries transient external errors.
    for mod in SOURCES.values():
        reset = getattr(mod, 'reset_caches', None)
        if reset:
            reset()

    # Pass A: agent hours per session, and collect human messages (parsing is cached)
    scanned, counted, candidates = set(), set(), {}
    for sname in requested:
        for sroot in roots[sname]:
            inventory = {'source': sname, 'root': sroot, 'sessions': 0, 'excluded_background': 0}
            source_inventory.append(inventory)
            for jf, pname, is_subagent in SOURCES[sname].iter_sessions(sroot, root_dir, prefix):
                st = os.stat(jf)
                scanned.add(jf)
                key = session_key(sname, jf, pname)
                candidate = (st.st_size, st.st_mtime, sname, jf, pname, is_subagent, inventory)
                if key not in candidates or candidate[:2] > candidates[key][:2]:
                    candidates[key] = candidate
    for key, (_, _, sname, jf, pname, is_subagent, inventory) in candidates.items():
        mod = SOURCES[sname]
        st = os.stat(jf)
        counted.add(key)
        ent = cache.get(jf)
        sig_fn = getattr(mod, 'cache_sig', None)
        meta_sig = sig_fn(jf, is_subagent) if sig_fn else None
        cacheable = sig_fn is None or meta_sig is not None
        # Reuse only when the file is untouched *and* the cached record came
        # from this source's current parser (and matching external metadata).
        # If cache_sig returns None, external metadata is degraded: parse live
        # and leave events-cache.json untouched.
        if (cacheable and ent and ent.get('mtime') == st.st_mtime and ent.get('size') == st.st_size
                and entry_source(ent) == sname and ent.get('v', 1) == mod.PARSE_VERSION
                and ent.get('meta_sig') == meta_sig):
            data = ent['data']   # unchanged -> reuse; changed -> reparse and overwrite
        else:
            data = mod.parse(jf, is_subagent)
            if cacheable:
                rec = {'mtime': st.st_mtime, 'size': st.st_size, 'v': mod.PARSE_VERSION,
                       'source': sname, 'project': pname, 'data': data}
                if meta_sig is not None:
                    rec['meta_sig'] = meta_sig
                cache[jf] = rec
                cache_dirty = True
        # Keep the owning repository after a worktree and its transcript are pruned.
        session_dirs = data.get('dirs') or []
        owner = resolver(session_dirs[0]) if session_dirs else None
        if owner and owner != OUTSIDE:
            pname = owner
            if cacheable and cache[jf].get('owner_project') != owner:
                cache[jf]['owner_project'] = owner
                cache_dirty = True
        if data.get('background') and not args.include_background:
            inventory['excluded_background'] += 1
            continue
        inventory['sessions'] += 1
        consume(pname, data, sname)

    # Coding agents prune old transcripts. A missing file does not mean the work
    # never happened: entries already parsed are kept and still counted, so
    # rerunning the same range does not silently erase history. Only the sources
    # being read this run take part, so --source claude does not resurrect Codex.
    # A source whose home is missing is skipped above, but its cached history
    # is not: that is exactly the case this archive exists for. What is *not*
    # archived history is a Codex rollout that merely moved into
    # archived_sessions/ and left its old path in the cache -- session_key sees
    # that it was already read this run.
    missing = sorted((k for k in cache
                      if k not in scanned and entry_source(cache[k]) in requested
                      and not os.path.exists(k)
                      and selected_archive(k, entry_source(cache[k]))),
                     key=lambda k: cache[k].get('size', 0), reverse=True)
    if missing and args.prune_missing:
        for k in missing:
            del cache[k]
        cache_dirty = True
        missing = []
    archived = []
    for k in missing:
        ent = cache[k]
        pname = ent.get('project') or legacy_project(k)
        key = session_key(entry_source(ent), k, pname)
        if key in counted:
            continue     # the same session was already read, under another path
        counted.add(key)
        if ent['data'].get('background') and not args.include_background:
            continue
        archived.append(k)
        # Codex rollout paths carry no project, so every entry written since
        # --source records one; older Claude entries are read off the path.
        consume(ent.get('owner_project') or pname, ent['data'], entry_source(ent))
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
        est = typing_est(txt, th)
        gap = (ts - prev_t).total_seconds() if prev_t else None
        if gap is None or gap > th['user_gap_max']:
            credit = max(th['user_away_credit'], est)
        else:
            credit = max(gap, est)
        prev_t = ts
        if p == OUTSIDE:
            outside[0] += credit
            outside[1] += 1
            continue
        prompts[day][p].append(short)
        days[day][p][1] += credit
        intervals.append((ts - timedelta(seconds=credit), ts, p, 'user'))

    # Pass C: work that never touched an agent -- a design session in a web
    # tool, a meeting, a call -- logged by hand (log_hours.py). It is the same
    # person working, so it lands in the user hours of pass B rather than in a
    # category of its own; only the notes are kept apart, because nothing else
    # records what that time was. An entry with a start and an end is an
    # interval like the others and merges with them, so an hour in a meeting
    # while a subagent kept running is one hour. An entry that is only a
    # duration has no place on the clock: it is added on top and flagged as
    # such, never merged.
    manual_entries = defaultdict(lambda: defaultdict(list))   # day -> proj -> [entry]
    floating = defaultdict(lambda: defaultdict(float))        # day -> proj -> seconds with no time of day
    floating_day = defaultdict(float)
    if not args.no_manual:
        for ent in manual_src.load(scope_dir):
            iv = manual_src.interval(ent, TZ)
            # Filed under the day it ended, like every other interval here (an
            # agent gap is charged to the day of its later event), so a stretch
            # that crosses midnight keeps its hours and its block on one day.
            at = iv[1] if iv else datetime.strptime(ent['date'], '%Y-%m-%d').replace(tzinfo=TZ)
            if since and at < since:
                continue
            if until and at >= until:
                continue
            day = at.astimezone(TZ).strftime('%Y-%m-%d')
            p = ent['project']
            secs = manual_src.seconds(ent)
            days[day][p][1] += secs
            manual_entries[day][p].append(ent)
            if iv:
                intervals.append((iv[0], iv[1], p, 'user'))
            else:
                floating[day][p] += secs
                floating_day[day] += secs

    # Working blocks: per day and project. 'agent' and 'user' are kept apart
    # for the reports that show them; 'work' is the two merged, which is what a
    # client wants to read -- one column of the hours of the day that were
    # occupied. Adjacent intervals closer than slot_merge_gap become one block.
    slots = defaultdict(lambda: defaultdict(lambda: {'agent': [], 'user': [], 'work': []}))
    day_slots = defaultdict(list)    # day -> blocks merged across every project

    def merge_blocks(ivs):
        out, cur = [], None
        for s, e in sorted(ivs):
            if cur and (s - cur['end']).total_seconds() <= th['slot_merge_gap']:
                cur['end'] = max(cur['end'], e)
            else:
                if cur:
                    out.append(cur)
                cur = {'start': s, 'end': e}
        if cur:
            out.append(cur)
        return out

    by_key = defaultdict(list)
    for s, e, p, kind in intervals:
        by_key[(p, kind)].append((s, e))
        by_key[(p, 'work')].append((s, e))
    for (p, kind), ivs in by_key.items():
        for b in merge_blocks(ivs):
            slots[b['end'].astimezone(TZ).strftime('%Y-%m-%d')][p][kind].append(b)
    # The day as one line, which is how a timesheet reads: the projects of a day
    # are worked in the same stretches, so their blocks merge rather than stack.
    for b in merge_blocks([(s, e) for s, e, _, _ in intervals]):
        day_slots[b['end'].astimezone(TZ).strftime('%Y-%m-%d')].append(b)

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
    uiv = defaultdict(lambda: defaultdict(list))   # day -> proj -> [(s,e)]  user, logged included
    tiv = defaultdict(lambda: defaultdict(list))   # day -> proj -> [(s,e)]  agent + user
    tiv_day = defaultdict(list)
    for s, e, p, kind in intervals:
        day = e.astimezone(TZ).strftime('%Y-%m-%d')
        tiv[day][p].append((s, e))
        tiv_day[day].append((s, e))
        if kind == 'agent':
            aiv[day][p].append((s, e))
            aiv_day[day].append((s, e))
        else:
            uiv[day][p].append((s, e))
    dedup = {day: {p: union_secs(v) for p, v in aiv[day].items()} for day in aiv}
    dedup_day = {day: union_secs(v) for day, v in aiv_day.items()}
    # User hours: the union of those intervals rather than their sum, now that
    # hand-logged work is among them -- an afternoon spent in a meeting while
    # also typing at an agent was one afternoon. The message-driven intervals
    # of pass B never overlap each other (each one credits the gap since the
    # previous message anywhere), so a workspace with nothing logged keeps
    # exactly the hours it had. A logged duration with no time of day is not an
    # interval and stays additive.
    for day in uiv:
        for p, ivs in uiv[day].items():
            days[day][p][1] = union_secs(ivs) + floating.get(day, {}).get(p, 0.0)
    # Billable: agent-dedup intervals unioned with the user ones, so watching
    # the agent work is counted once. Hand-logged durations without a time of
    # day cannot join the union; they go on top.
    total = defaultdict(dict)
    for day in set(tiv) | set(floating):
        for p in set(tiv.get(day, {})) | set(floating.get(day, {})):
            total[day][p] = union_secs(tiv[day][p]) + floating[day][p]
    total_day = {day: union_secs(tiv_day[day]) + floating_day[day]
                 for day in set(tiv_day) | set(floating_day)}

    # Token usage aggregated per day/project/model (already deduped by requestId)
    ZERO = {'in': 0, 'out': 0, 'c5m': 0, 'c1h': 0, 'cread': 0, 'reqs': 0}
    mu = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: dict(ZERO))))
    model_sources = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    for ts, p, model, u, source in usage_by_req.values():
        if since and ts < since:
            continue
        if until and ts >= until:
            continue
        rec = mu[ts.astimezone(TZ).strftime('%Y-%m-%d')][p][model]
        for k in ('in', 'out', 'c5m', 'c1h', 'cread'):
            rec[k] += u[k]
        rec['reqs'] += 1
        model_sources[ts.astimezone(TZ).strftime('%Y-%m-%d')][p][model].add(source)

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
               'sources': source_inventory,
               'outside_hours': round(outside[0] / 3600, 2),
               'outside_messages': outside[1],
               'config': {'lang': lang, 'currency': cfg['currency'],
                          'currency_symbol': symbol_for(cfg['currency'], cfg['currency_symbol']),
                          'rate': cfg['rate'],
                          'client': cfg['client'], 'report_title': cfg['report_title'],
                          'timezone': cfg['timezone'], 'thresholds': th},
               'day_work_slots': {day: [f'{hhmm(b["start"])}~{hhmm(b["end"])}' for b in bs]
                                  for day, bs in sorted(day_slots.items())},
               'day_agent_dedup_hours': {day: round(v / 3600, 2) for day, v in sorted(dedup_day.items())},
               'day_total_hours': {day: round(v / 3600, 2) for day, v in sorted(total_day.items())},
               'total_hours': round(sum(total_day.values()) / 3600, 2),
               # Of the user hours, the part that was logged without a time of
               # day: it could not join any union, so the reports say so.
               'user_hours_unanchored': round(sum(floating_day.values()) / 3600, 2),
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
                        'sources': sorted(model_sources[day][p][model]),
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
                    'work_slots': [f'{hhmm(s["start"])}~{hhmm(s["end"])}' for s in slots[day][p]['work']],
                    # What the hand-logged part of those user hours was, entry by
                    # entry: the reports print it and the summariser reads it --
                    # these notes are the only record of that work, there is no
                    # transcript behind it.
                    'manual_entries': [
                        {'id': e['id'], 'kind': e['kind'], 'note': e['note'],
                         'hours': round(manual_src.seconds(e) / 3600, 2),
                         'slot': f'{e["start"]}~{e["end"]}' if manual_src.is_anchored(e) else None,
                         'refs': e.get('refs', []), 'origin': e.get('origin', 'hand')}
                        for e in manual_entries[day][p]],
                }
                if with_prompts:
                    ps = prompts[day][p][:PROMPTS_PER_DAY_MAX]
                    entry['prompts'] = ps
                    entry['prompts_truncated'] = len(prompts[day][p]) > len(ps)
                out['days'][day][p] = entry
        return out

    def load_summaries():
        if os.path.exists(summaries_path):
            with open(summaries_path) as f:
                return json.load(f)
        return {}

    wrote_file = False
    if args.xlsx:
        from export_xlsx import write_workbook
        write_workbook(payload(False), load_summaries(), args.xlsx, detail=args.xlsx_detail)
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
    for source in source_inventory:
        print(t('con.header.source', lang, **source))
    if cfg_path:
        print(f'config: {cfg_path}')
    if outside[0]:
        print(t('con.header.outside', lang, h=outside[0] / 3600, n=outside[1]))
    if archived:
        print(t('con.header.archived', lang, n=len(archived)))
    elif args.no_cache:
        print(t('con.header.nocache', lang))
    print()

    def row(a, dd, u, tt):
        return t('con.row', lang, a=fmt(a), d=fmt(dd), u=fmt(u), t=fmt(tt))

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
            print(f'    {p:<26}' + row(a, dd, u, tt))
            if args.slots:
                for kind in ('agent', 'user'):
                    ranges = '  '.join(f'{hhmm(s["start"])}~{hhmm(s["end"])}' for s in slots[day][p][kind])
                    if ranges:
                        print(f'        {t("con.slot." + kind, lang)}: {ranges}')
            for e in manual_entries[day][p]:
                when = f'{e["start"]}~{e["end"]}' if manual_src.is_anchored(e) else t('con.logged.floating', lang)
                print(f'        [{t("m.kind." + e["kind"], lang)}] {when}  '
                      f'{manual_src.seconds(e) / 3600:.1f}h  {e["note"]}')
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
        print(f'{p:<28}' + row(a, dd, u, tt) + t('con.row.cost', lang, c=proj_cost[p]))
    total_dedup = sum(dedup_day.values())   # the TOTAL row merges across projects
    grand_total = sum(total_day.values())
    print(f'{t("con.total", lang):<28}' + row(ta, total_dedup, tu, grand_total)
          + t('con.row.cost', lang, c=sum(proj_cost.values())))
    print(t('con.note.dedup', lang))
    if sum(floating_day.values()):
        print(t('con.note.floating', lang, h=sum(floating_day.values()) / 3600))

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
    lo = args.since or (min(days) if days else '')
    hi = args.until or (max(days) if days else '')
    for wk in sorted(weekly):
        a, u, dd, tt = weekly[wk]
        print(f'{week_span(wk, lo, hi):<24}' + row(a, dd, u, tt))


if __name__ == '__main__':
    main()

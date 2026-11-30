#!/usr/bin/env python3
"""Render dev_hours.py output as a single self-contained HTML report.

Usage:
    python3 dev_hours.py --since 2026-08-01 --html report.html
    python3 gen_report.py full.json report.html [summaries.json]

The page has no external assets, so it can be published as an artifact, mailed
as an attachment or dropped on any static host.
"""
import html
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import resolve_lang  # noqa: E402
from i18n import t, week_span, weekday_names  # noqa: E402

CSS = """
:root {
  --bg:#F4F7F6; --surface:#FFFFFF; --ink:#17322C; --muted:#5C736D; --line:#DCE6E3;
  --teal:#0F7A68; --teal-soft:#D7EAE5; --amber:#B97E1E; --amber-soft:#F2E4C8;
  --plum:#6B4E9B; --warn:#B3462E;
}
@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {
  --bg:#0F1C19; --surface:#152220; --ink:#D9E6E2; --muted:#8AA39C; --line:#24352F;
  --teal:#3CB8A0; --teal-soft:#1C3A34; --amber:#DFA544; --amber-soft:#3A2F1A;
  --plum:#A98BD6; --warn:#E07B5F;
} }
:root[data-theme="dark"] {
  --bg:#0F1C19; --surface:#152220; --ink:#D9E6E2; --muted:#8AA39C; --line:#24352F;
  --teal:#3CB8A0; --teal-soft:#1C3A34; --amber:#DFA544; --amber-soft:#3A2F1A;
  --plum:#A98BD6; --warn:#E07B5F;
}
* { box-sizing:border-box }
body { background:var(--bg); color:var(--ink); margin:0;
  font:15px/1.65 system-ui,-apple-system,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif; }
.wrap { max-width:1080px; margin:0 auto; padding:40px 24px 80px; }
header.page h1 { font-size:26px; letter-spacing:.02em; margin:0 0 4px; text-wrap:balance }
.meta { color:var(--muted); font-size:13px; margin:0 0 8px }
.legend { display:flex; gap:18px; font-size:13px; color:var(--muted); margin:14px 0 26px }
.legend i { display:inline-block; width:11px; height:11px; border-radius:2px; margin-right:6px; vertical-align:-1px }
.legend .lg-a i { background:var(--teal) } .legend .lg-u i { background:var(--amber) }
.cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:14px; margin:0 0 30px }
.card { background:var(--surface); border:1px solid var(--line); border-radius:6px; padding:16px 18px }
.card .k { font-size:12px; color:var(--muted); letter-spacing:.08em; text-transform:uppercase }
.card .v { font-size:26px; font-weight:700; font-variant-numeric:tabular-nums; margin-top:2px }
.card .v small { font-size:14px; font-weight:400; color:var(--muted) }
.card .note { font-size:11px; color:var(--muted); margin-top:2px }
.card.hero { border-color:var(--teal); background:var(--teal-soft) }
.card.hero .v { color:var(--teal) }
.footnote { font-size:12px; color:var(--muted); margin:8px 2px 0 }
h2 { font-size:17px; margin:36px 0 12px; letter-spacing:.02em }
.tablebox { background:var(--surface); border:1px solid var(--line); border-radius:6px; overflow-x:auto }
table { border-collapse:collapse; width:100%; min-width:640px; font-size:14px }
th,td { padding:9px 14px; text-align:left; border-top:1px solid var(--line); white-space:nowrap }
thead th { border-top:none; font-size:12px; color:var(--muted); letter-spacing:.06em; font-weight:600 }
tbody th { font-weight:600 }
td.n { text-align:right; font-family:ui-monospace,Menlo,monospace; font-size:13px; font-variant-numeric:tabular-nums }
td.strong { font-weight:700 }
tr.total th, tr.total td { border-top:2px solid var(--line); font-weight:700 }
td.viz { width:30% }
.bar { display:flex; height:10px; border-radius:2px; overflow:hidden; background:transparent }
.seg.agent { background:var(--teal) } .seg.user { background:var(--amber) }
.warn { color:var(--warn); font-weight:600 }
.day { background:var(--surface); border:1px solid var(--line); border-radius:6px; padding:16px 18px; margin:0 0 14px }
.day header { display:flex; justify-content:space-between; align-items:baseline; flex-wrap:wrap; gap:6px }
.day h3 { margin:0; font-size:15px }
.day .wd { color:var(--muted); font-weight:400; font-size:13px }
.day-sum { color:var(--muted); font-size:13px; font-variant-numeric:tabular-nums }
.axis { position:relative; height:14px; margin:14px 0 0; font-size:10px; color:var(--muted);
  font-family:ui-monospace,Menlo,monospace }
.axis span { position:absolute; transform:translateX(-50%) }
.day-proj { margin-top:12px }
.dp-head { display:flex; justify-content:space-between; flex-wrap:wrap; gap:4px; font-size:13px }
.dp-name { font-weight:600 }
.dp-nums { color:var(--muted); font-variant-numeric:tabular-nums }
.dp-nums b { color:var(--ink); font-weight:600 }
.tl { position:relative; margin-top:5px }
.gl-layer { position:absolute; inset:0; pointer-events:none }
.gl { position:absolute; top:0; bottom:0; width:1px; background:var(--line) }
.gl:first-child, .gl:last-child { background:transparent }
.tl-row { position:relative; height:9px; margin:2px 0; background:linear-gradient(var(--bg),var(--bg)); border-radius:2px }
.tl-seg { position:absolute; top:0; bottom:0; border-radius:2px }
.tl-seg.agent { background:var(--teal) }
.tl-seg.user { background:var(--amber) }
.dp-summary { font-size:13px; line-height:1.7; margin-top:6px; max-width:72em }
.dp-logged { font-size:12px; color:var(--muted); margin-top:5px; max-width:72em }
.dp-logged .kind { display:inline-block; font-size:11px; color:var(--plum); border:1px solid var(--line);
  border-radius:10px; padding:0 7px; margin-right:6px; vertical-align:1px }
.dp-logged .when { font-family:ui-monospace,Menlo,monospace; margin-right:6px }
.dp-summary .refs { margin-left:6px }
.ref { display:inline-block; font-size:11px; font-family:ui-monospace,Menlo,monospace;
  color:var(--teal); border:1px solid var(--line); border-radius:10px; padding:0 8px;
  margin:0 4px 2px 0; text-decoration:none; vertical-align:1px }
.ref:hover { border-color:var(--teal) }
.dp-models { font-size:12px; color:var(--muted); margin-top:5px; font-family:ui-monospace,Menlo,monospace;
  white-space:normal }
footer { color:var(--muted); font-size:12px; margin-top:40px; border-top:1px solid var(--line); padding-top:14px }
"""


def f1(x):
    """One decimal, rounded half up, so the HTML and the spreadsheet agree.

    Except when that would print a real number as nothing: a few minutes of
    hand-typing is 0.01h, and "0.0h" next to an hour of agent time reads as a
    bug rather than as what it is -- a task fired off in one line and left to
    run. Anything under half a tick keeps two decimals.
    """
    d = Decimal(str(x))
    if d != 0 and abs(d) < Decimal('0.05'):
        return str(d.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    return str(d.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP))


def _week_of(day):
    dt = datetime.strptime(day, '%Y-%m-%d')
    return (dt - timedelta(days=dt.weekday())).strftime('%Y-%m-%d')


def _fmt_tok(n):
    if n >= 1e6:
        return f'{f1(n/1e6)}M'
    if n >= 1e3:
        return f'{n/1e3:.0f}k'
    return str(int(n))


def _agent_kind(model):
    """Return a display-only source label inferred from the model id."""
    name = model.lower().split('/')[-1]
    if name.startswith('claude'):
        return 'claude'
    if name.startswith('gpt-') or 'codex' in name:
        return 'codex'
    return 'other'


def _agent_name(model, lang, sources=None):
    if sources:
        return " · ".join(t(f'r.agent.{source}', lang) for source in sorted(sources))
    return t(f'r.agent.{_agent_kind(model)}', lang)


def _hm(hhmm):
    h, m = hhmm.split(':')
    return int(h) + int(m) / 60


def render(data, summaries, lang=None):
    cfg = data.get('config', {})
    lang = resolve_lang(lang or cfg.get('lang'))
    sym = cfg.get('currency_symbol') or '$'
    scope = data.get('scope', '')
    title = (cfg.get('report_title') or '').replace('{scope}', scope) or t('r.title', lang, scope=scope)
    days = data['days']
    # The range the report covers, which is what the week rows are clipped to:
    # what was asked for when a range was given, what was found otherwise.
    first, last = (min(days), max(days)) if days else ('', '')
    lo = data.get('since') or first
    hi = data.get('until') or last
    wdays = weekday_names(lang)
    summaries = summaries or {}

    def pname(p):
        return t('r.root_project', lang, scope=scope) if p == '(root)' else p

    def wd(day):
        return wdays[datetime.strptime(day, '%Y-%m-%d').weekday()]

    day_dedup = data.get('day_agent_dedup_hours', {})
    day_total = data.get('day_total_hours', {})
    proj = defaultdict(lambda: {'a': 0.0, 'd': 0.0, 'u': 0.0, 't': 0.0, 'c': 0.0})
    model = defaultdict(lambda: defaultdict(float))
    weekly = defaultdict(lambda: {'a': 0.0, 'd': 0.0, 'u': 0.0, 't': 0.0, 'c': 0.0})
    tmin, tmax = 24.0, 0.0
    for day, dd in day_dedup.items():
        weekly[_week_of(day)]['d'] += dd
    for day, dt_ in day_total.items():
        weekly[_week_of(day)]['t'] += dt_
    for day, projs in days.items():
        for p, v in projs.items():
            proj[p]['a'] += v['agent_hours']
            proj[p]['u'] += v['user_hours']
            proj[p]['c'] += v['cost_usd']
            proj[p]['d'] += v.get('agent_hours_dedup', v['agent_hours'])
            proj[p]['t'] += v.get('total_hours', 0.0)
            weekly[_week_of(day)]['a'] += v['agent_hours']
            weekly[_week_of(day)]['u'] += v['user_hours']
            weekly[_week_of(day)]['c'] += v['cost_usd']
            for m, mv in v.get('models', {}).items():
                for k in ('requests', 'input', 'output', 'cache_write_5m', 'cache_write_1h', 'cache_read'):
                    model[m][k] += mv[k]
                model[m].setdefault('sources', set()).update(mv.get('sources', []))
                if mv['cost_usd'] is not None:
                    model[m]['cost'] += mv['cost_usd']
                else:
                    model[m]['no_price'] = 1
            for key in ('agent_slots', 'user_slots'):
                for s in v.get(key, []):
                    a, b = s.split('~')
                    tmin, tmax = min(tmin, _hm(a)), max(tmax, _hm(b))

    tmin, tmax = int(tmin), min(24, int(tmax) + 1)
    span = max(tmax - tmin, 1)
    TA = sum(v['a'] for v in proj.values())
    TD = sum(day_dedup.values())
    TU = sum(v['u'] for v in proj.values())
    TT = data.get('total_hours', sum(day_total.values()))
    TC = sum(v['c'] for v in proj.values())
    # The part of the user hours that was logged without a time of day, which
    # is the one thing about hand-logged work the report still has to say.
    floating = data.get('user_hours_unanchored', 0) or 0

    def bar(a, u, scale):
        return (f'<div class="bar"><span class="seg agent" style="width:{f1(a/scale*100)}%"></span>'
                f'<span class="seg user" style="width:{f1(u/scale*100)}%"></span></div>')

    def load_of(v):
        """What a distribution bar is scaled by: everything that adds up."""
        return v['a'] + v['u']

    def hour_cells(v):
        """The hour columns of a table row."""
        return (f'<td class="n">{f1(v["a"])}</td><td class="n">{f1(v["d"])}</td>'
                f'<td class="n">{f1(v["u"])}</td>'
                f'<td class="n strong">{f1(v["t"])}</td>')

    hour_heads = (f'<th style="text-align:right">{t("r.col.agent_sum", lang)}</th>'
                  f'<th style="text-align:right">{t("r.col.agent_dedup", lang)}</th>'
                  f'<th style="text-align:right">{t("r.col.user", lang)}</th>'
                  f'<th style="text-align:right">{t("r.col.total", lang)}</th>')

    # The hour marks are drawn twice: as labels in the axis row, and as gridlines
    # behind every set of bars, so a bar's position can be read off the axis even
    # though other lines sit between them.
    tick_hours = list(range(tmin, tmax + 1, 2))
    gridlines = ''.join(f'<span class="gl" style="left:{(h-tmin)/span*100:.2f}%"></span>'
                        for h in tick_hours)

    def slots_html(v):
        rows = ''
        for key, cls in (('agent_slots', 'agent'), ('user_slots', 'user')):
            segs = ''
            for s in v.get(key, []):
                a, b = s.split('~')
                left = (_hm(a) - tmin) / span * 100
                w = max((_hm(b) - _hm(a)) / span * 100, 0.35)
                segs += f'<span class="tl-seg {cls}" style="left:{left:.2f}%;width:{w:.2f}%" title="{s}"></span>'
            rows += f'<div class="tl-row">{segs}</div>'
        return f'<div class="tl"><div class="gl-layer">{gridlines}</div>{rows}</div>'

    pmax = max((load_of(v) for v in proj.values()), default=1) or 1
    proj_rows = ''
    for p in sorted(proj, key=lambda p: -load_of(proj[p])):
        v = proj[p]
        proj_rows += (f'<tr><th scope="row">{html.escape(pname(p))}</th>'
                      f'<td class="viz">{bar(v["a"], v["u"], pmax)}</td>'
                      f'{hour_cells(v)}'
                      f'<td class="n">{sym}{v["c"]:,.0f}</td></tr>')
    proj_rows += (f'<tr class="total"><th scope="row">{t("r.total", lang)}</th><td class="viz"></td>'
                  f'<td class="n">{f1(TA)}</td><td class="n">{f1(TD)}<sup>*</sup></td>'
                  f'<td class="n">{f1(TU)}</td>'
                  f'<td class="n strong">{f1(TT)}<sup>*</sup></td>'
                  f'<td class="n">{sym}{TC:,.0f}</td></tr>')

    model_rows = ''
    source_order = {'claude': 0, 'codex': 1, 'pi': 2, 'antigravity': 3, 'other': 4}

    def source_rank(m):
        sources = model[m].get('sources')
        if sources:
            return min(source_order.get(s, source_order['other']) for s in sources)
        return source_order.get(_agent_kind(m), source_order['other'])

    for m in sorted(model, key=lambda m: (source_rank(m), -model[m]['cost'], m)):
        v = model[m]
        cost = (f'<span class="warn">{t("r.noprice", lang)}</span>' if v.get('no_price')
                else f'{sym}{v["cost"]:,.0f}')
        model_rows += (f'<tr><td>{_agent_name(m, lang, v.get("sources"))}</td><th scope="row">{html.escape(m)}</th>'
                       f'<td class="n">{int(v["requests"]):,}</td><td class="n">{_fmt_tok(v["input"])}</td>'
                       f'<td class="n">{_fmt_tok(v["output"])}</td>'
                       f'<td class="n">{_fmt_tok(v["cache_write_5m"]+v["cache_write_1h"])}</td>'
                       f'<td class="n">{_fmt_tok(v["cache_read"])}</td><td class="n strong">{cost}</td></tr>')

    wmax = max((load_of(v) for v in weekly.values()), default=1) or 1
    week_rows = ''
    for w in sorted(weekly):
        v = weekly[w]
        week_rows += (f'<tr><th scope="row">{week_span(w, lo, hi)}</th>'
                      f'<td class="viz">{bar(v["a"], v["u"], wmax)}</td>'
                      f'{hour_cells(v)}'
                      f'<td class="n">{sym}{v["c"]:,.0f}</td></tr>')

    # The first and last labels are pinned to the edges instead of being centred
    # on their gridline, otherwise half of each hangs outside the card.
    def tick(h, i):
        pos = (h - tmin) / span * 100
        if i == 0:
            edge = 'left:0;transform:none'
        elif i == len(tick_hours) - 1:
            edge = 'right:0;transform:none'
        else:
            edge = f'left:{pos:.2f}%'
        return f'<span style="{edge}">{h:02d}</span>'

    ticks = ''.join(tick(h, i) for i, h in enumerate(tick_hours))

    day_cards = ''
    for day in sorted(days, reverse=True):
        projs = days[day]
        da = sum(v['agent_hours'] for v in projs.values())
        ddp = day_dedup.get(day, 0)
        du = sum(v['user_hours'] for v in projs.values())
        dt_ = day_total.get(day, 0)
        dc = sum(v['cost_usd'] for v in projs.values())
        body = ''
        for p in sorted(projs, key=lambda p: -(projs[p]['agent_hours'] + projs[p]['user_hours'])):
            v = projs[p]
            models = ' · '.join(
                f"{_agent_name(m, lang, mv.get('sources'))} / {html.escape(m)} "
                f'{int(mv["requests"])}req/out {_fmt_tok(mv["output"])}/'
                + (f'{sym}{mv["cost_usd"]:.0f}' if mv['cost_usd'] is not None
                   else f'<span class="warn">{t("r.noprice", lang)}</span>')
                for m, mv in sorted(v.get('models', {}).items()))
            sm = summaries.get(day, {}).get(p)
            summary_html = ''
            if sm:
                refs = ''.join(
                    f'<a class="ref" href="{html.escape(u)}" target="_blank" rel="noopener">{html.escape(label)}</a>'
                    for label, u in sm.get('refs', []))
                summary_html = (f'<div class="dp-summary">{html.escape(sm["s"])}'
                                + (f'<span class="refs">{refs}</span>' if refs else '') + '</div>')
            # The hand-logged part of the day, one line each. The hours are
            # already inside the user hours above; what is printed here is what
            # that time was, because no transcript records it.
            logged = ''
            for e in v.get('manual_entries', []):
                when = e['slot'] or t('r.logged.floating', lang)
                erefs = ''.join(
                    f'<a class="ref" href="{html.escape(u)}" target="_blank" rel="noopener">{html.escape(label)}</a>'
                    for label, u in e.get('refs', []))
                logged += (f'<div><span class="kind">{t("m.kind." + e["kind"], lang)}</span>'
                           f'<span class="when">{html.escape(when)} · {f1(e["hours"])}h</span>'
                           f'{html.escape(e["note"])}'
                           + (f'<span class="refs">{erefs}</span>' if erefs else '') + '</div>')
            logged_html = f'<div class="dp-logged">{logged}</div>' if logged else ''
            # On a single-project day the project numbers would repeat the day
            # header word for word, so only the name is shown.
            nums = '' if len(projs) == 1 else (
                f'<span class="dp-nums">{t("r.legend.agent", lang)} <b>{f1(v["agent_hours"])}h</b>'
                f' ({t("r.dedup", lang)} '
                f'<b>{f1(v.get("agent_hours_dedup", v["agent_hours"]))}h</b>)'
                f' / {t("r.card.user", lang)} <b>{f1(v["user_hours"])}h</b>'
                f' / {t("r.card.total", lang)} <b>{f1(v.get("total_hours", 0))}h</b>'
                f' / <b>{sym}{v["cost_usd"]:,.0f}</b></span>')
            # The hour scale goes directly above the first set of bars it labels;
            # the gridlines carry it down through the projects below.
            axis = f'<div class="axis">{ticks}</div>' if not body else ''
            body += (f'<div class="day-proj"><div class="dp-head">'
                     f'<span class="dp-name">{html.escape(pname(p))}</span>{nums}</div>'
                     f'{axis}{slots_html(v)}{summary_html}{logged_html}'
                     + (f'<div class="dp-models">{models}</div>' if models else '') + '</div>')
        day_cards += (f'<section class="day"><header><h3>{day} <span class="wd">{wd(day)}</span></h3>'
                      f'<span class="day-sum">{t("r.legend.agent", lang)} {f1(da)}h'
                      f' ({t("r.dedup", lang)} {f1(ddp)}h)'
                      f' · {t("r.card.user", lang)} {f1(du)}h'
                      f' · {t("r.card.total", lang)} {f1(dt_)}h · {sym}{dc:,.0f}</span></header>'
                      f'{body}</section>')

    now = os.environ.get('DEV_HOURS_NOW') or datetime.now().strftime('%Y-%m-%d %H:%M')
    th = cfg.get('thresholds', {})
    meta_bits = [f'{lo} ~ {hi}', t('r.generated', lang, now=now),
                 t('r.pricing_source', lang, src=html.escape(data.get('pricing_source', '')))]
    if cfg.get('client'):
        meta_bits.insert(0, f"{t('r.client', lang)}: {html.escape(cfg['client'])}")

    total_note = t('r.card.total.note', lang)
    footnote = t('r.footnote.dedup', lang)
    if floating:
        footnote += ' ' + t('r.footnote.floating', lang, h=f1(floating))

    return f"""<meta charset="utf-8">
<title>{html.escape(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>{CSS}</style>
<div class="wrap">
<header class="page">
  <h1>{html.escape(title)}</h1>
  <p class="meta">{' · '.join(meta_bits)}</p>
  <div class="legend"><span class="lg-a"><i></i>{t('r.legend.agent', lang)}</span>
  <span class="lg-u"><i></i>{t('r.legend.user', lang)}</span></div>
</header>
<div class="cards">
  <div class="card hero"><div class="k">{t('r.card.total', lang)}</div><div class="v">{f1(TT)}<small> h</small></div>
    <div class="note">{total_note}</div></div>
  <div class="card"><div class="k">{t('r.card.agent_sum', lang)}</div><div class="v">{f1(TA)}<small> h</small></div>
    <div class="note">{t('r.card.agent_sum.note', lang)}</div></div>
  <div class="card"><div class="k">{t('r.card.agent_dedup', lang)}</div><div class="v">{f1(TD)}<small> h</small></div>
    <div class="note">{t('r.card.agent_dedup.note', lang)}</div></div>
  <div class="card"><div class="k">{t('r.card.user', lang)}</div><div class="v">{f1(TU)}<small> h</small></div>
    <div class="note">{t('r.card.user.note', lang)}</div></div>
  <div class="card"><div class="k">{t('r.card.cost', lang)}</div><div class="v">{sym}{TC:,.0f}</div>
    <div class="note">{t('r.card.cost.note', lang)}</div></div>
</div>
<h2>{t('r.h.by_project', lang)}</h2>
<div class="tablebox"><table>
<thead><tr><th>{t('r.col.project', lang)}</th><th>{t('r.col.dist', lang)}</th>
{hour_heads}
<th style="text-align:right">{t('r.col.cost', lang)}</th></tr></thead>
<tbody>{proj_rows}</tbody></table></div>
<p class="footnote">{footnote}</p>
<h2>{t('r.h.by_model', lang)}</h2>
<div class="tablebox"><table>
<thead><tr><th>{t('r.col.agent', lang)}</th><th>{t('r.col.model', lang)}</th>
<th style="text-align:right">{t('r.col.requests', lang)}</th>
<th style="text-align:right">{t('r.col.input', lang)}</th>
<th style="text-align:right">{t('r.col.output', lang)}</th>
<th style="text-align:right">{t('r.col.cache_write', lang)}</th>
<th style="text-align:right">{t('r.col.cache_read', lang)}</th>
<th style="text-align:right">{t('r.col.cost', lang)}</th></tr></thead>
<tbody>{model_rows}</tbody></table></div>
<h2>{t('r.h.by_week', lang)}</h2>
<div class="tablebox"><table>
<thead><tr><th>{t('r.col.week', lang)}</th><th>{t('r.col.dist', lang)}</th>
{hour_heads}
<th style="text-align:right">{t('r.col.cost', lang)}</th></tr></thead>
<tbody>{week_rows}</tbody></table></div>
<h2>{t('r.h.daily', lang, a=tmin, b=tmax)}</h2>
{day_cards}
<footer>{t('r.footer', lang, agent_gap=th.get('agent_gap_max', 600) // 60,
                             user_gap=th.get('user_gap_max', 900) // 60)}</footer>
</div>"""


def write_report(data, summaries, out_path, lang=None):
    page = render(data, summaries, lang)
    with open(out_path, 'w') as f:
        f.write(page)
    return out_path


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    with open(sys.argv[1]) as f:
        data = json.load(f)
    summaries = {}
    if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
        with open(sys.argv[3]) as f:
            summaries = json.load(f)
    out = write_report(data, summaries, sys.argv[2])
    print('wrote', out)


if __name__ == '__main__':
    main()

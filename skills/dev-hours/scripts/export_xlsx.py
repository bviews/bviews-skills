#!/usr/bin/env python3
"""Turn dev_hours.py output into an Excel workbook you can send to a client.

Three sheets:
  Summary  - the headline numbers, then per project, per week and per model.
  Daily    - one row per day: the projects it touched, the hours, the cost, the
             blocks of the day that were occupied, and what each project
             delivered (from summaries.json, if present). One line per day
             rather than per project, because that is how a timesheet is read --
             and because the day's hours are its projects merged, not added:
             two projects worked in the same hour cost one hour.
  Invoice  - hours x an hourly rate you can edit in place; the amounts are live
             formulas, so the client can see how the total is built.

What a client is buying is the time and what it cost, so that is all the
workbook shows: billable hours, cost, and one column of working blocks with the
agent's and the user's merged into it. How those hours split between the agent
and the person driving it is an internal question -- `detail=True`
(`--xlsx-detail`) adds those columns back, along with the token counts behind
the cost.

Usage:
    python3 dev_hours.py --since 2026-08-01 --xlsx hours.xlsx
    python3 export_xlsx.py full.json hours.xlsx [summaries.json]

Requires openpyxl (pip install openpyxl).
"""
import json
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import resolve_lang  # noqa: E402
from i18n import t, week_span, weekday_names  # noqa: E402

try:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:  # pragma: no cover - dependency hint
    sys.exit('openpyxl is required for Excel export: pip install openpyxl')

INK = '1F3A34'
ACCENT = '0F7A68'
HEAD_FILL = PatternFill('solid', fgColor='E4EFEC')
TOTAL_FILL = PatternFill('solid', fgColor='F2F6F5')
THIN = Side(style='thin', color='D5E2DE')
BORDER = Border(bottom=THIN)
H1 = Font(bold=True, size=15, color=INK)
H2 = Font(bold=True, size=11, color=ACCENT)
HEAD = Font(bold=True, size=10, color=INK)
BOLD = Font(bold=True)
MUTED = Font(size=9, color='6B807A')
# One decimal, but a value under half a tick keeps its second one: a few
# minutes of hand-typing is 0.01h and must not print as 0.0.
HOURS_FMT = '0.0#'


def _week_of(day):
    dt = datetime.strptime(day, '%Y-%m-%d')
    return (dt - timedelta(days=dt.weekday())).strftime('%Y-%m-%d')


def _fmt_tok(n):
    if n >= 1e6:
        return f'{n/1e6:.1f}M'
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


def _print_setup(ws):
    """Landscape, scaled to one page wide, header row repeated -- so printing the
    sheet or saving it as PDF gives the client something readable."""
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True


def _table(ws, row, headers, widths=None):
    """Write a header row, return the next row index."""
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=row, column=i, value=h)
        c.font = HEAD
        c.fill = HEAD_FILL
        c.border = BORDER
        c.alignment = Alignment(horizontal='right' if i > 1 else 'left', vertical='center')
    if widths:
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
    return row + 1


def _row(ws, row, values, fmts=None, bold=False, fill=None):
    for i, v in enumerate(values, start=1):
        c = ws.cell(row=row, column=i, value=v)
        if bold:
            c.font = BOLD
        if fill:
            c.fill = fill
        if i > 1:
            c.alignment = Alignment(horizontal='right')
        if fmts and fmts[i - 1]:
            c.number_format = fmts[i - 1]
    return row + 1


def _aggregate(data):
    """Roll the daily payload up per project, per week and per model."""
    days = data['days']
    day_dedup = data.get('day_agent_dedup_hours', {})
    day_total = data.get('day_total_hours', {})
    proj = defaultdict(lambda: {'a': 0.0, 'd': 0.0, 'u': 0.0, 't': 0.0, 'c': 0.0})
    weekly = defaultdict(lambda: {'a': 0.0, 'd': 0.0, 'u': 0.0, 't': 0.0, 'c': 0.0})
    model = defaultdict(lambda: defaultdict(float))
    for day, dd in day_dedup.items():
        weekly[_week_of(day)]['d'] += dd
    for day, dt_ in day_total.items():
        weekly[_week_of(day)]['t'] += dt_
    for day, projs in days.items():
        wk = weekly[_week_of(day)]
        for p, v in projs.items():
            proj[p]['a'] += v['agent_hours']
            proj[p]['d'] += v.get('agent_hours_dedup', v['agent_hours'])
            proj[p]['u'] += v['user_hours']
            proj[p]['t'] += v.get('total_hours', 0.0)
            proj[p]['c'] += v['cost_usd']
            wk['a'] += v['agent_hours']
            wk['u'] += v['user_hours']
            wk['c'] += v['cost_usd']
            for m, mv in v.get('models', {}).items():
                for k in ('requests', 'input', 'output', 'cache_write_5m', 'cache_write_1h', 'cache_read'):
                    model[m][k] += mv[k]
                model[m].setdefault('sources', set()).update(mv.get('sources', []))
                if mv['cost_usd'] is not None:
                    model[m]['cost'] += mv['cost_usd']
                else:
                    model[m]['no_price'] = 1
    return proj, weekly, model


def write_workbook(data, summaries, out_path, lang=None, rate=None, currency_symbol=None,
                   detail=False):
    cfg = data.get('config', {})
    lang = resolve_lang(lang or cfg.get('lang'))
    rate = cfg.get('rate', 0) if rate is None else rate
    sym = currency_symbol or cfg.get('currency_symbol') or '$'
    money = f'"{sym}"#,##0.00'
    money0 = f'"{sym}"#,##0'
    scope = data.get('scope', '')
    title = (cfg.get('report_title') or '').replace('{scope}', scope) or t('r.title', lang, scope=scope)
    days = data['days']
    first, last = (min(days), max(days)) if days else ('', '')
    lo = data.get('since') or first
    hi = data.get('until') or last
    period = f'{lo} ~ {hi}'
    proj, weekly, model = _aggregate(data)
    wd = weekday_names(lang)

    TA = sum(v['a'] for v in proj.values())
    TD = sum(data.get('day_agent_dedup_hours', {}).values())
    TU = sum(v['u'] for v in proj.values())
    TT = data.get('total_hours', sum(data.get('day_total_hours', {}).values()))
    TC = sum(v['c'] for v in proj.values())
    # The part of the user hours that was logged without a time of day, which
    # is the one thing about hand-logged work the workbook still has to say.
    floating = data.get('user_hours_unanchored', 0) or 0

    wb = Workbook()

    # ---------- Summary ----------
    ws = wb.active
    ws.title = t('x.sheet.summary', lang)
    ws.sheet_view.showGridLines = False
    _print_setup(ws)
    ws.column_dimensions['A'].width = 30
    for col in 'BCDEFGH':
        ws.column_dimensions[col].width = 14
    ws.column_dimensions['B'].width = 24
    r = 1
    ws.cell(row=r, column=1, value=title).font = H1
    r += 1
    meta = [(t('r.workspace', lang), scope), (t('r.period', lang), period)]
    if cfg.get('client'):
        meta.insert(0, (t('r.client', lang), cfg['client']))
    meta.append((t('r.generated', lang, now=os.environ.get('DEV_HOURS_NOW') or datetime.now().strftime('%Y-%m-%d %H:%M')), ''))
    for k, v in meta:
        ws.cell(row=r, column=1, value=k).font = MUTED
        ws.cell(row=r, column=2, value=v).font = MUTED
        r += 1
    r += 1

    breakdown = [
        (t('r.card.agent_sum', lang), TA, HOURS_FMT, t('r.card.agent_sum.note', lang)),
        (t('r.card.agent_dedup', lang), TD, HOURS_FMT, t('r.card.agent_dedup.note', lang)),
        (t('r.card.user', lang), TU, HOURS_FMT, t('r.card.user.note', lang)),
    ]
    total_note = t('r.card.total.note', lang)
    headline = [(t('r.card.total', lang), TT, HOURS_FMT, total_note)]
    headline += breakdown if detail else []
    headline.append((t('r.card.cost', lang), TC, money0, t('r.card.cost.note', lang)))
    for label, val, fmt, note in headline:
        ws.cell(row=r, column=1, value=label).font = HEAD
        c = ws.cell(row=r, column=2, value=round(val, 2))
        c.number_format = fmt
        c.font = BOLD if label == headline[0][0] else Font()
        c.alignment = Alignment(horizontal='right')
        ws.cell(row=r, column=3, value=note).font = MUTED
        r += 1
    r += 1

    # Hours and cost are what the client reads; the agent / user split is only
    # there when it was asked for.
    hour_keys = (['a', 'd', 'u'] if detail else []) + ['t']
    hour_heads = ([t('r.col.agent_sum', lang), t('r.col.agent_dedup', lang), t('r.col.user', lang)]
                  if detail else []) + [t('r.col.total', lang)]
    fmts = [None] + [HOURS_FMT] * len(hour_keys) + [money0]

    def totals_row(v):
        return [round(v[k], 2) for k in hour_keys] + [round(v['c'], 2)]

    ws.cell(row=r, column=1, value=t('r.h.by_project', lang)).font = H2
    r += 1
    r = _table(ws, r, [t('r.col.project', lang)] + hour_heads + [t('r.col.cost', lang)])
    for p in sorted(proj, key=lambda p: -proj[p]['t']):
        r = _row(ws, r, [_pname(p, scope, lang)] + totals_row(proj[p]), fmts)
    grand = {'a': TA, 'd': TD, 'u': TU, 't': TT, 'c': TC}
    r = _row(ws, r, [t('r.total', lang)] + totals_row(grand), fmts, bold=True, fill=TOTAL_FILL)
    footnote = t('r.footnote.dedup' if detail else 'r.footnote.total', lang).replace('* ', '')
    if floating:
        footnote += ' ' + t('r.footnote.floating', lang, h=round(floating, 2))
    ws.cell(row=r, column=1, value=footnote).font = MUTED
    r += 2

    ws.cell(row=r, column=1, value=t('r.h.by_week', lang)).font = H2
    r += 1
    r = _table(ws, r, [t('r.col.week', lang)] + hour_heads + [t('r.col.cost', lang)])
    for wk in sorted(weekly):
        r = _row(ws, r, [week_span(wk, lo, hi)] + totals_row(weekly[wk]), fmts)
    r += 1

    ws.cell(row=r, column=1, value=t('r.h.by_model', lang)).font = H2
    r += 1
    tok_heads = ([t('r.col.input', lang), t('r.col.output', lang),
                  t('r.col.cache_write', lang), t('r.col.cache_read', lang)] if detail else [])
    model_heads = ([t('r.col.agent', lang), t('r.col.model', lang), t('r.col.requests', lang)]
                   + tok_heads + [t('r.col.cost', lang)])
    r = _table(ws, r, model_heads)
    ws.cell(row=r - 1, column=2).alignment = Alignment(horizontal='left', vertical='center')
    source_order = {'claude': 0, 'codex': 1, 'pi': 2, 'antigravity': 3, 'other': 4}

    def source_rank(m):
        sources = model[m].get('sources')
        if sources:
            return min(source_order.get(s, source_order['other']) for s in sources)
        return source_order.get(_agent_kind(m), source_order['other'])

    for m in sorted(model, key=lambda m: (source_rank(m), -model[m]['cost'], m)):
        v = model[m]
        cost = t('r.noprice', lang) if v.get('no_price') else round(v['cost'], 2)
        toks = ([_fmt_tok(v['input']), _fmt_tok(v['output']),
                 _fmt_tok(v['cache_write_5m'] + v['cache_write_1h']),
                 _fmt_tok(v['cache_read'])] if detail else [])
        r = _row(ws, r, [_agent_name(m, lang, v.get('sources')), m, int(v['requests'])] + toks + [cost],
                 [None, None, '#,##0'] + [None] * len(toks)
                 + [money0 if not v.get('no_price') else None])
        ws.cell(row=r - 1, column=2).alignment = Alignment(horizontal='left')
    r += 1
    note = ws.cell(row=r, column=1, value=t('r.footer', lang,
                                            agent_gap=cfg.get('thresholds', {}).get('agent_gap_max', 600) // 60,
                                            user_gap=cfg.get('thresholds', {}).get('user_gap_max', 900) // 60)
                   .replace('&gt;', '>'))
    note.font = MUTED
    note.alignment = Alignment(wrap_text=True, vertical='top')
    ws.merge_cells(start_row=r, start_column=1, end_row=r + 4, end_column=len(model_heads))

    # ---------- Daily ----------
    ws = wb.create_sheet(t('x.sheet.daily', lang))
    ws.sheet_view.showGridLines = False
    _print_setup(ws)
    ws.print_title_rows = '1:1'
    # Date / weekday / projects, then the hour columns, then cost, then the
    # working blocks, the delivery notes and their links.
    lead = [t('r.col.date', lang), t('r.col.weekday', lang), t('r.col.project', lang)]
    tail = [t('r.col.slots_work', lang), t('r.col.delivered', lang), t('r.col.refs', lang)]
    headers = lead + hour_heads + [t('r.col.cost', lang)] + tail
    n_hours = len(hour_heads)
    # hours and cost; everything else reads as text
    NUMERIC_COLS = set(range(len(lead) + 1, len(lead) + n_hours + 2))
    WRAP_FROM = 3                                 # the project list on, all wrap
    widths = ([12, 8, 22] + [12, 13, 10, 10][:max(n_hours - 1, 0)] + [12, 13]
              + [34, 66, 18])
    r = _table(ws, 1, headers, widths=widths)
    for col in range(1, len(headers) + 1):
        if col not in NUMERIC_COLS:
            ws.cell(row=1, column=col).alignment = Alignment(horizontal='left', vertical='center')
    dfmts = ([None] * len(lead) + [HOURS_FMT] * n_hours + [money] + [None] * len(tail))
    day_dedup = data.get('day_agent_dedup_hours', {})
    day_total = data.get('day_total_hours', {})
    day_slots = data.get('day_work_slots', {})
    for day in sorted(days):
        weekday = wd[datetime.strptime(day, '%Y-%m-%d').weekday()]
        # busiest project first, so the day reads as what it was mostly about
        ordered = sorted(days[day].items(), key=lambda kv: -kv[1].get('total_hours', 0))
        names = [_pname(p, scope, lang) for p, _ in ordered]
        notes, refs = [], []
        for p, v in ordered:
            sm = (summaries or {}).get(day, {}).get(p) or {}
            text = sm.get('s')
            if not text and v.get('manual_entries'):
                # No delivery note written for this project today, but work was
                # logged by hand: those notes are what the client gets to read,
                # rather than a blank cell next to real hours. A written summary
                # is expected to have folded them in, so it wins when present.
                text = '；'.join(f'{t("m.kind." + e["kind"], lang)}: {e["note"]}'
                                 for e in v['manual_entries'])
                refs.extend(r for e in v['manual_entries'] for r in e.get('refs', []))
            if text:
                # name each note when the day has more than one project, or the
                # bullets run together with nothing to say which is which
                notes.append(f'{_pname(p, scope, lang)}: {text}' if len(ordered) > 1 else text)
            refs.extend(sm.get('refs') or [])
        # The day's own figures, not the sum of its projects: the dedup and
        # billable columns merge across projects, so adding the rows would
        # charge an hour worked on two projects twice.
        total = day_total.get(day, sum(v.get('total_hours', 0) for _, v in ordered))
        hours = ([round(sum(v['agent_hours'] for _, v in ordered), 2),
                  day_dedup.get(day, 0),
                  round(sum(v['user_hours'] for _, v in ordered), 2)]
                 if detail else []) + [total]
        blocks = day_slots.get(day)
        if blocks is None:   # a payload from before the day-level blocks existed
            blocks = sorted({b for _, v in ordered for b in v.get('work_slots', [])})
        r = _row(ws, r, [day, weekday, '、'.join(names)] + hours
                 + [round(sum(v['cost_usd'] for _, v in ordered), 2), ' '.join(blocks),
                    '\n'.join(notes), ' '.join(label for label, _ in refs)], dfmts)
        # keep every cell in the row aligned to the top: the wrapped columns
        # are several lines tall and the numbers would otherwise float down
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=r - 1, column=col)
            cell.alignment = Alignment(wrap_text=col >= WRAP_FROM, vertical='top',
                                       horizontal='right' if col in NUMERIC_COLS else 'left')
        if refs:
            link = ws.cell(row=r - 1, column=len(headers))
            link.hyperlink = refs[0][1]   # the label carries the link
            link.font = Font(color=ACCENT, underline='single')
    ws.freeze_panes = 'A2'
    ws.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{r - 1}'

    # ---------- Invoice ----------
    ws = wb.create_sheet(t('x.sheet.invoice', lang))
    ws.sheet_view.showGridLines = False
    _print_setup(ws)
    ws.column_dimensions['A'].width = 34
    for col in 'BCD':
        ws.column_dimensions[col].width = 16
    ws.cell(row=1, column=1, value=title).font = H1
    ws.cell(row=2, column=1, value=t('r.period', lang)).font = MUTED
    ws.cell(row=2, column=2, value=period).font = MUTED
    ws.cell(row=3, column=1, value=t('x.invoice.basis', lang)).font = MUTED
    ws.cell(row=3, column=2, value=t('x.invoice.basis.total', lang)).font = MUTED
    ws.cell(row=4, column=1, value=f"{t('r.col.rate', lang)} ({cfg.get('currency', 'USD')}/h)").font = HEAD
    rate_cell = ws.cell(row=4, column=2, value=rate or None)
    rate_cell.number_format = money
    rate_cell.font = BOLD
    rate_cell.fill = PatternFill('solid', fgColor='FFF6DF')
    ws.cell(row=5, column=1, value=t('x.invoice.hint', lang)).font = MUTED

    r = _table(ws, 7, [t('x.invoice.line', lang), t('x.invoice.hours', lang),
                       t('r.col.rate', lang), t('r.col.amount', lang)])
    first_row = r
    for p in sorted(proj, key=lambda p: -proj[p]['t']):
        ws.cell(row=r, column=1, value=_pname(p, scope, lang))
        h = ws.cell(row=r, column=2, value=round(proj[p]['t'], 2))
        h.number_format = HOURS_FMT
        rc = ws.cell(row=r, column=3, value='=$B$4')
        rc.number_format = money
        amt = ws.cell(row=r, column=4, value=f'=B{r}*$B$4')
        amt.number_format = money
        r += 1
    ws.cell(row=r, column=1, value=t('r.total', lang)).font = BOLD
    ht = ws.cell(row=r, column=2, value=f'=SUM(B{first_row}:B{r-1})')
    ht.number_format = HOURS_FMT
    ht.font = BOLD
    at = ws.cell(row=r, column=4, value=f'=SUM(D{first_row}:D{r-1})')
    at.number_format = money
    at.font = BOLD
    for col in range(1, 5):
        ws.cell(row=r, column=col).fill = TOTAL_FILL

    wb.save(out_path)
    return out_path


def _pname(p, scope, lang):
    return t('r.root_project', lang, scope=scope) if p == '(root)' else p


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    with open(sys.argv[1]) as f:
        data = json.load(f)
    summaries = {}
    if len(sys.argv) > 3 and os.path.exists(sys.argv[3]):
        with open(sys.argv[3]) as f:
            summaries = json.load(f)
    out = write_workbook(data, summaries, sys.argv[2])
    print('wrote', out)


if __name__ == '__main__':
    main()

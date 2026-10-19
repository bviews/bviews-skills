#!/usr/bin/env python3
"""Build the sample report and workbook in this directory from fabricated data.

The numbers are invented — the point is to show what the deliverables look like
without publishing anyone's real transcripts.

    python3 examples/make_demo.py
"""
import json
import os
import random
import re
import sys
from datetime import date, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(HERE), 'skills', 'dev-hours', 'scripts')
sys.path.insert(0, SCRIPTS)

from export_xlsx import write_workbook  # noqa: E402
from gen_report import write_report  # noqa: E402

PROJECTS = ['storefront', 'billing-api', 'ops-dashboard']
DELIVERIES = {
    'storefront': [
        'Checkout now keeps the cart when a payment is declined.',
        'Product search rewritten; results come back in under 200 ms.',
        'Mobile navigation reworked after the usability findings.',
    ],
    'billing-api': [
        'Invoices can be issued per subscription period.',
        'Fixed the double charge on plan upgrades made in the same billing cycle.',
        'Dunning emails retried on a schedule instead of failing silently.',
    ],
    'ops-dashboard': [
        'Live order queue with per-warehouse filtering.',
        'Alerting wired up for stuck shipments.',
    ],
}
MODELS = ['gpt-5.6-sol', 'claude-sonnet-5']

SLOT_MERGE_GAP = 15   # minutes, matching the default threshold


def merge_slots(*groups):
    """Agent and user blocks merged into the working blocks of the day."""
    def minutes(s):
        h, m = s.split(':')
        return int(h) * 60 + int(m)

    ivs = sorted((minutes(a), minutes(b)) for g in groups for a, b in
                 (re.match(r'(\d\d:\d\d)~(\d\d:\d\d)', s).groups() for s in g))
    out = []
    for s, e in ivs:
        if out and s - out[-1][1] <= SLOT_MERGE_GAP:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return ['%02d:%02d~%02d:%02d' % (s // 60, s % 60, e // 60, e % 60) for s, e in out]


# The Chinese sample is the same data with the client-facing text swapped.
ZH_PROJECTS = {'storefront': '商城前台', 'billing-api': '计费服务', 'ops-dashboard': '运营后台'}
ZH_DELIVERIES = {
    'Checkout now keeps the cart when a payment is declined.': '支付失败后购物车不再被清空，用户可以直接重试。',
    'Product search rewritten; results come back in under 200 ms.': '商品搜索重做，结果 200 毫秒内返回。',
    'Mobile navigation reworked after the usability findings.': '按可用性测试的结论重做了移动端导航。',
    'Invoices can be issued per subscription period.': '发票支持按订阅周期开具。',
    'Fixed the double charge on plan upgrades made in the same billing cycle.':
        '修复同一账期内升级套餐会重复扣款的问题。',
    'Dunning emails retried on a schedule instead of failing silently.':
        '催款邮件改为按计划重试，不再失败了没人知道。',
    'Live order queue with per-warehouse filtering.': '实时订单队列上线，可按仓库筛选。',
    'Alerting wired up for stuck shipments.': '物流卡单接上了告警。',
}


def main():
    # fixed clock so the committed sample files are reproducible
    os.environ.setdefault('DEV_HOURS_NOW', '2026-03-13 18:00')
    rng = random.Random(7)
    start = date(2026, 3, 2)
    days, dedup_day, total_day, summaries = {}, {}, {}, {}
    for i in range(12):
        d = start + timedelta(days=i)
        if d.weekday() >= 5:
            continue
        key = d.isoformat()
        days[key], summaries[key] = {}, {}
        day_dedup = day_total = 0.0
        for p in rng.sample(PROJECTS, rng.choice([1, 1, 2])):
            agent_sum = round(rng.uniform(1.5, 6.5), 2)
            agent_dedup = round(agent_sum * rng.uniform(0.45, 0.8), 2)
            user = round(rng.uniform(0.8, 2.6), 2)
            total = round(min(agent_dedup + user, max(agent_dedup, user) + user * 0.75), 2)
            start_h = 9 + rng.randint(0, 2)
            models = {}
            for m in rng.sample(MODELS, rng.choice([1, 2])):
                models[m] = {
                    'requests': rng.randint(40, 220),
                    'input': rng.randint(200, 900),
                    'output': rng.randint(30_000, 220_000),
                    'cache_write_5m': rng.randint(120_000, 800_000),
                    'cache_write_1h': 0,
                    'cache_read': rng.randint(2_000_000, 24_000_000),
                    'cost_usd': round(rng.uniform(4, 38), 2),
                }
            days[key][p] = {
                'models': models,
                'cost_usd': round(sum(m['cost_usd'] for m in models.values()), 2),
                'agent_hours': agent_sum,
                'agent_hours_dedup': agent_dedup,
                'user_hours': user,
                'total_hours': total,
                'agent_slots': [f'{start_h:02d}:1{rng.randint(0,5)}~{start_h+2:02d}:3{rng.randint(0,5)}',
                                f'{start_h+3:02d}:0{rng.randint(0,5)}~{start_h+5:02d}:2{rng.randint(0,5)}'],
                'user_slots': [f'{start_h:02d}:0{rng.randint(0,5)}~{start_h:02d}:4{rng.randint(0,5)}',
                               f'{start_h+4:02d}:1{rng.randint(0,5)}~{start_h+4:02d}:5{rng.randint(0,5)}'],
            }
            days[key][p]['work_slots'] = merge_slots(days[key][p]['agent_slots'],
                                                     days[key][p]['user_slots'])
            summaries[key][p] = {
                's': rng.choice(DELIVERIES[p]),
                'refs': [[f'#{rng.randint(100, 400)}', 'https://github.com/example/repo/pull/1']],
            }
            day_dedup += agent_dedup
            day_total += total
        dedup_day[key] = round(day_dedup, 2)
        total_day[key] = round(day_total, 2)

    data = {
        'scope': 'Northwind', 'since': start.isoformat(),
        'until': (start + timedelta(days=11)).isoformat(),
        'pricing_source': 'live (latest LiteLLM table)', 'archived_sessions': 0,
        'config': {'lang': 'en', 'currency': 'USD', 'currency_symbol': '$', 'rate': 85,
                   'client': 'Northwind Traders', 'report_title': '', 'timezone': 8,
                   'thresholds': {'agent_gap_max': 600, 'user_gap_max': 900}},
        'day_agent_dedup_hours': dedup_day,
        'day_total_hours': total_day,
        'total_hours': round(sum(total_day.values()), 2),
        'days': days,
    }
    with open(os.path.join(HERE, 'demo.json'), 'w') as f:
        json.dump(data, f, indent=1)
    with open(os.path.join(HERE, 'demo-summaries.json'), 'w') as f:
        json.dump(summaries, f, indent=1, ensure_ascii=False)
    write_report(data, summaries, os.path.join(HERE, 'report.html'))
    write_workbook(data, summaries, os.path.join(HERE, 'hours.xlsx'))

    zh = json.loads(json.dumps(data))
    zh['pricing_source'] = '在线(LiteLLM 最新)'
    zh['config'].update({'lang': 'zh', 'currency': 'CNY', 'currency_symbol': '¥',
                         'rate': 600, 'client': '北风商贸'})
    zh['days'] = {day: {ZH_PROJECTS[p]: v for p, v in projs.items()}
                  for day, projs in zh['days'].items()}
    zh_summaries = {day: {ZH_PROJECTS[p]: {'s': ZH_DELIVERIES[v['s']], 'refs': v['refs']}
                          for p, v in projs.items()}
                    for day, projs in summaries.items()}
    write_report(zh, zh_summaries, os.path.join(HERE, 'report.zh.html'))
    write_workbook(zh, zh_summaries, os.path.join(HERE, 'hours.zh.xlsx'))
    print('wrote demo.json, demo-summaries.json, report[.zh].html, hours[.zh].xlsx')


if __name__ == '__main__':
    main()

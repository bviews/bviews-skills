#!/usr/bin/env python3
"""End-to-end tests over a synthetic transcript tree.

Builds a fake ~/.claude/projects layout with known timestamps, runs the CLI and
checks the numbers it reports. No network: pricing is allowed to fail, which is
why the assertions only cover hours, not cost.

    python3 -m unittest discover -s tests
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, 'skills', 'dev-hours', 'scripts')
CLI = os.path.join(SCRIPTS, 'dev_hours.py')
TZ = timezone(timedelta(hours=8))
DAY = datetime(2026, 3, 2, 9, 0, tzinfo=TZ)  # a Monday


def ts(**kw):
    return (DAY + timedelta(**kw)).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def human(t, text):
    return {'type': 'user', 'timestamp': t, 'promptSource': 'user',
            'message': {'content': text}}


def agent(t, out=100, model='claude-sonnet-5', rid=None):
    return {'type': 'assistant', 'timestamp': t, 'requestId': rid or f'req-{t}',
            'message': {'model': model,
                        'usage': {'input_tokens': 10, 'output_tokens': out,
                                  'cache_read_input_tokens': 1000,
                                  'cache_creation': {'ephemeral_5m_input_tokens': 500}}}}


def write_jsonl(path, events):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w') as f:
        for e in events:
            f.write(json.dumps(e) + '\n')


class DevHoursTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = os.path.join(self.tmp.name, 'AcmeTeam')
        os.makedirs(self.workspace)
        self.projects = os.path.join(self.tmp.name, 'projects')
        self.data = os.path.join(self.tmp.name, 'data')
        self.prefix = re.sub(r'[^A-Za-z0-9]', '-', self.workspace)

    def tearDown(self):
        self.tmp.cleanup()

    def session(self, project, name, events, subagent_of=None):
        base = os.path.join(self.projects, self.prefix + ('-' + project if project else ''))
        path = (os.path.join(base, subagent_of, 'subagents', name)
                if subagent_of else os.path.join(base, name))
        write_jsonl(path, events)

    def run_cli(self, *extra):
        out = subprocess.run(
            [sys.executable, CLI, '--json', '--root', self.projects,
             '--root-dir', self.workspace, '--data-dir', self.data, *extra],
            capture_output=True, text=True, check=True,
            env={**os.environ, 'DEV_HOURS_CONFIG': os.path.join(self.tmp.name, 'none.json'),
                 'DEV_HOURS_NO_PRICING': '1'})
        return json.loads(out.stdout)

    def test_agent_and_user_hours(self):
        # one prompt, then agent events 2 min apart, then a 30 min idle gap
        self.session('api', 'a.jsonl', [
            human(ts(), 'build the thing'),
            agent(ts(minutes=2)),
            agent(ts(minutes=4)),
            agent(ts(minutes=34)),   # gap > 10 min: parked, not counted
        ])
        d = self.run_cli()
        day = d['days']['2026-03-02']['api']
        # 2 min (prompt -> first agent event) + 2 min between agent events
        self.assertAlmostEqual(day['agent_hours'], 4 / 60, places=2)
        # first message of the timeline: away credit of 3 min
        self.assertAlmostEqual(day['user_hours'], 3 / 60, places=2)
        self.assertEqual(d['scope'], 'AcmeTeam')

    def test_parallel_subagents_sum_and_dedup(self):
        # two background subagents covering the same 10 minutes
        for i in (1, 2):
            self.session('api', f'agent-{i}.jsonl', [
                agent(ts(minutes=0), rid=f'r{i}a'),
                agent(ts(minutes=5), rid=f'r{i}b'),
                agent(ts(minutes=10), rid=f'r{i}c'),
            ], subagent_of='sess-1')
        d = self.run_cli()
        day = d['days']['2026-03-02']['api']
        self.assertAlmostEqual(day['agent_hours'], 20 / 60, places=2)        # 10 + 10
        self.assertAlmostEqual(day['agent_hours_dedup'], 10 / 60, places=2)  # same wall clock

    def test_nested_workflow_subagents_are_counted(self):
        self.session('api', os.path.join('workflows', 'wf_x', 'agent-9.jsonl'), [
            agent(ts(minutes=0), rid='n1'),
            agent(ts(minutes=6), rid='n2'),
        ], subagent_of='sess-1')
        d = self.run_cli()
        self.assertAlmostEqual(d['days']['2026-03-02']['api']['agent_hours'], 6 / 60, places=2)

    def test_billable_is_the_union_not_the_sum(self):
        # the human types while the agent works: overlapping time counts once
        self.session('api', 'a.jsonl', [
            human(ts(), 'go'),
            agent(ts(minutes=3)),
            human(ts(minutes=5), 'keep going'),
            agent(ts(minutes=8)),
        ])
        d = self.run_cli()
        day = d['days']['2026-03-02']['api']
        self.assertLessEqual(day['total_hours'], day['agent_hours_dedup'] + day['user_hours'] + 1e-9)
        self.assertGreaterEqual(day['total_hours'], max(day['agent_hours_dedup'], day['user_hours']))

    def test_subagent_prompts_are_not_user_messages(self):
        # a 'user' event inside a subagent transcript is the parent's instruction
        self.session('api', 'agent-1.jsonl', [
            human(ts(), 'task from the parent agent'),
            agent(ts(minutes=2)),
        ], subagent_of='sess-1')
        d = self.run_cli()
        self.assertEqual(d['days']['2026-03-02']['api']['user_hours'], 0)

    def test_retries_are_deduplicated(self):
        self.session('api', 'a.jsonl', [
            human(ts(), 'same message'),
            human(ts(minutes=1), 'same message'),      # retry within 5 min: ignored
            human(ts(minutes=30), 'same message'),     # later: counted again
            agent(ts(minutes=31)),
        ])
        d = self.run_cli()
        self.assertEqual(len(d['days']['2026-03-02']['api']['prompts']), 2)

    def test_range_filter_and_pruned_history(self):
        self.session('api', 'a.jsonl', [human(ts(), 'day one'), agent(ts(minutes=5))])
        self.assertIn('2026-03-02', self.run_cli()['days'])
        self.assertEqual(self.run_cli('--since', '2026-03-03')['days'], {})

        # the transcript is pruned: the cached record keeps counting
        os.remove(os.path.join(self.projects, self.prefix + '-api', 'a.jsonl'))
        d = self.run_cli()
        self.assertIn('2026-03-02', d['days'])
        self.assertEqual(d['archived_sessions'], 1)

        # ...until it is explicitly pruned
        d = self.run_cli('--prune-missing')
        self.assertEqual(d['days'], {})

    def test_language_defaults_to_chinese_and_flags_win(self):
        self.session('api', 'a.jsonl', [human(ts(), 'go'), agent(ts(minutes=2))])
        self.assertEqual(self.run_cli()['config']['lang'], 'zh')
        self.assertEqual(self.run_cli('--lang', 'en')['config']['lang'], 'en')
        cfg = os.path.join(self.tmp.name, 'lang.json')
        with open(cfg, 'w') as f:
            json.dump({'lang': 'en'}, f)
        self.assertEqual(self.run_cli('--config', cfg)['config']['lang'], 'en')
        self.assertEqual(self.run_cli('--config', cfg, '--lang', 'zh')['config']['lang'], 'zh')

    def test_config_thresholds_change_the_result(self):
        self.session('api', 'a.jsonl', [
            human(ts(), 'go'),
            agent(ts(minutes=2)),
            agent(ts(minutes=14)),   # 12 min gap: parked by default, kept at 20 min
        ])
        cfg = os.path.join(self.tmp.name, 'cfg.json')
        with open(cfg, 'w') as f:
            json.dump({'thresholds': {'agent_gap_max': 1200}}, f)
        base = self.run_cli()['days']['2026-03-02']['api']['agent_hours']
        loose = self.run_cli('--config', cfg)['days']['2026-03-02']['api']['agent_hours']
        self.assertAlmostEqual(base, 2 / 60, places=2)
        self.assertAlmostEqual(loose, 14 / 60, places=2)


class ExportTest(unittest.TestCase):
    """The Excel and HTML exporters run over a payload and produce a real file."""

    payload = {
        'scope': 'AcmeTeam', 'since': '2026-03-02', 'until': '2026-03-02',
        'pricing_source': 'test', 'archived_sessions': 0,
        'config': {'lang': 'en', 'currency': 'USD', 'currency_symbol': '$', 'rate': 90,
                   'client': 'Acme Inc.', 'report_title': '', 'timezone': 8,
                   'thresholds': {'agent_gap_max': 600, 'user_gap_max': 900}},
        'day_agent_dedup_hours': {'2026-03-02': 1.0},
        'day_total_hours': {'2026-03-02': 1.5},
        'total_hours': 1.5,
        'days': {'2026-03-02': {'api': {
            'models': {'claude-sonnet-5': {'requests': 3, 'input': 10, 'output': 100,
                                           'cache_write_5m': 5, 'cache_write_1h': 0,
                                           'cache_read': 20, 'cost_usd': 1.23}},
            'cost_usd': 1.23, 'agent_hours': 1.2, 'agent_hours_dedup': 1.0,
            'user_hours': 0.8, 'total_hours': 1.5,
            'agent_slots': ['09:00~10:12'], 'user_slots': ['08:55~09:40'],
        }}},
    }
    summaries = {'2026-03-02': {'api': {'s': 'Shipped the billing endpoint.',
                                        'refs': [['#12', 'https://example.com/pull/12']]}}}

    def test_html(self):
        sys.path.insert(0, SCRIPTS)
        from gen_report import render
        for lang in ('en', 'zh'):
            page = render(self.payload, self.summaries, lang)
            self.assertIn('Shipped the billing endpoint.', page)
            self.assertIn('1.5', page)
            self.assertNotIn('{', page.split('<style>')[0])  # no unformatted placeholders

    def test_xlsx(self):
        sys.path.insert(0, SCRIPTS)
        try:
            from export_xlsx import write_workbook
            from openpyxl import load_workbook
        except SystemExit:
            self.skipTest('openpyxl not installed')
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, 'hours.xlsx')
            write_workbook(self.payload, self.summaries, out)
            wb = load_workbook(out)
            self.assertEqual(wb.sheetnames, ['Summary', 'Daily', 'Invoice'])
            daily = [[c for c in row] for row in wb['Daily'].iter_rows(values_only=True)]
            self.assertEqual(daily[1][0], '2026-03-02')
            self.assertIn('Shipped the billing endpoint.', daily[1])
            invoice = wb['Invoice']
            self.assertEqual(invoice['B4'].value, 90)      # rate cell
            self.assertTrue(str(invoice['D8'].value).startswith('='))  # live formula


if __name__ == '__main__':
    unittest.main()

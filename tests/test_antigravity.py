"""Tests for the Antigravity CLI session source, discovery, pricing and reports."""
import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock
from urllib.parse import quote

from openpyxl import load_workbook

from test_dev_hours import CLI, SCRIPTS, Fixture, ts, write_jsonl

sys.path.insert(0, SCRIPTS)
import dev_hours as dh  # noqa: E402
import export_xlsx  # noqa: E402
import gen_report  # noqa: E402
import projects  # noqa: E402
from sources import antigravity as agy_src  # noqa: E402
from sources.discovery import discover_roots  # noqa: E402


UI_NOTE = (
    '[UI language] System note appended each turn. This is not a user message. '
    'Do not answer it, quote it, or infer intent from it. '
    'The user interface language is 简体中文 (zh-CN). '
    'Only user-facing error reports must use the interface language.\n\n')
TITLE_PROMPT = (
    'Generate a concise title for the user message below.\n'
    '<user_message>fix auth bug</user_message>')


def file_uri(path):
    return 'file://' + quote(os.path.abspath(path), safe='/')


def agy_user(t, request, step=0, extra_tags=''):
    body = f'<USER_REQUEST>\n{request}\n</USER_REQUEST>'
    if extra_tags:
        body += '\n' + extra_tags
    return {
        'step_index': step,
        'source': 'USER_EXPLICIT',
        'type': 'USER_INPUT',
        'status': 'DONE',
        'created_at': t,
        'content': body,
    }


def agy_system(t, content='[Message] sender=parent content=do task', step=0):
    return {
        'step_index': step,
        'source': 'SYSTEM',
        'type': 'SYSTEM_MESSAGE',
        'status': 'DONE',
        'created_at': t,
        'content': (
            'The following is a <SYSTEM_MESSAGE> not actually sent by the user.\n\n'
            f'<SYSTEM_MESSAGE>\n{content}\n</SYSTEM_MESSAGE>'
        ),
    }


def agy_planner(t, step=1, model='gemini-2.5-pro-high', inp=2633, cread=13191,
                out=720, tool_calls=None, **extra):
    ev = {
        'step_index': step,
        'source': 'MODEL',
        'type': 'PLANNER_RESPONSE',
        'status': 'DONE',
        'created_at': t,
        'model': model,
        'input_tokens': inp,
        'cache_read_tokens': cread,
        'output_tokens': out,
    }
    if tool_calls is not None:
        ev['tool_calls'] = tool_calls
    ev.update(extra)
    return ev


def agy_generic(t, step=2, status='DONE', content='tool output'):
    return {
        'step_index': step,
        'source': 'MODEL',
        'type': 'GENERIC',
        'status': status,
        'created_at': t,
        'content': content,
    }


def init_summaries_db(root, rows, wal=True):
    """Create a realistic conversation_summaries.db (optionally in WAL mode)."""
    db_path = os.path.join(root, 'conversation_summaries.db')
    os.makedirs(root, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        if wal:
            conn.execute('PRAGMA journal_mode=WAL')
        conn.execute(
            'CREATE TABLE IF NOT EXISTS conversation_summaries ('
            'conversation_id TEXT PRIMARY KEY, '
            'workspace_uris TEXT, '
            'parent_conversation_id TEXT, '
            'nesting_depth INTEGER, '
            'agent_name TEXT, '
            'app_data_dir TEXT)'
        )
        for row in rows:
            conn.execute(
                'INSERT OR REPLACE INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)',
                (
                    row['cid'],
                    json.dumps([file_uri(w) for w in row.get('workspaces', [])]),
                    row.get('parent', ''),
                    row.get('depth', 0),
                    row.get('agent_name', ''),
                    row.get('app_data_dir', 'antigravity-cli'),
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


class AntigravitySourceTest(Fixture):
    def setUp(self):
        super().setUp()
        self.agy = os.path.join(self.tmp.name, 'antigravity-cli')
        os.makedirs(self.agy, exist_ok=True)
        agy_src.reset_caches()

    def agy_transcript(self, cid, events, filename='transcript_full.jsonl', root=None):
        base = root or self.agy
        path = os.path.join(base, 'brain', cid, '.system_generated', 'logs', filename)
        write_jsonl(path, events)
        return path

    def run_agy_in_process(self, *extra, env_extra=None, disable_pricing=True):
        env = {k: v for k, v in os.environ.items()
               if k not in ('ANTIGRAVITY_HOME', 'ANTIGRAVITY_EXECUTABLE_DATA_DIR',
                            'DEV_HOURS_NO_PRICING')}
        env['DEV_HOURS_CONFIG'] = os.path.join(self.tmp.name, 'none.json')
        if disable_pricing:
            env['DEV_HOURS_NO_PRICING'] = '1'
        if env_extra:
            env.update(env_extra)
        argv = [
            CLI, '--source', 'antigravity',
            '--antigravity-root', self.agy,
            '--root-dir', self.workspace, '--data-dir', self.data, *extra,
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(sys, 'argv', argv), \
                contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            dh.main()
        return stdout.getvalue(), stderr.getvalue()

    def run_agy(self, *extra, env_extra=None):
        env = {k: v for k, v in os.environ.items()
               if k not in ('ANTIGRAVITY_HOME', 'ANTIGRAVITY_EXECUTABLE_DATA_DIR')}
        env.update(DEV_HOURS_CONFIG=os.path.join(self.tmp.name, 'none.json'),
                   DEV_HOURS_NO_PRICING='1')
        if env_extra:
            env.update(env_extra)
        out = subprocess.run(
            [sys.executable, CLI, '--json', '--source', 'antigravity',
             '--antigravity-root', self.agy,
             '--root-dir', self.workspace, '--data-dir', self.data, *extra],
            capture_output=True, text=True, check=True, env=env)
        return json.loads(out.stdout)

    def test_prefers_transcript_full_and_ignores_chunks(self):
        cid = '11111111-1111-1111-1111-111111111111'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        # Full transcript has 1 planner response and intact tool_calls.
        self.agy_transcript(cid, [
            agy_user(ts(), 'implement feature', step=0),
            agy_planner(ts(minutes=2), step=1, inp=2000, cread=10000, out=500),
        ], filename='transcript_full.jsonl')
        # Truncated transcript has different/extra data that must NOT be double-counted.
        self.agy_transcript(cid, [
            agy_user(ts(), 'truncated', step=0),
            agy_planner(ts(minutes=2), step=1, inp=999, cread=999, out=999),
            agy_planner(ts(minutes=4), step=2, inp=999, cread=999, out=999),
        ], filename='transcript.jsonl')
        # Overlapping chunk files must NEVER be scanned.
        chunks_dir = os.path.join(self.agy, 'brain', cid, '.system_generated', 'logs',
                                  'chunks', 'transcript_full')
        write_jsonl(os.path.join(chunks_dir, '00000000.jsonl'), [
            agy_planner(ts(minutes=2), step=1, inp=2000, cread=10000, out=500),
            agy_planner(ts(minutes=6), step=99, inp=5000, cread=5000, out=5000),
        ])

        d = self.run_agy()
        day = d['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['implement feature'])
        self.assertAlmostEqual(day['agent_hours'], 2 / 60, places=2)
        m = day['models']['gemini-2.5-pro-high']
        # input_tokens is NOT reduced by cache_read_tokens.
        self.assertEqual((m['requests'], m['input'], m['cache_read'], m['output'], m['cache_write_5m']),
                         (1, 2000, 10000, 500, 0))
        self.assertEqual(m['sources'], ['antigravity'])

    def test_falls_back_to_transcript_jsonl_and_handles_clipped_user_request(self):
        cid = '22222222-2222-2222-2222-222222222222'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        clipped_user = {
            'step_index': 0,
            'source': 'USER_EXPLICIT',
            'type': 'USER_INPUT',
            'status': 'DONE',
            'created_at': ts(),
            'content': '<USER_REQUEST>\nfix clipped prompt\n<ADDITIONAL_METADATA>\nignored time',
            'truncated_fields': ['content'],
        }
        self.agy_transcript(cid, [
            clipped_user,
            agy_planner(ts(minutes=3), step=1, inp=100, cread=0, out=50),
        ], filename='transcript.jsonl')
        day = self.run_agy()['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['fix clipped prompt'])
        self.assertAlmostEqual(day['agent_hours'], 3 / 60, places=2)

    def test_multiple_sessions_do_not_collide_on_session_key_and_copies_dedup(self):
        cid_a = 'aaaa0000-0000-0000-0000-000000000001'
        cid_b = 'bbbb0000-0000-0000-0000-000000000002'
        init_summaries_db(self.agy, [
            {'cid': cid_a, 'workspaces': [self.workspace]},
            {'cid': cid_b, 'workspaces': [self.workspace]},
        ])
        self.agy_transcript(cid_a, [
            agy_user(ts(), 'task alpha', step=0),
            agy_planner(ts(minutes=2), step=1, inp=100, cread=0, out=10),
        ])
        self.agy_transcript(cid_b, [
            agy_user(ts(hours=1), 'task beta', step=0),
            agy_planner(ts(hours=1, minutes=3), step=1, inp=200, cread=0, out=20),
        ])
        d = self.run_agy()
        day = d['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['task alpha', 'task beta'])
        self.assertAlmostEqual(day['agent_hours'], 5 / 60, places=2)
        self.assertEqual(day['models']['gemini-2.5-pro-high']['requests'], 2)
        self.assertEqual(day['models']['gemini-2.5-pro-high']['input'], 300)

        # Copying the same cid into a second root (even as transcript.jsonl) must count once.
        second = os.path.join(self.tmp.name, 'agy-backup')
        shutil.copytree(self.agy, second)
        full_in_second = os.path.join(
            second, 'brain', cid_a, '.system_generated', 'logs', 'transcript_full.jsonl')
        short_in_second = os.path.join(
            second, 'brain', cid_a, '.system_generated', 'logs', 'transcript.jsonl')
        os.rename(full_in_second, short_in_second)
        d2 = self.run_agy('--antigravity-root', second)
        self.assertEqual(d2['days']['2026-03-02']['(root)']['models'], day['models'])
        self.assertAlmostEqual(d2['days']['2026-03-02']['(root)']['agent_hours'], 5 / 60, places=2)

    def test_user_request_cleaning_strips_metadata_settings_and_host_notes(self):
        cid = '33333333-3333-3333-3333-333333333333'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        extra = (
            '<ADDITIONAL_METADATA>\n'
            'The current local time is: 2026-03-02\n'
            '<SKILL>huge skill body</SKILL>\n'
            '</ADDITIONAL_METADATA>\n'
            '<USER_SETTINGS_CHANGE>\n{"theme":"dark"}\n</USER_SETTINGS_CHANGE>'
        )
        self.agy_transcript(cid, [
            agy_user(ts(), UI_NOTE + '<system-reminder>ignore</system-reminder>修复支付回调',
                     step=0, extra_tags=extra),
            agy_planner(ts(minutes=2), step=1),
        ])
        day = self.run_agy()['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['修复支付回调'])
        # Short prompt should get away credit (3m), not inflated by huge metadata.
        self.assertAlmostEqual(day['user_hours'], 3 / 60, places=2)

    def test_token_usage_non_overlapping_and_step_dedup(self):
        cid = '44444444-4444-4444-4444-444444444444'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        self.agy_transcript(cid, [
            agy_user(ts(), 'go', step=0),
            # Duplicate step_index: later entry wins (same as Claude requestId).
            agy_planner(ts(minutes=1), step=1, inp=100, cread=500, out=50),
            agy_planner(ts(minutes=2), step=1, inp=2633, cread=13191, out=720),
            # Missing step_index falls back to line number.
            {
                'source': 'MODEL', 'type': 'PLANNER_RESPONSE', 'status': 'DONE',
                'created_at': ts(minutes=3), 'model': 'gemini-2.5-pro-high',
                'input_tokens': 1000, 'cache_read_tokens': 20000, 'output_tokens': 300,
            },
            # RUNNING generic event carries no tokens and adds 0 requests.
            agy_generic(ts(minutes=4), step=9, status='RUNNING'),
        ])
        day = self.run_agy()['days']['2026-03-02']['(root)']
        m = day['models']['gemini-2.5-pro-high']
        self.assertEqual(m['requests'], 2)
        self.assertEqual(m['input'], 3633)
        self.assertEqual(m['cache_read'], 33191)
        self.assertEqual(m['output'], 1020)

    def test_db_wal_history_and_tool_calls_subproject_attribution_and_outside_filter(self):
        api = os.path.join(self.workspace, 'api')
        web = os.path.join(self.workspace, 'web')
        outside_repo = os.path.join(self.tmp.name, 'other-repo')
        for r in (api, web, outside_repo):
            os.makedirs(os.path.join(r, '.git'))

        # 1) Pure Q&A session matched solely via conversation_summaries.db (WAL mode).
        cid_qa = '55550000-0000-0000-0000-000000000001'
        db_path = init_summaries_db(self.agy, [
            {'cid': cid_qa, 'workspaces': [api]},
        ], wal=True)
        before_db_stat = os.stat(db_path)
        self.agy_transcript(cid_qa, [
            agy_user(ts(), 'explain api design', step=0),
            agy_planner(ts(minutes=2), step=1),
        ])

        # 2) Session matched via history.jsonl (not in DB) that works in web via edit_file,
        #    then wanders into outside_repo via write_file (dropped by default).
        cid_hist = '55550000-0000-0000-0000-000000000002'
        write_jsonl(os.path.join(self.agy, 'history.jsonl'), [
            {'display': 'fix web', 'timestamp': 1700000000000,
             'workspace': self.workspace, 'conversationId': cid_hist},
        ])
        self.agy_transcript(cid_hist, [
            agy_user(ts(hours=1), 'update web view', step=0),
            agy_planner(ts(hours=1, minutes=2), step=1, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(web, 'index.ts')}},
            ]),
            agy_generic(ts(hours=1, minutes=3), step=2),
            agy_planner(ts(hours=1, minutes=5), step=3, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(outside_repo, 'note.md')}},
            ]),
            agy_generic(ts(hours=1, minutes=7), step=4),
        ])

        # 3) No DB / no history fallback via run_command cd and invoke_subagent Workspace.
        cid_cmd = '55550000-0000-0000-0000-000000000003'
        self.agy_transcript(cid_cmd, [
            agy_user(ts(hours=2), 'run tests in api', step=0),
            agy_planner(ts(hours=2, minutes=2), step=1, tool_calls=[
                {'name': 'run_command', 'args': {'CommandLine': f'cd "{api}" && pytest'}},
            ]),
            agy_planner(ts(hours=2, minutes=4), step=2, tool_calls=[
                {'name': 'invoke_subagent', 'args': {'Workspace': web, 'Role': 'qa'}},
            ]),
        ])

        # 4) Read-only session from another workspace: read_file & git -C must NOT import it.
        cid_ro = '55550000-0000-0000-0000-000000000004'
        self.agy_transcript(cid_ro, [
            agy_user(ts(hours=3), 'peek at api', step=0),
            agy_planner(ts(hours=3, minutes=2), step=1, tool_calls=[
                {'name': 'read_file', 'args': {'Path': os.path.join(api, 'main.py')}},
                {'name': 'run_command', 'args': {'CommandLine': f'git -C "{api}" status'}},
            ]),
        ])

        d = self.run_agy()
        # DB file must not be modified by read-only scanning.
        self.assertEqual(os.stat(db_path).st_mtime, before_db_stat.st_mtime)
        day = d['days']['2026-03-02']
        self.assertEqual(set(day), {'api', 'web'})
        # api: cid_qa (2m) + cid_cmd first half (2m) = 4m
        self.assertAlmostEqual(day['api']['agent_hours'], 4 / 60, places=2)
        # web: cid_hist web portion (3m) + cid_cmd second half (2m) = 5m
        self.assertAlmostEqual(day['web']['agent_hours'], 5 / 60, places=2)
        # Outside repo stretch (4m = minutes 3->5->7) dropped from web and tracked in outside_hours.
        self.assertAlmostEqual(d['outside_hours'], 4 / 60, places=2)

        # --keep-outside-work keeps the outside stretch instead of dropping it.
        d_keep = self.run_agy('--keep-outside-work', '--no-cache')
        self.assertEqual(d_keep['outside_hours'], 0)
        self.assertAlmostEqual(d_keep['days']['2026-03-02']['web']['agent_hours'], 9 / 60, places=2)

    def test_corrupt_db_degrades_gracefully_to_tool_call_fallback(self):
        api = os.path.join(self.workspace, 'api')
        os.makedirs(os.path.join(api, '.git'))
        db_path = os.path.join(self.agy, 'conversation_summaries.db')
        with open(db_path, 'wb') as f:
            f.write(b'not a valid sqlite database')
        cid = '66666666-6666-6666-6666-666666666666'
        tpath = self.agy_transcript(cid, [
            agy_user(ts(), 'edit api', step=0),
            agy_planner(ts(minutes=2), step=1, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(api, 'app.py')}},
            ]),
        ])
        stdout, stderr = self.run_agy_in_process('--json')
        day = json.loads(stdout)['days']['2026-03-02']
        self.assertIn('api', day)
        self.assertAlmostEqual(day['api']['agent_hours'], 2 / 60, places=2)
        self.assertIn(db_path, stderr)
        # Degraded corrupt-DB metadata must not pollute events-cache.json.
        cache_path = os.path.join(self.data, os.path.basename(self.workspace), 'events-cache.json')
        if os.path.exists(cache_path):
            with open(cache_path) as f:
                self.assertNotIn(tpath, json.load(f))

    def test_antigravity_state_dirs_are_transient_not_outside(self):
        # A git checkout inside an Antigravity brain/scratch directory must not
        # pull hours out of the workspace as OUTSIDE.
        agy_repo = os.path.join(self.agy, 'brain', 'artifact-cid', 'scratch', 'gist')
        os.makedirs(os.path.join(agy_repo, '.git'))
        cid = '77777777-7777-7777-7777-777777777777'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        self.agy_transcript(cid, [
            agy_user(ts(), 'write artifact', step=0),
            agy_planner(ts(minutes=2), step=1, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(agy_repo, 'plan.md')}},
            ]),
            agy_generic(ts(minutes=4), step=2),
        ])
        d = self.run_agy(env_extra={'ANTIGRAVITY_HOME': self.agy})
        self.assertEqual(d['outside_hours'], 0)
        self.assertAlmostEqual(d['days']['2026-03-02']['(root)']['agent_hours'], 4 / 60, places=2)
        # Default Antigravity CLI and IDE state dirs are always transient.
        self.assertIn(os.path.realpath(os.path.expanduser('~/.gemini/antigravity-cli')),
                      projects.TRANSIENT_DIRS)
        self.assertIn(os.path.realpath(os.path.expanduser('~/.gemini/antigravity')),
                      projects.TRANSIENT_DIRS)

    def test_subagents_system_messages_and_background_prompts(self):
        # 1) Main session with SYSTEM_MESSAGE wakeup/callback interleaved.
        cid_main = '88880000-0000-0000-0000-000000000001'
        # 2) Subagent flagged by DB (parent_conversation_id / nesting_depth / agent_name).
        cid_sub_db = '88880000-0000-0000-0000-000000000002'
        # 3) Subagent without DB row (SYSTEM_MESSAGE only, no USER_INPUT).
        cid_sub_jsonl = '88880000-0000-0000-0000-000000000003'
        # 4) Background title-generation session.
        cid_bg = '88880000-0000-0000-0000-000000000004'

        init_summaries_db(self.agy, [
            {'cid': cid_main, 'workspaces': [self.workspace]},
            {'cid': cid_sub_db, 'workspaces': [self.workspace],
             'parent': cid_main, 'depth': 1, 'agent_name': 'dev'},
            {'cid': cid_bg, 'workspaces': [self.workspace]},
        ])

        # Main: 00:00 user -> 00:02 planner -> 00:04 SYSTEM_MESSAGE -> 00:06 planner (6m agent, 1 prompt)
        self.agy_transcript(cid_main, [
            agy_user(ts(), 'kick off work', step=0),
            agy_planner(ts(minutes=2), step=1),
            agy_system(ts(minutes=4), '[Message] sender=subagent content=done', step=2),
            agy_planner(ts(minutes=6), step=3),
        ])
        # DB subagent overlaps 00:02..00:06 (4m agent, 0 user even if USER_INPUT appears)
        self.agy_transcript(cid_sub_db, [
            agy_system(ts(minutes=2), 'delegated task', step=0),
            agy_user(ts(minutes=3), 'should not count for subagent', step=1),
            agy_planner(ts(minutes=6), step=2),
        ])
        # Pure JSONL subagent (no DB row; matched via tool_calls) 00:02..00:06 (4m agent, 0 user)
        self.agy_transcript(cid_sub_jsonl, [
            agy_system(ts(minutes=2), 'worker task', step=0),
            agy_planner(ts(minutes=6), step=1, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(self.workspace, 'w.py')}},
            ]),
        ])
        # Background prompt session 01:00..01:03 (excluded by default)
        self.agy_transcript(cid_bg, [
            agy_user(ts(hours=1), TITLE_PROMPT, step=0),
            agy_planner(ts(hours=1, minutes=3), step=1),
        ])

        d = self.run_agy()
        day = d['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['kick off work'])
        # User hours: only the single human prompt (3m away credit).
        self.assertAlmostEqual(day['user_hours'], 3 / 60, places=2)
        # Agent sum = 6 + 4 + 4 = 14m; agent dedup = 00:00..00:06 = 6m.
        self.assertAlmostEqual(day['agent_hours'], 14 / 60, places=2)
        self.assertAlmostEqual(day['agent_hours_dedup'], 6 / 60, places=2)
        self.assertEqual(sum(s['excluded_background'] for s in d['sources']), 1)

        # --include-background includes the 3m background session with 0 user hours.
        d_bg = self.run_agy('--include-background')
        day_bg = d_bg['days']['2026-03-02']['(root)']
        self.assertAlmostEqual(day_bg['agent_hours'], 17 / 60, places=2)
        self.assertAlmostEqual(day_bg['user_hours'], 3 / 60, places=2)
        self.assertEqual(day_bg['prompts'], ['kick off work'])

    def test_cache_archive_preservation_and_move_dedup(self):
        cid = '99999999-9999-9999-9999-999999999999'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        tpath = self.agy_transcript(cid, [
            agy_user(ts(), 'keep history', step=0),
            agy_planner(ts(minutes=4), step=1, inp=500, cread=1000, out=200),
        ])
        before = self.run_agy()['days']

        # Prune the transcript from disk: cached record must survive.
        os.remove(tpath)
        preserved = self.run_agy()
        self.assertEqual(preserved['days'], before)
        self.assertEqual(preserved['archived_sessions'], 1)

        # Moving the same conversation to a new root must not double-count with the old cache entry.
        moved_root = os.path.join(self.tmp.name, 'agy-moved')
        init_summaries_db(moved_root, [{'cid': cid, 'workspaces': [self.workspace]}])
        self.agy_transcript(cid, [
            agy_user(ts(), 'keep history', step=0),
            agy_planner(ts(minutes=4), step=1, inp=500, cread=1000, out=200),
        ], root=moved_root)
        moved = self.run_agy('--antigravity-root', moved_root)
        self.assertEqual(moved['days'], before)
        self.assertEqual(moved['archived_sessions'], 0)

    def test_multi_workspace_with_outside_first_preserves_hours_and_tokens(self):
        api = os.path.join(self.workspace, 'api')
        web = os.path.join(self.workspace, 'web')
        outside_repo = os.path.join(self.tmp.name, 'external-repo')
        for r in (api, web, outside_repo):
            os.makedirs(os.path.join(r, '.git'))

        # 1) Pure Q&A session whose workspaces[0] is an external git repo.
        cid_qa = 'aaaa1111-0000-0000-0000-000000000001'
        # 2) Tool-using session whose workspaces[0] is an external git repo.
        cid_tool = 'aaaa1111-0000-0000-0000-000000000002'
        # 3) Symlink alias pointing to the same api repo collapses to 1 unique workspace.
        api_link = os.path.join(self.tmp.name, 'api-link')
        os.symlink(api, api_link)
        cid_alias = 'aaaa1111-0000-0000-0000-000000000003'

        init_summaries_db(self.agy, [
            {'cid': cid_qa, 'workspaces': [outside_repo, api]},
            {'cid': cid_tool, 'workspaces': [outside_repo, api]},
            {'cid': cid_alias, 'workspaces': [api_link, api]},
        ])
        self.agy_transcript(cid_qa, [
            agy_user(ts(), 'explain api routing', step=0),
            agy_planner(ts(minutes=3), step=1, inp=1200, cread=4000, out=300),
        ])
        self.agy_transcript(cid_tool, [
            agy_user(ts(hours=1), 'update api and web', step=0),
            agy_planner(ts(hours=1, minutes=2), step=1, inp=800, cread=2000, out=150, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(api, 'routes.py')}},
            ]),
            agy_planner(ts(hours=1, minutes=4), step=2, inp=500, cread=1000, out=100, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(web, 'view.ts')}},
            ]),
        ])
        t_alias = self.agy_transcript(cid_alias, [
            agy_user(ts(hours=2), 'check alias', step=0),
            agy_planner(ts(hours=2, minutes=1), step=1, inp=100, cread=0, out=50),
        ])

        # Symlink alias dedups to 1 workspace, so parse() records it as session_cwd.
        parsed_alias = agy_src.parse(t_alias)
        self.assertEqual(len(parsed_alias['dirs']), 1)
        self.assertEqual(os.path.realpath(parsed_alias['dirs'][0]), os.path.realpath(api))

        d = self.run_agy()
        self.assertEqual(d['outside_hours'], 0)
        day = d['days']['2026-03-02']
        self.assertEqual(set(day), {'api', 'web'})
        # api: cid_qa (3m) + cid_tool api stretch (2m) + cid_alias (1m) = 6m
        self.assertAlmostEqual(day['api']['agent_hours'], 6 / 60, places=2)
        self.assertEqual(day['api']['models']['gemini-2.5-pro-high']['input'], 1200 + 800 + 100)
        self.assertEqual(day['api']['models']['gemini-2.5-pro-high']['cache_read'], 4000 + 2000)
        self.assertIn('explain api routing', day['api']['prompts'])
        # web: cid_tool web stretch (2m)
        self.assertAlmostEqual(day['web']['agent_hours'], 2 / 60, places=2)
        self.assertEqual(day['web']['models']['gemini-2.5-pro-high']['input'], 500)

    def test_sqlite_readonly_uri_construction_posix_special_chars_and_windows(self):
        # POSIX path containing spaces and URI-reserved characters (#, ?, %).
        special_root = os.path.join(self.tmp.name, 'agy dir #1?q=100%')
        cid = 'bbbb1111-0000-0000-0000-000000000001'
        db_path = init_summaries_db(special_root, [{'cid': cid, 'workspaces': [self.workspace]}])
        uris = agy_src._sqlite_readonly_uris(db_path)
        self.assertTrue(uris[0].startswith('file:///'))
        self.assertTrue(uris[0].endswith('?mode=ro'))
        self.assertTrue(uris[1].endswith('?mode=ro&immutable=1'))
        meta, ok = agy_src._query_summaries_db(db_path)
        self.assertTrue(ok)
        self.assertEqual(meta[cid]['workspaces'], [self.workspace])

        # Windows drive path must keep C:/ intact (never C%3A%5C).
        win_path = PureWindowsPath(r'C:\Users\Alice Smith\.gemini\antigravity-cli\conversation_summaries.db')
        win_uris = agy_src._sqlite_readonly_uris(win_path)
        self.assertEqual(
            win_uris[0],
            'file:///C:/Users/Alice%20Smith/.gemini/antigravity-cli/conversation_summaries.db?mode=ro',
        )
        self.assertEqual(
            win_uris[1],
            'file:///C:/Users/Alice%20Smith/.gemini/antigravity-cli/conversation_summaries.db?mode=ro&immutable=1',
        )

    def test_uri_to_path_malformed_non_local_and_pathlib_db_path(self):
        self.assertIsNone(agy_src._uri_to_path('file://[bad/path'))
        self.assertIsNone(agy_src._uri_to_path('file://remote-host/repo'))
        self.assertIsNone(agy_src._uri_to_path('file://192.168.1.10/share'))
        local_uri = 'file://localhost' + quote(os.path.abspath(self.workspace), safe='/')
        self.assertEqual(agy_src._uri_to_path(local_uri), os.path.abspath(self.workspace))
        self.assertEqual(
            agy_src._uri_to_path(local_uri.replace('localhost', 'LOCALHOST', 1)),
            os.path.abspath(self.workspace),
        )

        # Malformed and remote URIs in conversation_summaries.db are ignored safely without
        # breaking the rest of the DB, and Path inputs work for both ?mode=ro and -wal checks.
        cid = 'bbbb2222-0000-0000-0000-000000000001'
        db_path = init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}], wal=True)
        conn = sqlite3.connect(db_path)
        try:
            conn.execute('PRAGMA wal_autocheckpoint=0')
            conn.execute(
                'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                (json.dumps(['file://[bad/path', 'file://remote-host/repo', local_uri]), cid),
            )
            conn.commit()
            db_path_obj = Path(db_path)
            self.assertIsNotNone(agy_src._stat_sig(db_path_obj, include_wal=True))
            meta, ok = agy_src._query_summaries_db(db_path_obj)
            self.assertTrue(ok)
            self.assertEqual(meta[cid]['workspaces'], [os.path.abspath(self.workspace)])

            # Also exercise the immutable=1 + `-wal` branch with a Path object (no TypeError).
            real_connect = sqlite3.connect

            def locked_ro(target, *args, **kwargs):
                if isinstance(target, str) and target.endswith('?mode=ro'):
                    raise sqlite3.OperationalError('database is locked')
                return real_connect(target, *args, **kwargs)

            err_buf = io.StringIO()
            with mock.patch.object(agy_src.sqlite3, 'connect', side_effect=locked_ro), \
                    contextlib.redirect_stderr(err_buf):
                fallback_meta, fallback_ok = agy_src._query_summaries_db(db_path_obj)
            self.assertFalse(fallback_ok)
            self.assertIn(cid, fallback_meta)
            self.assertIn(db_path, err_buf.getvalue())
        finally:
            conn.close()

    def test_db_transient_lock_not_cached_and_events_cache_invalidates_on_db_update(self):
        api = os.path.join(self.workspace, 'api')
        os.makedirs(os.path.join(api, '.git'))

        # 1) Real _query_summaries_db lock fallback to immutable=1 with a non-empty -wal:
        #    returns (meta, False), warns once to stderr, avoids retry storms within one run,
        #    never writes degraded metadata to events-cache.json, and recovers on a new run.
        cid_lock1 = 'cccc1111-0000-0000-0000-000000000001'
        cid_lock2 = 'cccc1111-0000-0000-0000-000000000002'
        db_path = init_summaries_db(self.agy, [
            {'cid': cid_lock1, 'workspaces': [self.workspace]},
            {'cid': cid_lock2, 'workspaces': [self.workspace]},
        ], wal=True)
        t_lock1 = self.agy_transcript(cid_lock1, [
            agy_user(ts(), 'locked session one', step=0),
            agy_planner(ts(minutes=2), step=1),
        ])
        t_lock2 = self.agy_transcript(cid_lock2, [
            agy_user(ts(hours=1), 'locked session two', step=0),
            agy_planner(ts(hours=1, minutes=2), step=1),
        ])
        cache_path = os.path.join(self.data, os.path.basename(self.workspace), 'events-cache.json')

        # Keep an open connection with an uncheckpointed WAL update so -wal is genuinely non-empty.
        writer = sqlite3.connect(db_path)
        try:
            writer.execute('PRAGMA wal_autocheckpoint=0')
            writer.execute(
                'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                (json.dumps([file_uri(api)]), cid_lock1),
            )
            writer.commit()
            self.assertGreater(os.path.getsize(f'{db_path}-wal'), 0)

            real_connect = sqlite3.connect
            ro_attempts = []

            def locked_ro_connect(target, *args, **kwargs):
                if isinstance(target, str) and target.endswith('?mode=ro'):
                    ro_attempts.append(target)
                    raise sqlite3.OperationalError('database is locked')
                return real_connect(target, *args, **kwargs)

            # Direct _query_summaries_db call verifies immutable fallback + deduped stderr warning.
            err_direct = io.StringIO()
            with mock.patch.object(agy_src.sqlite3, 'connect', side_effect=locked_ro_connect), \
                    contextlib.redirect_stderr(err_direct):
                meta1, ok1 = agy_src._query_summaries_db(db_path)
                meta2, ok2 = agy_src._query_summaries_db(db_path)
            self.assertFalse(ok1)
            self.assertFalse(ok2)
            self.assertEqual(meta1[cid_lock1]['workspaces'], [self.workspace])
            self.assertEqual(meta2[cid_lock1]['workspaces'], [self.workspace])
            warn_lines = [ln for ln in err_direct.getvalue().splitlines() if ln.strip()]
            self.assertEqual(len(warn_lines), 1)
            self.assertIn(db_path, warn_lines[0])
            self.assertIn('database is locked', warn_lines[0])
            self.assertIn('-wal', warn_lines[0])

            # Full in-process dev_hours.main() run while locked:
            # - queries SQLite once (no 3N retry storm across multiple sessions)
            # - emits warning to stderr
            # - skips writing degraded metadata to events-cache.json
            ro_attempts.clear()
            with mock.patch.object(agy_src.sqlite3, 'connect', side_effect=locked_ro_connect):
                locked_out, locked_err = self.run_agy_in_process('--json')
            self.assertEqual(len(ro_attempts), 1)
            self.assertIn(db_path, locked_err)
            self.assertIn('-wal', locked_err)
            locked_day = json.loads(locked_out)['days']['2026-03-02']
            self.assertEqual(set(locked_day), {'(root)'})
            self.assertFalse(os.path.exists(cache_path))

            # Once the lock clears, the next run resets caches, reads the live WAL update,
            # and persists valid metadata to events-cache.json.
            unlocked_out, unlocked_err = self.run_agy_in_process('--json')
            self.assertEqual(unlocked_err, '')
            unlocked_day = json.loads(unlocked_out)['days']['2026-03-02']
            self.assertEqual(set(unlocked_day), {'(root)', 'api'})
            self.assertEqual(unlocked_day['api']['prompts'], ['locked session one'])
            self.assertTrue(os.path.exists(cache_path))
            with open(cache_path) as f:
                cached = json.load(f)
            self.assertIn(t_lock1, cached)
            self.assertIn(t_lock2, cached)
            self.assertEqual(cached[t_lock1]['meta_sig'], [False, [api]])
        finally:
            writer.close()

        # Clean up part-1 transcripts before part-2 WAL invalidation test.
        shutil.rmtree(os.path.join(self.agy, 'brain'))
        os.remove(cache_path)
        agy_src.reset_caches()

        # 2) WAL updates without touching transcript invalidate both _DB_CACHE and events-cache.json.
        cid_ws = 'cccc1111-0000-0000-0000-000000000003'
        cid_sub = 'cccc1111-0000-0000-0000-000000000004'
        init_summaries_db(self.agy, [
            {'cid': cid_ws, 'workspaces': [self.workspace]},
            {'cid': cid_sub, 'workspaces': [self.workspace]},
        ], wal=True)
        self.agy_transcript(cid_ws, [
            agy_user(ts(), 'workspace moves later', step=0),
            agy_planner(ts(minutes=2), step=1),
        ])
        self.agy_transcript(cid_sub, [
            agy_user(ts(hours=1), 'marked subagent later', step=0),
            agy_planner(ts(hours=1, minutes=2), step=1),
        ])

        # First run populates events-cache.json with initial DB metadata.
        first = self.run_agy()['days']['2026-03-02']
        self.assertEqual(set(first), {'(root)'})
        self.assertEqual(first['(root)']['prompts'], ['workspace moves later', 'marked subagent later'])

        # Update DB in WAL mode (transcripts are untouched):
        # - cid_ws workspace changes from root to api
        # - cid_sub is marked as a subagent
        conn = sqlite3.connect(db_path)
        try:
            conn.execute('PRAGMA wal_autocheckpoint=0')
            conn.execute(
                'UPDATE conversation_summaries SET workspace_uris=? WHERE conversation_id=?',
                (json.dumps([file_uri(api)]), cid_ws),
            )
            conn.execute(
                'UPDATE conversation_summaries SET parent_conversation_id=?, nesting_depth=1 '
                'WHERE conversation_id=?',
                (cid_ws, cid_sub),
            )
            conn.commit()
        finally:
            conn.close()

        # Process-level _load_db_meta sees the WAL change immediately.
        refreshed = agy_src._load_db_meta(self.agy)
        self.assertEqual(refreshed[cid_ws]['workspaces'], [api])
        self.assertTrue(refreshed[cid_sub]['is_subagent'])

        # Second CLI run (with cache enabled!) must auto-invalidate and reparse.
        second = self.run_agy()['days']['2026-03-02']
        self.assertEqual(set(second), {'(root)', 'api'})
        self.assertEqual(second['api']['prompts'], ['workspace moves later'])
        self.assertAlmostEqual(second['api']['agent_hours'], 2 / 60, places=2)
        # cid_sub is now a subagent: keeps agent hours, drops user prompt/hours.
        self.assertEqual(second['(root)']['prompts'], [])
        self.assertEqual(second['(root)']['user_hours'], 0)
        self.assertAlmostEqual(second['(root)']['agent_hours'], 2 / 60, places=2)

    def test_iter_sessions_jsonl_subagent_fallback_without_db(self):
        # No conversation_summaries.db at all.
        cid_sub = 'dddd1111-0000-0000-0000-000000000001'
        cid_main = 'dddd1111-0000-0000-0000-000000000002'
        cid_empty = 'dddd1111-0000-0000-0000-000000000003'
        t_sub = self.agy_transcript(cid_sub, [
            agy_system(ts(), 'delegated worker task', step=0),
            agy_planner(ts(minutes=2), step=1, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(self.workspace, 'sub.py')}},
            ]),
        ])
        t_main = self.agy_transcript(cid_main, [
            agy_user(ts(hours=1), 'normal user prompt', step=0),
            agy_planner(ts(hours=1, minutes=2), step=1, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(self.workspace, 'main.py')}},
            ]),
        ])
        t_empty = self.agy_transcript(cid_empty, [])

        prefix = agy_src.claude.prefix_for(self.workspace)
        found = {path: (proj, is_sub)
                 for path, proj, is_sub in agy_src.iter_sessions(self.agy, self.workspace, prefix)}
        self.assertEqual(found[t_sub], ('(root)', True))
        self.assertEqual(found[t_main], ('(root)', False))
        self.assertNotIn(t_empty, found)
        self.assertFalse(agy_src._is_jsonl_subagent(t_empty))

    def test_mixed_system_message_and_background_prompt_boundaries(self):
        # 1) Session starting with SYSTEM_MESSAGE that later receives a USER_INPUT is NOT a subagent.
        cid_sys_then_user = 'eeee1111-0000-0000-0000-000000000001'
        t_sys_user = self.agy_transcript(cid_sys_then_user, [
            agy_system(ts(), 'startup context', step=0),
            agy_planner(ts(minutes=1), step=1),
            agy_user(ts(minutes=2), 'real user follow-up', step=2),
            agy_planner(ts(minutes=4), step=3, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(self.workspace, 'u.py')}},
            ]),
        ])
        self.assertFalse(agy_src._is_jsonl_subagent(t_sys_user))
        prefix = agy_src.claude.prefix_for(self.workspace)
        found = {path: (proj, is_sub)
                 for path, proj, is_sub in agy_src.iter_sessions(self.agy, self.workspace, prefix)}
        self.assertEqual(found[t_sys_user], ('(root)', False))

        # 2) Session containing both a background prompt and a real human USER_INPUT:
        #    background must stay False and only the human prompt is kept.
        cid_mixed_bg = 'eeee1111-0000-0000-0000-000000000002'
        t_mixed_bg = self.agy_transcript(cid_mixed_bg, [
            agy_user(ts(hours=1), TITLE_PROMPT, step=0),
            agy_planner(ts(hours=1, minutes=1), step=1),
            agy_user(ts(hours=1, minutes=2), 'fix real bug', step=2),
            agy_planner(ts(hours=1, minutes=4), step=3),
        ])
        parsed = agy_src.parse(t_mixed_bg)
        self.assertFalse(parsed['background'])
        human_texts = [ev[2] for ev in parsed['events'] if ev[1]]
        self.assertEqual(human_texts, ['fix real bug'])

    def test_e2e_cli_pricing_cache_write_effort_suffix_and_no_price(self):
        cid = 'ffff1111-0000-0000-0000-000000000001'
        init_summaries_db(self.agy, [{'cid': cid, 'workspaces': [self.workspace]}])
        # gpt-5.4 BUILTIN_PRICES: in=2.5e-6, out=1.5e-5, cread=2.5e-7, c5m=in*1.25=3.125e-6
        # Cost = 1e6*2.5e-6 ($2.50) + 1e5*1.5e-5 ($1.50) + 4e6*2.5e-7 ($1.00) + 8e5*3.125e-6 ($2.50) = $7.50
        self.agy_transcript(cid, [
            agy_user(ts(), 'run priced and unpriced models', step=0),
            agy_planner(
                ts(minutes=2), step=1, model='gpt-5.4-high',
                inp=1_000_000, out=100_000, cread=4_000_000,
                cache_write_tokens=800_000,
            ),
            agy_planner(
                ts(minutes=4), step=2, model='gemini-4-neon-high',
                inp=5000, out=500, cread=10000,
            ),
        ])
        missing_cache = os.path.join(self.tmp.name, 'no-pricing-cache.json')
        with mock.patch.object(dh.urllib.request, 'urlopen', side_effect=OSError('offline')), \
                mock.patch.object(dh, 'PRICING_CACHE', missing_cache):
            json_out, _ = self.run_agy_in_process('--json', disable_pricing=False)
            console_out, _ = self.run_agy_in_process('--lang', 'en', disable_pricing=False)

        payload = json.loads(json_out)
        day = payload['days']['2026-03-02']['(root)']
        m_gpt = day['models']['gpt-5.4-high']
        self.assertEqual(m_gpt['cache_write_5m'], 800_000)
        self.assertEqual(m_gpt['cost_usd'], 7.5)
        m_unk = day['models']['gemini-4-neon-high']
        self.assertIsNone(m_unk['cost_usd'])
        self.assertEqual(day['cost_usd'], 7.5)

        self.assertIn('gpt-5.4-high', console_out)
        self.assertIn('$7.50', console_out)
        self.assertIn('gemini-4-neon-high', console_out)
        self.assertIn('[NO PRICE!]', console_out)

    def test_external_linked_worktree_discovery_and_attribution(self):
        def init_repo(repo):
            subprocess.run(['git', 'init', '-q', repo], check=True)
            subprocess.run(['git', '-C', repo, '-c', 'user.name=Test',
                            '-c', 'user.email=test@example.com', 'commit',
                            '--allow-empty', '-qm', 'initial'], check=True)

        def add_wt(repo, wt, branch):
            os.makedirs(os.path.dirname(wt), exist_ok=True)
            subprocess.run(['git', '-C', repo, 'worktree', 'add', '-qb', branch, wt],
                           check=True, capture_output=True)

        # 1) Single-repo root + external sibling linked worktree + unrelated external repo/worktree.
        main_repo = os.path.join(self.tmp.name, 'bviews-skills')
        sibling_wt = os.path.join(self.tmp.name, 'bviews-skills-wt-issue1')
        wt_scripts = os.path.join(sibling_wt, 'skills', 'dev-hours', 'scripts')
        other_repo = os.path.join(self.tmp.name, 'other-repo')
        other_wt = os.path.join(self.tmp.name, 'other-repo-wt-1')
        init_repo(main_repo)
        add_wt(main_repo, sibling_wt, 'feat/issue-1')
        os.makedirs(wt_scripts, exist_ok=True)
        init_repo(other_repo)
        add_wt(other_repo, other_wt, 'other-feat')

        # Session opened directly in the sibling linked worktree (via DB workspace_uris).
        cid_db_wt = 'abcd1111-0000-0000-0000-000000000001'
        # Session with no DB/history row discovered via tool calls targeting the sibling worktree.
        cid_tool_wt = 'abcd1111-0000-0000-0000-000000000002'
        # Session opened in main_repo that edits files in sibling_wt (the dogfood bug).
        cid_main_edits_wt = 'abcd1111-0000-0000-0000-000000000003'
        # Unrelated external repo's linked worktree must NEVER be discovered.
        cid_other_wt = 'abcd1111-0000-0000-0000-000000000004'

        init_summaries_db(self.agy, [
            {'cid': cid_db_wt, 'workspaces': [sibling_wt]},
            {'cid': cid_main_edits_wt, 'workspaces': [main_repo]},
            {'cid': cid_other_wt, 'workspaces': [other_wt]},
        ])
        t_db_wt = self.agy_transcript(cid_db_wt, [
            agy_user(ts(), 'work directly in sibling worktree', step=0),
            agy_planner(ts(minutes=2), step=1, inp=1000, cread=0, out=100, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(wt_scripts, 'projects.py')}},
            ]),
        ])
        t_tool_wt = self.agy_transcript(cid_tool_wt, [
            agy_user(ts(hours=1), 'fallback discovery in sibling worktree', step=0),
            agy_planner(ts(hours=1, minutes=3), step=1, inp=2000, cread=0, out=200, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(wt_scripts, 'helper.py')}},
            ]),
        ])
        t_main_edits_wt = self.agy_transcript(cid_main_edits_wt, [
            agy_user(ts(hours=2), 'main session editing sibling worktree', step=0),
            agy_planner(ts(hours=2, minutes=4), step=1, inp=3000, cread=0, out=300, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(wt_scripts, 'projects.py')}},
            ]),
        ])
        t_other_wt = self.agy_transcript(cid_other_wt, [
            agy_user(ts(hours=3), 'unrelated project work', step=0),
            agy_planner(ts(hours=3, minutes=5), step=1, inp=9999, cread=0, out=999, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(other_wt, 'app.py')}},
            ]),
        ])

        prefix = agy_src.claude.prefix_for(main_repo)
        found = {path: (proj, is_sub)
                 for path, proj, is_sub in agy_src.iter_sessions(self.agy, main_repo, prefix)}
        self.assertEqual(found, {
            t_db_wt: ('(root)', False),
            t_tool_wt: ('(root)', False),
            t_main_edits_wt: ('(root)', False),
        })
        self.assertNotIn(t_other_wt, found)

        # Full CLI run against main_repo keeps all 3 sessions under (root) with 0 outside_hours.
        env = {k: v for k, v in os.environ.items()
               if k not in ('ANTIGRAVITY_HOME', 'ANTIGRAVITY_EXECUTABLE_DATA_DIR')}
        env.update(DEV_HOURS_CONFIG=os.path.join(self.tmp.name, 'none.json'),
                   DEV_HOURS_NO_PRICING='1')
        out = subprocess.run(
            [sys.executable, CLI, '--json', '--source', 'antigravity',
             '--antigravity-root', self.agy,
             '--root-dir', main_repo, '--data-dir', self.data],
            capture_output=True, text=True, check=True, env=env)
        res = json.loads(out.stdout)
        self.assertEqual(res['outside_hours'], 0)
        day = res['days']['2026-03-02']
        self.assertEqual(list(day), ['(root)'])
        self.assertAlmostEqual(day['(root)']['agent_hours'], 9 / 60, places=2)
        m = day['(root)']['models']['gemini-2.5-pro-high']
        self.assertEqual((m['requests'], m['input'], m['output']), (3, 6000, 600))

        # 2) Multi-repo workspace + external linked worktree of a sub-repository.
        alpha = os.path.join(self.workspace, 'alpha')
        alpha_wt = os.path.join(self.tmp.name, 'elsewhere', 'alpha-wt')
        init_repo(alpha)
        add_wt(alpha, alpha_wt, 'feat-alpha')
        cid_alpha_wt = 'abcd2222-0000-0000-0000-000000000001'
        agy_multi = os.path.join(self.tmp.name, 'antigravity-multi')
        init_summaries_db(agy_multi, [
            {'cid': cid_alpha_wt, 'workspaces': [alpha_wt]},
            {'cid': cid_other_wt, 'workspaces': [other_wt]},
        ])
        t_alpha_wt = self.agy_transcript(cid_alpha_wt, [
            agy_user(ts(), 'ship alpha in external worktree', step=0),
            agy_planner(ts(minutes=3), step=1, inp=1500, cread=0, out=150, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(alpha_wt, 'api.py')}},
            ]),
        ], root=agy_multi)
        self.agy_transcript(cid_other_wt, [
            agy_user(ts(hours=1), 'unrelated work', step=0),
            agy_planner(ts(hours=1, minutes=5), step=1, inp=9999, cread=0, out=999),
        ], root=agy_multi)

        agy_src.reset_caches()
        ws_prefix = agy_src.claude.prefix_for(self.workspace)
        found_multi = {path: proj
                       for path, proj, _ in agy_src.iter_sessions(agy_multi, self.workspace, ws_prefix)}
        self.assertEqual(found_multi, {t_alpha_wt: 'alpha'})

        out_multi = subprocess.run(
            [sys.executable, CLI, '--json', '--source', 'antigravity',
             '--antigravity-root', agy_multi,
             '--root-dir', self.workspace, '--data-dir', self.data],
            capture_output=True, text=True, check=True, env=env)
        res_multi = json.loads(out_multi.stdout)
        self.assertEqual(res_multi['outside_hours'], 0)
        day_multi = res_multi['days']['2026-03-02']
        self.assertEqual(list(day_multi), ['alpha'])
        self.assertAlmostEqual(day_multi['alpha']['agent_hours'], 3 / 60, places=2)
        self.assertEqual(day_multi['alpha']['models']['gemini-2.5-pro-high']['input'], 1500)

    def test_no_db_arbitrary_named_external_worktree_and_cross_drive_relpath(self):
        def init_repo(repo):
            subprocess.run(['git', 'init', '-q', repo], check=True)
            subprocess.run(['git', '-C', repo, '-c', 'user.name=Test',
                            '-c', 'user.email=test@example.com', 'commit',
                            '--allow-empty', '-qm', 'initial'], check=True)

        def add_wt(repo, wt, branch):
            os.makedirs(os.path.dirname(wt), exist_ok=True)
            subprocess.run(['git', '-C', repo, 'worktree', 'add', '-qb', branch, wt],
                           check=True, capture_output=True)

        # 1) Single-repo root + arbitrarily named external worktree (no substring overlap) with NO DB/history.
        main_repo = os.path.join(self.tmp.name, 'main-repo')
        wt_arbitrary = os.path.join(self.tmp.name, 'wt-arbitrary')
        other_repo = os.path.join(self.tmp.name, 'unrelated-repo')
        other_wt = os.path.join(self.tmp.name, 'wt-unrelated')
        init_repo(main_repo)
        add_wt(main_repo, wt_arbitrary, 'feat/arbitrary')
        init_repo(other_repo)
        add_wt(other_repo, other_wt, 'feat/other')
        wt_sub = os.path.join(wt_arbitrary, 'pkg')
        os.makedirs(wt_sub, exist_ok=True)

        self.assertEqual(
            [os.path.realpath(p) for p in projects.linked_worktree_dirs(main_repo)],
            [os.path.realpath(wt_arbitrary)],
        )

        agy_nodb = os.path.join(self.tmp.name, 'agy-nodb')
        t_arb = self.agy_transcript('ef010000-0000-0000-0000-000000000001', [
            agy_user(ts(), 'edit arbitrary external worktree without DB', step=0),
            agy_planner(ts(minutes=2), step=1, inp=1200, cread=0, out=120, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(wt_sub, 'mod.py')}},
            ]),
        ], root=agy_nodb)
        t_other = self.agy_transcript('ef010000-0000-0000-0000-000000000002', [
            agy_user(ts(hours=1), 'edit unrelated worktree', step=0),
            agy_planner(ts(hours=1, minutes=2), step=1, inp=9999, cread=0, out=999, tool_calls=[
                {'name': 'edit_file', 'args': {'Path': os.path.join(other_wt, 'x.py')}},
            ]),
        ], root=agy_nodb)

        prefix = agy_src.claude.prefix_for(main_repo)
        found = {path: proj for path, proj, _ in agy_src.iter_sessions(agy_nodb, main_repo, prefix)}
        self.assertEqual(found, {t_arb: '(root)'})
        self.assertNotIn(t_other, found)

        # 2) Multi-repo workspace + arbitrarily named external sub-repo worktree with NO DB/history.
        alpha = os.path.join(self.workspace, 'alpha')
        custom_wt = os.path.join(self.tmp.name, 'elsewhere', 'custom-wt')
        init_repo(alpha)
        add_wt(alpha, custom_wt, 'feat/custom')
        self.assertEqual(
            [os.path.realpath(p) for p in projects.linked_worktree_dirs(self.workspace)],
            [os.path.realpath(custom_wt)],
        )

        agy_multi_nodb = os.path.join(self.tmp.name, 'agy-multi-nodb')
        t_custom = self.agy_transcript('ef020000-0000-0000-0000-000000000001', [
            agy_user(ts(), 'work in custom external subrepo worktree', step=0),
            agy_planner(ts(minutes=3), step=1, inp=1800, cread=0, out=180, tool_calls=[
                {'name': 'write_file', 'args': {'Path': os.path.join(custom_wt, 'svc.py')}},
            ]),
        ], root=agy_multi_nodb)
        ws_prefix = agy_src.claude.prefix_for(self.workspace)
        found_multi = {path: proj
                       for path, proj, _ in agy_src.iter_sessions(agy_multi_nodb, self.workspace, ws_prefix)}
        self.assertEqual(found_multi, {t_custom: 'alpha'})

        # 3) Windows cross-drive os.path.relpath ValueError in _project_for must not raise:
        #    - when only the worktree path is on another drive, owner lookup still matches (root);
        #    - when both path and owner are on another drive, returns None safely.
        real_relpath = os.path.relpath
        wt_arb_real = os.path.realpath(wt_arbitrary)

        def cross_drive_for_wt(path, start=os.curdir):
            if os.path.realpath(path) == wt_arb_real:
                raise ValueError("path is on mount 'D:', start on mount 'C:'")
            return real_relpath(path, start)

        with mock.patch('os.path.relpath', side_effect=cross_drive_for_wt):
            self.assertEqual(agy_src._project_for(wt_arbitrary, main_repo, prefix, {}), '(root)')

        with mock.patch('os.path.relpath',
                        side_effect=ValueError("path is on mount 'D:', start on mount 'C:'")):
            self.assertIsNone(agy_src._project_for(other_wt, main_repo, prefix, {}))


class AntigravityDiscoveryTest(Fixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.tmp.name) / 'home'
        self.env = {k: v for k, v in os.environ.items() if k not in (
            'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'PI_CODING_AGENT_DIR',
            'ANTIGRAVITY_HOME', 'ANTIGRAVITY_EXECUTABLE_DATA_DIR', 'XDT_USER_DATA_DIR')}
        self.env.update(HOME=str(self.home),
                        USERPROFILE=str(self.home),
                        DEV_HOURS_NO_PRICING='1',
                        DEV_HOURS_CONFIG=str(self.home / 'none.json'))

    def _seed_agy(self, root, cid, offset_hours=0):
        init_summaries_db(str(root), [{'cid': cid, 'workspaces': [self.workspace]}])
        path = Path(root) / 'brain' / cid / '.system_generated' / 'logs' / 'transcript_full.jsonl'
        write_jsonl(str(path), [
            agy_user(ts(hours=offset_hours), f'task-{cid}', step=0),
            agy_planner(ts(hours=offset_hours, minutes=2), step=1),
        ])

    def _run(self, *args):
        out = subprocess.run(
            [sys.executable, CLI, '--json', '--no-cindy',
             '--root-dir', self.workspace, '--data-dir', self.data, *args],
            env=self.env, capture_output=True, text=True, check=True)
        return json.loads(out.stdout)

    def test_auto_discovers_default_and_env_roots_and_cli_override(self):
        default_root = self.home / '.gemini' / 'antigravity-cli'
        env_home = Path(self.tmp.name) / 'env-home'
        env_exec = Path(self.tmp.name) / 'env-exec'
        explicit = Path(self.tmp.name) / 'explicit-agy'

        self._seed_agy(default_root, 'cid-default', 0)
        self._seed_agy(env_home, 'cid-env-home', 1)
        self._seed_agy(env_exec, 'cid-env-exec', 2)
        self._seed_agy(explicit, 'cid-explicit', 3)

        # Default discovery via --source auto finds ~/.gemini/antigravity-cli.
        res = self._run()
        self.assertEqual([s['source'] for s in res['sources']], ['antigravity'])
        self.assertAlmostEqual(res['days']['2026-03-02']['(root)']['agent_hours'], 2 / 60, places=2)

        # Both ANTIGRAVITY_HOME and ANTIGRAVITY_EXECUTABLE_DATA_DIR are added.
        self.env['ANTIGRAVITY_HOME'] = str(env_home)
        self.env['ANTIGRAVITY_EXECUTABLE_DATA_DIR'] = str(env_exec)
        res_env = self._run('--source', 'antigravity')
        self.assertEqual(sum(s['sessions'] for s in res_env['sources']), 3)
        self.assertAlmostEqual(res_env['days']['2026-03-02']['(root)']['agent_hours'], 6 / 60, places=2)

        # Explicit --antigravity-root replaces discovery and supports repetition.
        res_override = self._run('--source', 'antigravity', '--no-cache',
                                 '--antigravity-root', str(explicit),
                                 '--antigravity-root', str(env_home))
        self.assertEqual(sum(s['sessions'] for s in res_override['sources']), 2)
        self.assertAlmostEqual(res_override['days']['2026-03-02']['(root)']['agent_hours'], 4 / 60, places=2)

    def test_discover_roots_unit(self):
        default_root = self.home / '.gemini' / 'antigravity-cli'
        custom = Path(self.tmp.name) / 'custom-agy'
        default_root.mkdir(parents=True)
        custom.mkdir(parents=True)
        env = {
            'HOME': str(self.home),
            'USERPROFILE': str(self.home),
            'ANTIGRAVITY_EXECUTABLE_DATA_DIR': str(custom),
        }
        with mock.patch.dict(os.environ, env, clear=True):
            roots = discover_roots(include_cindy=False)
            self.assertEqual(
                roots['antigravity'],
                [os.path.abspath(str(default_root)), os.path.abspath(str(custom))],
            )
            overridden = discover_roots(overrides={'antigravity': [str(custom)]}, include_cindy=False)
            self.assertEqual(overridden['antigravity'], [os.path.abspath(str(custom))])


class AntigravityPricingAndReportTest(unittest.TestCase):
    def test_gemini_prefixes_effort_suffix_fallback_and_unpriced_internal_models(self):
        p_pro = {'input_cost_per_token': 1.25e-6, 'output_cost_per_token': 1e-5,
                 'cache_read_input_token_cost': 3.125e-7}
        p_flash = {'input_cost_per_token': 1.5e-7, 'output_cost_per_token': 6e-7}
        p_vertex = {'input_cost_per_token': 2e-6, 'output_cost_per_token': 8e-6}
        pricing = {
            'gemini/gemini-2.5-pro': p_pro,
            'google/gemini-2.5-flash': p_flash,
            'vertex_ai/gemini-2.0-pro': p_vertex,
        }

        # Direct prefix lookup.
        self.assertEqual(dh.resolve_price(pricing, 'gemini-2.5-pro'), p_pro)
        self.assertEqual(dh.resolve_price(pricing, 'gemini-2.5-flash'), p_flash)
        self.assertEqual(dh.resolve_price(pricing, 'gemini-2.0-pro'), p_vertex)

        # Effort suffix fallback to real priced base models.
        for suffix in ('-high', '-medium', '-low', '-minimal', '-xhigh'):
            self.assertEqual(dh.resolve_price(pricing, 'gemini-2.5-pro' + suffix), p_pro, suffix)
        self.assertEqual(dh.resolve_price(pricing, 'gemini/gemini-2.5-pro-high'), p_pro)
        self.assertEqual(dh.resolve_price(pricing, 'gemini/gemini-2.5-flash-low'), p_flash)

        # Stripping an effort suffix must NOT fall back to substring guessing, and
        # unlisted internal / preview codenames must strictly stay unpriced (None -> [NO PRICE!]).
        for unknown in ('gemini-2.5-high', 'gemini-high', 'pro-high',
                        'gemini-4-neon-high', 'gemini-4-hydrogen-tiered-high',
                        'gemini-4-neon', 'high'):
            self.assertIsNone(dh.resolve_price(pricing, unknown), unknown)

    def test_html_and_xlsx_antigravity_label_sorting_and_legacy_compat(self):
        payload = {
            'scope': 'Demo',
            'since': '2026-03-02',
            'until': '2026-03-02',
            'pricing_source': 'test',
            'config': {'lang': 'en', 'currency': 'USD', 'currency_symbol': '$',
                       'rate': 100, 'client': '', 'report_title': '', 'timezone': 8,
                       'thresholds': {'agent_gap_max': 600, 'user_gap_max': 900}},
            'day_agent_dedup_hours': {'2026-03-02': 1.0},
            'day_total_hours': {'2026-03-02': 1.0},
            'total_hours': 1.0,
            'days': {
                '2026-03-02': {
                    '(root)': {
                        'agent_hours': 1.0,
                        'agent_hours_dedup': 1.0,
                        'user_hours': 0.5,
                        'total_hours': 1.0,
                        'cost_usd': 15.0,
                        'agent_slots': ['09:00~10:00'],
                        'user_slots': ['09:00~09:30'],
                        'work_slots': ['09:00~10:00'],
                        'models': {
                            'gemini-4-neon-high': {
                                'requests': 3, 'input': 1000, 'output': 200,
                                'cache_write_5m': 0, 'cache_write_1h': 0, 'cache_read': 5000,
                                'cost_usd': None, 'sources': ['antigravity'],
                            },
                            'grok-4.7': {
                                'requests': 2, 'input': 500, 'output': 100,
                                'cache_write_5m': 0, 'cache_write_1h': 0, 'cache_read': 0,
                                'cost_usd': 4.0, 'sources': ['pi'],
                            },
                            'gpt-5.4': {
                                'requests': 2, 'input': 500, 'output': 100,
                                'cache_write_5m': 0, 'cache_write_1h': 0, 'cache_read': 0,
                                'cost_usd': 5.0, 'sources': ['codex'],
                            },
                            'claude-sonnet-5': {
                                'requests': 2, 'input': 500, 'output': 100,
                                'cache_write_5m': 0, 'cache_write_1h': 0, 'cache_read': 0,
                                'cost_usd': 6.0, 'sources': ['claude'],
                            },
                        },
                    }
                }
            },
        }

        html_out = gen_report.render(payload, {}, lang='en')
        self.assertIn('<td>Antigravity</td><th scope="row">gemini-4-neon-high</th>', html_out)
        self.assertIn('no price', html_out)
        # Verify ordering: Claude Code -> Codex -> Pi -> Antigravity.
        idx_claude = html_out.index('<td>Claude Code</td><th scope="row">claude-sonnet-5</th>')
        idx_codex = html_out.index('<td>Codex</td><th scope="row">gpt-5.4</th>')
        idx_pi = html_out.index('<td>Pi</td><th scope="row">grok-4.7</th>')
        idx_agy = html_out.index('<td>Antigravity</td><th scope="row">gemini-4-neon-high</th>')
        self.assertTrue(idx_claude < idx_codex < idx_pi < idx_agy)

        # Chinese HTML also renders Antigravity + 无定价.
        html_zh = gen_report.render(payload, {}, lang='zh')
        self.assertIn('<td>Antigravity</td><th scope="row">gemini-4-neon-high</th>', html_zh)
        self.assertIn('无定价', html_zh)

        # Excel Summary sheet shows Antigravity in the same order.
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            xlsx_path = os.path.join(td, 'out.xlsx')
            export_xlsx.write_workbook(payload, {}, xlsx_path, lang='en')
            wb = load_workbook(xlsx_path)
            ws = wb['Summary']
            rows = list(ws.iter_rows(values_only=True))
            agent_col = [r[0] for r in rows if r[1] in (
                'claude-sonnet-5', 'gpt-5.4', 'grok-4.7', 'gemini-4-neon-high')]
            self.assertEqual(agent_col, ['Claude Code', 'Codex', 'Pi', 'Antigravity'])

        # Legacy payload without `sources` stays backward-compatible.
        legacy = json.loads(json.dumps(payload))
        for mv in legacy['days']['2026-03-02']['(root)']['models'].values():
            mv.pop('sources', None)
        legacy_html = gen_report.render(legacy, {}, lang='en')
        self.assertIn('<td>Claude Code</td><th scope="row">claude-sonnet-5</th>', legacy_html)
        self.assertIn('<td>Codex</td><th scope="row">gpt-5.4</th>', legacy_html)


if __name__ == '__main__':
    unittest.main()

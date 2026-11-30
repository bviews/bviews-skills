"""Cindy/standalone discovery and accounting against isolated session histories."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest import mock

from test_dev_hours import (Fixture, CLI, SCRIPTS, human, agent, tool, ts,
                            cx, cx_meta, cx_turn, cx_user, cx_tokens, write_jsonl)

sys.path.insert(0, SCRIPTS)
from sources.discovery import discover_roots, cindy_dirs


UI_NOTE = (
    '[UI language] System note appended each turn. This is not a user message. '
    'Do not answer it, quote it, or infer intent from it. '
    'The user interface language is 简体中文 (zh-CN). '
    'Only user-facing error reports must use the interface language.\n\n')
TITLE = ('Generate a concise title for the user message below.\n'
         'Write the title in Simplified Chinese.\n<user_message>fix the API</user_message>')


def pi_session(t, cwd, sid='pi-main'):
    return {'type': 'session', 'version': 3, 'id': sid, 'timestamp': t, 'cwd': cwd}


def pi_message(t, role, text='', **extra):
    return {'type': 'message', 'id': f'{role}-{t}', 'timestamp': t,
            'message': {'role': role, 'content': [{'type': 'text', 'text': text}], **extra}}


def pi_agent(t, **extra):
    return pi_message(t, 'assistant', model='grok-4.7', responseId=f'response-{t}',
                      usage={'input': 100, 'output': 20, 'cacheRead': 30,
                             'cacheWrite': 40, 'reasoning': 10, 'totalTokens': 190}, **extra)


class CindyHistoryTest(Fixture):
    def pi_path(self, child=False):
        root = Path(self.tmp.name) / 'pi-agent-home'
        return root / ('runtime/pi-subagent-runs/parent/run/sessions/child.jsonl'
                       if child else 'sessions/pi-main.jsonl')

    def run_pi(self, *args):
        return self.run_cli('--pi-root', str(self.pi_path().parents[1]), '--source', 'pi', *args)

    def test_language_note_is_removed_but_the_request_survives(self):
        api = os.path.join(self.workspace, 'api')
        self.rollout('rollout-cindy.jsonl', [
            cx_meta(ts(), api), cx_turn(ts(), api),
            cx_user(ts(), UI_NOTE + '修复登录'), cx_tokens(ts(minutes=2), 1110)])
        self.session('api', 'claude.jsonl', [
            human(ts(hours=1), UI_NOTE + '补充文档'), agent(ts(hours=1, minutes=2))])
        write_jsonl(str(self.pi_path()), [pi_session(ts(hours=2), api),
            pi_message(ts(hours=2), 'user', UI_NOTE + '检查设置'), pi_agent(ts(hours=2, minutes=2))])
        day = self.run_cli('--pi-root', str(self.pi_path().parents[1]))['days']['2026-03-02']['api']
        self.assertEqual(day['prompts'], ['修复登录', '补充文档', '检查设置'])
        self.assertAlmostEqual(day['user_hours'], 9 / 60, places=2)

    def test_completed_user_item_and_response_copy_count_once(self):
        self.rollout('rollout-completed.jsonl', [cx_meta(ts(), self.workspace),
            cx_user(ts(), UI_NOTE + '修复登录'),
            cx(ts(seconds=1), 'event_msg', {'type': 'item_completed',
                'item': {'type': 'UserMessage', 'content': [{'type': 'text', 'text': UI_NOTE + '修复登录'}]}}),
            cx_tokens(ts(minutes=2), 1110)])
        day = self.run_cli()['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['修复登录'])
        self.assertAlmostEqual(day['user_hours'], 3 / 60, places=2)

    def test_auxiliary_sessions_are_excluded_and_can_be_included_without_user_time(self):
        meta = cx_meta(ts(), self.workspace)
        self.rollout('rollout-title.jsonl', [meta, cx_user(ts(), TITLE), cx_tokens(ts(minutes=2), 1110)])
        guardian = cx_meta(ts(hours=1), self.workspace)
        guardian['payload']['source'] = {'subagent': {'other': 'guardian'}}
        self.rollout('rollout-guardian.jsonl', [guardian, cx_tokens(ts(hours=1, minutes=4), 1110)])
        self.assertEqual(self.run_cli()['days'], {})
        d = self.run_cli('--include-background')
        day = d['days']['2026-03-02']['(root)']
        self.assertAlmostEqual(day['agent_hours'], 6 / 60, places=2)
        self.assertEqual(day['user_hours'], 0)
        self.assertEqual(day['prompts'], [])
        # The cache retains the classification when the option is toggled.
        again = self.run_cli()
        self.assertEqual(again['days'], {})
        self.assertEqual(sum(s['excluded_background'] for s in again['sources']), 2)

    def test_subagent_inherited_instructions_are_not_human_typing(self):
        meta = cx_meta(ts(minutes=5), self.workspace)
        meta['payload'].update(timestamp=ts(minutes=5), parent_thread_id='parent',
                               source={'subagent': {'thread_spawn': {'parent_thread_id': 'parent'}}})
        self.rollout('rollout-child.jsonl', [meta,
            cx_user(ts(), UI_NOTE + 'inherited parent prompt'),
            cx_user(ts(minutes=5), 'parent agent task'), cx_tokens(ts(minutes=7), 1110)])
        day = self.run_cli()['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], [])
        self.assertEqual(day['user_hours'], 0)
        self.assertAlmostEqual(day['agent_hours'], 2 / 60, places=2)

    def test_runtime_workspace_roots_find_a_cindy_session(self):
        meta = cx_meta(ts(), os.path.join(self.tmp.name, 'dialogue'))
        meta['payload']['runtime_workspace_roots'] = [self.workspace]
        self.rollout('rollout-runtime.jsonl', [meta, cx_tokens(ts(minutes=2), 1110)])
        self.assertIn('(root)', self.run_cli()['days']['2026-03-02'])

    def test_a_dialogue_session_is_found_by_commands_in_the_project(self):
        target = os.path.join(self.workspace, 'api service')
        os.makedirs(os.path.join(target, '.git'))
        self.rollout('rollout-dialogue.jsonl', [
            cx_meta(ts(), os.path.join(self.tmp.name, 'dialogue')),
            cx_user(ts(), 'fix the service'),
            cx(ts(minutes=1), 'response_item', {'type': 'custom_tool_call',
               'input': 'await tools.exec_command({cmd:"make",workdir:' + json.dumps(target) + '})'}),
            cx_tokens(ts(minutes=3), 1110)])
        day = self.run_cli()['days']['2026-03-02']
        self.assertEqual(list(day), ['api-service'])
        self.assertAlmostEqual(day['api-service']['agent_hours'], 3 / 60, places=2)

    def test_reading_another_repository_does_not_import_its_session(self):
        self.rollout('rollout-read.jsonl', [cx_meta(ts(), os.path.join(self.tmp.name, 'other')),
            cx(ts(minutes=1), 'response_item', {'type': 'function_call',
                'arguments': json.dumps({'cmd': f'cat {self.workspace}/README.md'})}),
            cx_tokens(ts(minutes=3), 1110)])
        self.assertEqual(self.run_cli()['days'], {})

    def test_claude_sdk_messages_and_outside_dialogue_edits_are_found(self):
        path = os.path.join(self.projects, '-Cindy-dialogue', 'sdk.jsonl')
        write_jsonl(path, [
            {'type': 'user', 'timestamp': ts(), 'message': {'role': 'user', 'content': UI_NOTE + '修复登录'}},
            tool(ts(minutes=1), 'Write', {'file_path': os.path.join(self.workspace, 'app.py')}),
            agent(ts(minutes=3))])
        day = self.run_cli()['days']['2026-03-02']['(root)']
        self.assertEqual(day['prompts'], ['修复登录'])
        self.assertAlmostEqual(day['agent_hours'], 3 / 60, places=2)

    def test_quoted_cd_with_spaces_is_directory_evidence(self):
        self.rollout('rollout-cd.jsonl', [cx_meta(ts(), os.path.join(self.tmp.name, 'dialogue')),
            cx(ts(minutes=1), 'response_item', {'type': 'function_call',
                'arguments': json.dumps({'cmd': f'cd "{self.workspace}/api service" && make'})}),
            cx_tokens(ts(minutes=3), 1110)])
        self.assertIn('api-service', self.run_cli()['days']['2026-03-02'])

    def test_copied_rollouts_across_homes_and_cached_moves_count_once(self):
        self.rollout('rollout-shared.jsonl', [cx_meta(ts(), self.workspace),
            cx_tokens(ts(minutes=2), 1110), cx_tokens(ts(minutes=4), 2220)])
        before = self.run_cli()['days']
        second = os.path.join(self.tmp.name, 'cindy', 'codex-home')
        shutil.copytree(self.codex, second)
        self.assertEqual(self.run_cli('--codex-root', second)['days'], before)
        shutil.rmtree(self.codex)
        moved = self.run_cli('--codex-root', second)
        self.assertEqual(moved['days'], before)
        self.assertEqual(moved['archived_sessions'], 0)
        shutil.rmtree(second)
        preserved = self.run_cli('--codex-root', second)
        self.assertEqual(preserved['days'], before)
        self.assertEqual(preserved['archived_sessions'], 1)

    def test_copied_claude_transcripts_across_homes_count_once(self):
        self.session('api', 'same.jsonl', [human(ts(), 'go'), agent(ts(minutes=2))])
        before = self.run_cli()['days']
        second = os.path.join(self.tmp.name, 'legacy-claude', 'projects')
        shutil.copytree(self.projects, second)
        self.assertEqual(self.run_cli('--root', second)['days'], before)

    def test_pi_time_usage_and_actual_source_are_reported(self):
        write_jsonl(str(self.pi_path()), [pi_session(ts(), self.workspace),
            pi_message(ts(), 'user', UI_NOTE + '检查设置'), pi_agent(ts(minutes=2)), pi_agent(ts(minutes=4))])
        day = self.run_pi()['days']['2026-03-02']['(root)']
        self.assertAlmostEqual(day['agent_hours'], 4 / 60, places=2)
        self.assertAlmostEqual(day['user_hours'], 3 / 60, places=2)
        self.assertEqual(day['prompts'], ['检查设置'])
        model = day['models']['grok-4.7']
        self.assertEqual((model['input'], model['output'], model['cache_read'], model['cache_write_5m']),
                         (200, 40, 60, 80))
        self.assertEqual(model['sources'], ['pi'])

    def test_pi_durable_children_are_agent_work_without_user_time(self):
        write_jsonl(str(self.pi_path(child=True)), [pi_session(ts(), self.workspace, 'child'),
            pi_message(ts(), 'user', 'parent task'), pi_agent(ts(minutes=4))])
        day = self.run_pi()['days']['2026-03-02']['(root)']
        self.assertAlmostEqual(day['agent_hours'], 4 / 60, places=2)
        self.assertEqual(day['user_hours'], 0)

    def test_pi_dialogue_is_found_by_its_edit_target(self):
        call = {'type': 'toolCall', 'id': 'call', 'name': 'edit',
                'arguments': {'path': os.path.join(self.workspace, 'app.py')}}
        write_jsonl(str(self.pi_path()), [pi_session(ts(), os.path.join(self.tmp.name, 'dialogue')),
            pi_message(ts(), 'user', 'fix it'),
            pi_message(ts(minutes=1), 'assistant', content=[call]), pi_agent(ts(minutes=3))])
        self.assertIn('(root)', self.run_pi()['days']['2026-03-02'])

    def test_pi_title_generation_never_counts_as_user_typing(self):
        write_jsonl(str(self.pi_path()), [pi_session(ts(), self.workspace),
            pi_message(ts(), 'user', TITLE), pi_agent(ts(minutes=2))])
        self.assertEqual(self.run_pi()['days'], {})
        day = self.run_pi('--include-background')['days']['2026-03-02']['(root)']
        self.assertEqual(day['user_hours'], 0)

    def test_pi_fork_replayed_parent_usage_does_not_count_again(self):
        header = pi_session(ts(minutes=10), self.workspace, 'fork')
        header['parentSession'] = '/old/pi-main.jsonl'
        write_jsonl(str(self.pi_path()), [header, pi_agent(ts(minutes=2)),
            pi_message(ts(minutes=10), 'user', 'continue'), pi_agent(ts(minutes=12))])
        day = self.run_pi()['days']['2026-03-02']['(root)']
        self.assertEqual(day['models']['grok-4.7']['requests'], 1)
        self.assertAlmostEqual(day['agent_hours'], 2 / 60, places=2)

    def test_pi_model_label_in_exports_comes_from_runtime_not_model_name(self):
        write_jsonl(str(self.pi_path()), [pi_session(ts(), self.workspace),
            pi_message(ts(minutes=1), 'assistant', model='gpt-5.4',
                       usage={'input': 100, 'output': 20, 'totalTokens': 120})])
        html = os.path.join(self.tmp.name, 'report.html')
        self.run_cli_quiet('--pi-root', str(self.pi_path().parents[1]), '--source', 'pi', '--html', html)
        text = Path(html).read_text()
        self.assertIn('<td>Pi</td><th scope="row">gpt-5.4</th>', text)


class AutomaticDiscoveryTest(Fixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.tmp.name) / 'home'
        if sys.platform == 'darwin':
            appdata = self.home / 'Library' / 'Application Support'
        elif sys.platform == 'win32':
            appdata = Path(self.tmp.name) / 'appdata'
        else:
            appdata = Path(self.tmp.name) / 'config'
        self.cindy = appdata / 'CindyGlobal'
        self.env = {k: v for k, v in os.environ.items() if k not in (
            'CODEX_HOME', 'CLAUDE_CONFIG_DIR', 'PI_CODING_AGENT_DIR',
            'ANTIGRAVITY_HOME', 'ANTIGRAVITY_EXECUTABLE_DATA_DIR', 'XDT_USER_DATA_DIR')}
        self.env.update(HOME=str(self.home), APPDATA=str(Path(self.tmp.name) / 'appdata'),
                        XDG_CONFIG_HOME=str(Path(self.tmp.name) / 'config'),
                        DEV_HOURS_NO_PRICING='1', DEV_HOURS_CONFIG=str(self.home / 'none.json'))

    def discovered(self, *args):
        result = subprocess.run([sys.executable, CLI, '--json', '--root-dir', self.workspace,
                                 '--data-dir', self.data, *args], env=self.env,
                                capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def seed(self):
        for base, name, offset in [(self.home / '.codex', 'standalone', 0),
                                   (self.cindy / 'codex-home', 'cindy', 1)]:
            write_jsonl(str(base / 'sessions' / f'rollout-{name}.jsonl'), [
                cx_meta(ts(hours=offset), self.workspace), cx_tokens(ts(hours=offset, minutes=2), 1110)])
        for base, offset in [(self.home / '.claude' / 'projects', 2),
                             (self.cindy / 'claude-home' / 'projects', 3)]:
            write_jsonl(str(base / self.prefix / f'{offset}.jsonl'), [
                human(ts(hours=offset), 'go'), agent(ts(hours=offset, minutes=2))])
        write_jsonl(str(self.cindy / 'pi-agent-home' / 'sessions' / 'pi.jsonl'), [
            pi_session(ts(hours=4), self.workspace), pi_agent(ts(hours=4, minutes=2))])

    def test_standalone_and_all_three_cindy_runtimes_are_discovered_together(self):
        self.seed()
        result = self.discovered()
        day = result['days']['2026-03-02']['(root)']
        self.assertAlmostEqual(day['agent_hours'], 10 / 60, places=2)
        self.assertEqual(sum(s['sessions'] for s in result['sources']), 5)
        self.assertEqual({s['source'] for s in result['sources']}, {'codex', 'claude', 'pi'})

    def test_no_cindy_and_explicit_roots_can_isolate_the_scan(self):
        self.seed()
        self.discovered()   # first populate the cache with Cindy too
        result = self.discovered('--no-cindy')
        self.assertEqual(sum(s['sessions'] for s in result['sources']), 2)
        self.assertAlmostEqual(result['days']['2026-03-02']['(root)']['agent_hours'], 4 / 60, places=2)
        shutil.rmtree(self.cindy)  # filtered, pruned Cindy history stays excluded too
        result = self.discovered('--no-cindy')
        self.assertAlmostEqual(result['days']['2026-03-02']['(root)']['agent_hours'], 4 / 60, places=2)
        result = self.discovered('--source', 'codex', '--codex-root', str(self.home / '.codex'))
        self.assertEqual(sum(s['sessions'] for s in result['sources']), 1)
        self.assertAlmostEqual(result['days']['2026-03-02']['(root)']['agent_hours'], 2 / 60, places=2)

    def test_environment_home_is_added_to_standard_home(self):
        self.seed()
        custom = Path(self.tmp.name) / 'custom-codex'
        write_jsonl(str(custom / 'sessions' / 'custom.jsonl'), [
            cx_meta(ts(hours=5), self.workspace), cx_tokens(ts(hours=5, minutes=2), 1110)])
        self.env['CODEX_HOME'] = str(custom)
        result = self.discovered('--source', 'codex')
        self.assertEqual(sum(s['sessions'] for s in result['sources']), 3)

    def test_platform_locations_custom_cindy_and_symlinks(self):
        self.cindy.mkdir(parents=True)
        with mock.patch.dict(os.environ, self.env, clear=True):
            self.assertIn(str(self.cindy), cindy_dirs())
        link = Path(self.tmp.name) / 'linked-cindy'
        link.symlink_to(self.cindy, target_is_directory=True)
        self.assertEqual(len(cindy_dirs([self.cindy, link])), 1)
        with mock.patch.dict(os.environ, self.env, clear=True):
            for platform, parent in [('darwin', self.home / 'Library/Application Support'),
                                     ('linux', Path(self.env['XDG_CONFIG_HOME'])),
                                     ('win32', Path(self.env['APPDATA']))]:
                (parent / 'Cindy').mkdir(parents=True, exist_ok=True)
                with mock.patch('sources.discovery.sys.platform', platform):
                    self.assertIn(str(parent / 'Cindy'), cindy_dirs())

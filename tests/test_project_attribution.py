"""Regressions for worktree grouping and false directory hints."""
import json
import os
import subprocess
import unittest

from test_dev_hours import Fixture, SCRIPTS, cx, cx_meta, cx_tokens, cx_user_event, ts


class ProjectAttributionTest(Fixture):
    def run_cli(self, *args):
        run = subprocess.run
        with unittest.mock.patch('subprocess.run',
                                 side_effect=lambda *a, **kw: run(*a, cwd=self.workspace, **kw)):
            return super().run_cli(*args)

    def test_sibling_git_worktree_uses_main_repository(self):
        repo = os.path.join(self.workspace, 'api')
        wt = os.path.join(self.workspace, 'feature-checkout')
        subprocess.run(['git', 'init', '-q', repo], check=True)
        subprocess.run(['git', '-C', repo, '-c', 'user.name=Test',
                        '-c', 'user.email=test@example.com', 'commit',
                        '--allow-empty', '-qm', 'initial'], check=True)
        subprocess.run(['git', '-C', repo, 'worktree', 'add', '-qb', 'feature', wt],
                       check=True, capture_output=True)
        self.rollout('worktree.jsonl', [cx_meta(ts(), wt),
                     cx_user_event(ts(), 'ship feature'), cx_tokens(ts(minutes=2), 1110)])
        self.assertEqual(list(self.run_cli()['days']['2026-03-02']), ['api'])

        # The worktree and transcript can disappear while the cached hours live on.
        os.remove(self.rollout_path('worktree.jsonl'))
        subprocess.run(['git', '-C', repo, 'worktree', 'remove', wt], check=True)
        self.assertEqual(list(self.run_cli()['days']['2026-03-02']), ['api'])

    def test_recorded_directories_do_not_create_projects_from_code(self):
        repo = os.path.join(self.workspace, 'api')
        os.makedirs(os.path.join(repo, '.git'))
        self.rollout('external.jsonl', [
            cx_meta(ts(), self.workspace), cx_user_event(ts(), 'fix the tool'),
            cx(ts(minutes=1), 'response_item', {'type': 'custom_tool_call',
               'input': 'text(await tools.exec_command({cmd:"git status",workdir:"tmp/dev-hours-work"}));'}),
            cx_tokens(ts(minutes=2), 1110),
            cx(ts(minutes=3), 'response_item', {'type': 'function_call',
               'arguments': json.dumps({'cmd': 'pwd', 'workdir': repo})}),
            cx_tokens(ts(minutes=4), 2220),
            cx(ts(minutes=5), 'response_item', {'type': 'custom_tool_call',
               'input': 'text(await tools.exec_command({workdir: " + json.dumps(target) + "}));'}),
            cx_tokens(ts(minutes=6), 3330),
        ])
        before = self.run_cli()['days']['2026-03-02']
        self.assertEqual(list(before), ['api'])
        self.assertEqual(before['api']['models']['gpt-5']['requests'], 3)

        # A pruned transcript cannot be reparsed: reject old false hints on read too.
        with open(self.cache_path()) as f:
            cache = json.load(f)
        entry = cache[self.rollout_path('external.jsonl')]
        entry['project'] = 'tmp-dev-hours-work'
        data = entry['data']
        idx = len(data['dirs'])
        data['dirs'].extend(['tmp/dev-hours-work', ' + json.dumps(target) + '])
        data['events'][2][4], data['events'][6][4] = idx, idx + 1
        with open(self.cache_path(), 'w') as f:
            json.dump(cache, f)
        os.remove(self.rollout_path('external.jsonl'))
        self.assertEqual(self.run_cli()['days']['2026-03-02'], before)

    def test_relative_paths_are_not_resolved_against_report_cwd(self):
        import sys
        sys.path.insert(0, SCRIPTS)
        from sources.codex import project_for
        from sources.claude import prefix_for
        previous = os.getcwd()
        try:
            os.chdir(self.workspace)
            self.assertIsNone(project_for('tmp/dev-hours-work', self.workspace,
                                          prefix_for(self.workspace)))
        finally:
            os.chdir(previous)

    def test_function_command_text_is_not_a_workdir_argument(self):
        import sys
        sys.path.insert(0, SCRIPTS)
        from sources.codex import call_dir
        self.assertIsNone(call_dir(json.dumps({'cmd': 'print(\'workdir: "/invented/project"\')'})))

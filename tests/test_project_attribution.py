"""Regressions for worktree grouping and false directory hints."""
import json
import os
import subprocess
import sys
import unittest

from test_dev_hours import Fixture, SCRIPTS, cx, cx_meta, cx_tokens, cx_user_event, ts

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import projects  # noqa: E402
from sources.claude import prefix_for  # noqa: E402


def _init_git_repo(repo):
    subprocess.run(['git', 'init', '-q', repo], check=True)
    subprocess.run(['git', '-C', repo, '-c', 'user.name=Test',
                    '-c', 'user.email=test@example.com', 'commit',
                    '--allow-empty', '-qm', 'initial'], check=True)


def _add_worktree(repo, wt, branch):
    os.makedirs(os.path.dirname(wt), exist_ok=True)
    subprocess.run(['git', '-C', repo, 'worktree', 'add', '-qb', branch, wt],
                   check=True, capture_output=True)


class ProjectAttributionTest(Fixture):
    def run_cli(self, *args):
        run = subprocess.run
        with unittest.mock.patch('subprocess.run',
                                 side_effect=lambda *a, **kw: run(*a, cwd=self.workspace, **kw)):
            return super().run_cli(*args)

    def test_sibling_git_worktree_uses_main_repository(self):
        repo = os.path.join(self.workspace, 'api')
        wt = os.path.join(self.workspace, 'feature-checkout')
        _init_git_repo(repo)
        _add_worktree(repo, wt, 'feature')
        self.rollout('worktree.jsonl', [cx_meta(ts(), wt),
                     cx_user_event(ts(), 'ship feature'), cx_tokens(ts(minutes=2), 1110)])
        self.assertEqual(list(self.run_cli()['days']['2026-03-02']), ['api'])

        # The worktree and transcript can disappear while the cached hours live on.
        os.remove(self.rollout_path('worktree.jsonl'))
        subprocess.run(['git', '-C', repo, 'worktree', 'remove', wt], check=True)
        self.assertEqual(list(self.run_cli()['days']['2026-03-02']), ['api'])

    def test_external_sibling_worktree_of_single_repo_root_attributes_to_root(self):
        _init_git_repo(self.workspace)
        wt = os.path.join(self.tmp.name, os.path.basename(self.workspace) + '-wt-1')
        _add_worktree(self.workspace, wt, 'issue-1')
        wt_sub = os.path.join(wt, 'skills', 'scripts')
        os.makedirs(wt_sub, exist_ok=True)

        resolver = projects.ProjectResolver(self.workspace, prefix_for(self.workspace))
        self.assertEqual(projects.worktree_owner(wt), os.path.realpath(self.workspace))
        self.assertEqual(projects.enclosing_worktree_owner(wt_sub), os.path.realpath(self.workspace))
        self.assertEqual(resolver(wt), projects.ROOT_PROJECT)
        self.assertEqual(resolver(wt_sub), projects.ROOT_PROJECT)

        # A session in the single-repo root running commands in its external sibling worktree
        # must count under (root), never be dropped as OUTSIDE.
        self.rollout('sibling-wt.jsonl', [
            cx_meta(ts(), self.workspace),
            cx_user_event(ts(), 'implement in sibling worktree'),
            cx(ts(minutes=1), 'response_item', {'type': 'function_call',
               'arguments': json.dumps({'cmd': 'pytest', 'workdir': wt_sub})}),
            cx_tokens(ts(minutes=3), 1110),
        ])
        res = self.run_cli()
        self.assertEqual(res['outside_hours'], 0)
        day = res['days']['2026-03-02']
        self.assertEqual(list(day), [projects.ROOT_PROJECT])
        self.assertAlmostEqual(day[projects.ROOT_PROJECT]['agent_hours'], 3 / 60, places=2)
        self.assertEqual(day[projects.ROOT_PROJECT]['models']['gpt-5']['requests'], 1)

    def test_external_worktree_of_workspace_subrepo_attributes_to_subrepo(self):
        alpha = os.path.join(self.workspace, 'alpha')
        _init_git_repo(alpha)
        alpha_wt = os.path.join(self.tmp.name, 'elsewhere', 'alpha-wt')
        _add_worktree(alpha, alpha_wt, 'feat-alpha')
        alpha_wt_sub = os.path.join(alpha_wt, 'pkg')
        os.makedirs(alpha_wt_sub, exist_ok=True)

        resolver = projects.ProjectResolver(self.workspace, prefix_for(self.workspace))
        self.assertEqual(resolver(alpha_wt), 'alpha')
        self.assertEqual(resolver(alpha_wt_sub), 'alpha')

        # Even with drop_outside=False, an external worktree of alpha still resolves to alpha.
        keep_resolver = projects.ProjectResolver(
            self.workspace, prefix_for(self.workspace), drop_outside=False)
        self.assertEqual(keep_resolver(alpha_wt_sub), 'alpha')

        self.rollout('subrepo-ext-wt.jsonl', [
            cx_meta(ts(), self.workspace),
            cx_user_event(ts(), 'work in external alpha worktree'),
            cx(ts(minutes=1), 'response_item', {'type': 'function_call',
               'arguments': json.dumps({'cmd': 'make test', 'workdir': alpha_wt_sub})}),
            cx_tokens(ts(minutes=4), 2220),
        ])
        res = self.run_cli()
        self.assertEqual(res['outside_hours'], 0)
        day = res['days']['2026-03-02']
        self.assertEqual(list(day), ['alpha'])
        self.assertAlmostEqual(day['alpha']['agent_hours'], 4 / 60, places=2)
        self.assertEqual(day['alpha']['models']['gpt-5']['requests'], 1)

    def test_external_unrelated_repo_worktree_and_broken_pointer_stay_outside(self):
        alpha = os.path.join(self.workspace, 'alpha')
        _init_git_repo(alpha)
        elsewhere = os.path.join(self.tmp.name, 'elsewhere')
        other = os.path.join(elsewhere, 'other')
        other_wt = os.path.join(elsewhere, 'other-wt')
        _init_git_repo(other)
        _add_worktree(other, other_wt, 'other-branch')
        other_wt_sub = os.path.join(other_wt, 'src')
        os.makedirs(other_wt_sub, exist_ok=True)

        broken_wt = os.path.join(elsewhere, 'broken-wt')
        os.makedirs(broken_wt, exist_ok=True)
        with open(os.path.join(broken_wt, '.git'), 'w') as f:
            f.write('gitdir: /nonexistent/repo/.git/worktrees/broken-wt\n')

        resolver = projects.ProjectResolver(self.workspace, prefix_for(self.workspace))
        self.assertEqual(resolver(other), projects.OUTSIDE)
        self.assertEqual(resolver(other_wt), projects.OUTSIDE)
        self.assertEqual(resolver(other_wt_sub), projects.OUTSIDE)
        self.assertEqual(resolver(broken_wt), projects.OUTSIDE)

        # drop_outside=False preserves its existing None semantics for external repos.
        keep_resolver = projects.ProjectResolver(
            self.workspace, prefix_for(self.workspace), drop_outside=False)
        self.assertIsNone(keep_resolver(other_wt))
        self.assertIsNone(keep_resolver(broken_wt))

        # End-to-end: time spent in an unrelated external worktree is dropped into outside_hours.
        self.rollout('unrelated-ext-wt.jsonl', [
            cx_meta(ts(), self.workspace),
            cx_user_event(ts(), 'work in alpha then hop to other worktree'),
            cx(ts(minutes=1), 'response_item', {'type': 'function_call',
               'arguments': json.dumps({'cmd': 'pwd', 'workdir': alpha})}),
            cx_tokens(ts(minutes=2), 1110),
            cx(ts(minutes=4), 'response_item', {'type': 'function_call',
               'arguments': json.dumps({'cmd': 'pwd', 'workdir': other_wt_sub})}),
            cx_tokens(ts(minutes=6), 2220),
        ])
        res = self.run_cli()
        day = res['days']['2026-03-02']
        self.assertEqual(list(day), ['alpha'])
        self.assertAlmostEqual(day['alpha']['agent_hours'], 2 / 60, places=2)
        self.assertEqual(day['alpha']['models']['gpt-5']['requests'], 1)
        self.assertAlmostEqual(res['outside_hours'], 4 / 60, places=2)

    def test_cross_drive_relpath_valueerror_routes_to_outside(self):
        # 1) Single-repo root: Windows cross-drive relpath ValueError must route to _outside,
        #    so an external linked worktree resolves to (root) and an unrelated repo resolves to OUTSIDE.
        _init_git_repo(self.workspace)
        wt = os.path.join(self.tmp.name, 'wt-other-drive')
        _add_worktree(self.workspace, wt, 'cross-drive')
        other = os.path.join(self.tmp.name, 'other-drive-repo')
        _init_git_repo(other)

        resolver = projects.ProjectResolver(self.workspace, prefix_for(self.workspace))
        with unittest.mock.patch('os.path.relpath',
                                 side_effect=ValueError("path is on mount 'D:', start on mount 'C:'")):
            self.assertEqual(resolver(wt), projects.ROOT_PROJECT)
            self.assertEqual(resolver(other), projects.OUTSIDE)

        # 2) Multi-repo workspace: cross-drive worktree whose owning sub-repo is on the workspace drive.
        ws = os.path.join(self.tmp.name, 'ws-c')
        alpha = os.path.join(ws, 'alpha')
        _init_git_repo(alpha)
        alpha_wt = os.path.join(self.tmp.name, 'd-drive', 'alpha-wt')
        _add_worktree(alpha, alpha_wt, 'cross-drive-alpha')

        real_relpath = os.path.relpath
        alpha_wt_real = os.path.realpath(alpha_wt)

        def fake_relpath(path, start=os.curdir):
            if os.path.realpath(path) == alpha_wt_real:
                raise ValueError("path is on mount 'D:', start on mount 'C:'")
            return real_relpath(path, start)

        ws_resolver = projects.ProjectResolver(ws, prefix_for(ws))
        with unittest.mock.patch('os.path.relpath', side_effect=fake_relpath):
            self.assertEqual(ws_resolver(alpha_wt), 'alpha')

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

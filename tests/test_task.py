import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import task
import taskqueue
import view

SCRIPTS = Path(task.__file__).parent
FAKE = '''#!/usr/bin/env python3
import json, pathlib, subprocess, sys, time
root = pathlib.Path(__file__).parent
config = json.loads((root / 'control.json').read_text())
args = sys.argv[1:]
session = args[args.index('--resume') + 1] if '--resume' in args else args[args.index('--session-id') + 1]
prompt = sys.stdin.read()
if native := config.get('native_project'):
    native_log = pathlib.Path(native) / (session + '.jsonl')
    with native_log.open('a', encoding='utf-8') as log:
        log.write(json.dumps({'type': 'assistant', 'sessionId': session,
                              'message': {'role': 'assistant', 'model': 'claude-fixture',
                                          'content': 'Live session transcript'}}) + '\\n')
        log.write(json.dumps({'sessionId': session, 'message': {'role': 'assistant', 'content': [
            {'type': 'tool_use', 'id': 'test-shell', 'name': 'Bash', 'input': {'command': 'printf fixture'}},
        ]}}) + '\\n')
with (root / 'calls.jsonl').open('a') as f:
    f.write(json.dumps({'args': args, 'prompt': prompt, 'session': session, 'cwd': str(pathlib.Path.cwd())}) + '\\n')
if config.get('edit', True):
    pathlib.Path('app.py').write_text('def answer():\\n    return ' + str(config.get('answer', 42)) + '\\n')
    pathlib.Path('test_app.py').write_text('import unittest\\nfrom app import answer\\nclass Answer(unittest.TestCase):\\n    def test_answer(self):\\n        self.assertEqual(answer(), 42)\\n')
if config.get('child'):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    (root / 'child.pid').write_text(str(child.pid))
if config.get('sleep'):
    time.sleep(60)
while (root / 'hold-worker').exists():
    time.sleep(0.05)
if native:
    with native_log.open('a', encoding='utf-8') as log:
        log.write(json.dumps({'sessionId': session, 'message': {'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': 'test-shell', 'content': '<b>fixture stdout</b>'},
        ]}}) + '\\n')
if config.get('fail'):
    print(json.dumps({'subtype': 'success', 'is_error': True, 'session_id': session,
                      'result': 'Prompt is too long · automatic compaction failed'}))
else:
    print(json.dumps({'session_id': 'wrong-session' if config.get('wrong_session') else session,
       'usage': {'input_tokens': 12, 'output_tokens': 5, 'cache_read_input_tokens': 0},
       'structured_output': {'status': config.get('status', 'ready_for_review'),
       'summary': '完成 **实现**，请主持人检查实际 diff。', 'tests': ['worker claims only'],
       'remaining_issues': []}}))
'''


FAKE_IMPLEMENTER = r'''#!/usr/bin/env python3
import json, os, pathlib, sys, time

root = pathlib.Path(__file__).parent
config = json.loads((root / 'control.json').read_text())
args = sys.argv[1:]
backend = config['backend']
if backend == 'codex':
    assert args[args.index('--sandbox') + 1] == 'workspace-write'
    worktree = pathlib.Path(args[args.index('--cd') + 1])
    assert worktree == pathlib.Path.cwd()
    assert pathlib.Path(args[args.index('--add-dir') + 1]) == worktree
    roots = next(arg.split('=', 1)[1] for arg in args if arg.startswith('sandbox_workspace_write.writable_roots='))
    assert json.loads(roots) == [str(worktree), os.environ['TMPDIR']]
    requested = args[-2] if 'resume' in args else None
else:
    assert '--sandbox' in args and args[args.index('--mode') + 1] == 'accept-edits'
    worktree = pathlib.Path(args[args.index('--add-dir') + 1])
    requested = args[args.index('--conversation') + 1] if '--conversation' in args else None
    agent = args[args.index('--agent') + 1]
    assert 'write_file' in (pathlib.Path.cwd() / '.agents' / 'agents' / (agent + '.md')).read_text()
session = config['session']
if backend == 'codex' and config.get('require_resume') and requested != session:
    sys.exit(8)

def emit(event):
    print(json.dumps(event), flush=True)

if backend == 'codex':
    emit({'type': 'thread.started', 'thread_id': session})
else:
    emit({'event': 'init', 'conversation_id': session, 'init': {'agent': agent}})
prompt = sys.stdin.read()
if backend == 'antigravity':
    if not prompt:
        sys.exit(8)
    prompt = json.loads(prompt)['message']['content']
with (root / 'calls.jsonl').open('a', encoding='utf-8') as log:
    log.write(json.dumps({'requested': requested, 'prompt': prompt, 'cwd': str(worktree)}) + '\n')
if backend == 'codex':
    emit({'type': 'item.started', 'item': {'type': 'command_execution', 'command': 'PRIVATE_COMMAND_FIXTURE'}})
else:
    emit({'event': 'step_update', 'step_update': {'state': 'ACTIVE', 'tool_name': 'run_command'}})
while (root / 'hold-worker').exists():
    time.sleep(0.05)
if config.get('fail_after_start'):
    sys.exit(9)
(worktree / 'app.py').write_text('def answer():\n    return 42\n')
result = {'status': 'ready_for_review', 'summary': 'Implemented in the worktree',
          'tests': [], 'remaining_issues': []}
if backend == 'codex':
    pathlib.Path(args[args.index('--output-last-message') + 1]).write_text(json.dumps(result))
    emit({'type': 'turn.completed'})
else:
    emit({'event': 'result', 'result': {'conversation_id': session, 'status': 'SUCCESS',
                                       'response': json.dumps(result)}})
'''


@unittest.skipIf(os.name == 'nt', 'fixture uses executable Unix shebang; native Windows validation remains separate')
class TaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.project = self.root / '项目 空格'
        self.project.mkdir()
        self.git('init', '-q')
        self.git('config', 'user.name', 'Task Test')
        self.git('config', 'user.email', 'task@test.invalid')
        (self.project / 'app.py').write_text('def answer():\n    return 0\n')
        (self.project / '.gitignore').write_text('__pycache__/\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'initial')
        self.room = self.project / '.agent-meet' / 'task-one' / 'discussion.sqlite'
        self.cli = self.root / 'fake claude'
        self.cli.write_text(FAKE, encoding='utf-8')
        self.cli.chmod(0o755)
        self.control()
        self.spec = {'title': '修复答案', 'instructions': 'Return 42; add a meaningful regression test.',
                     'context': '当前主持人保留原讨论上下文。', 'constraints': ['Preserve user changes'],
                     'acceptance_criteria': ['answer() returns 42', 'regression test passes']}
        self.spec_file = self.root / 'spec.json'
        self.spec_file.write_text(json.dumps(self.spec), encoding='utf-8')
        self.feedback = self.root / 'feedback.txt'
        self.feedback.write_text('检查真实差异和失败路径；修复后继续原会话。', encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.project), *args], stderr=subprocess.PIPE)

    def control(self, **value):
        (self.root / 'control.json').write_text(json.dumps(value))

    def command(self, script, action, *args, ok=True):
        result = subprocess.run([sys.executable, str(SCRIPTS / script), action, '--room', str(self.room), *map(str, args)],
                                capture_output=True, text=True, encoding='utf-8', timeout=20,
                                env={**os.environ, 'XDG_CACHE_HOME': str(self.root / 'cache')})
        output = result.stdout if result.returncode == 0 else result.stderr
        if result.returncode:
            self.assertNotIn('Traceback', output)
        data = json.loads(output)
        self.assertEqual(result.returncode, 0 if ok else 1, data)
        return data

    def call(self, action, *args, **kwargs):
        return self.command('task.py', action, *args, **kwargs)

    def init(self, *args, **kwargs):
        result = self.call('init', '--cwd', self.project, '--main', 'pi', '--task-file', self.spec_file,
                           '--cli', self.cli, *args, **kwargs)
        if result.get('ok'):
            self.worktree = Path(result['worktree'])
        return result

    def run_worker(self, request='run-1', **kwargs):
        return self.call('run', '--request-id', request, **kwargs)

    def calls(self):
        path = self.root / 'calls.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def check(self, request='check-1', argv=None):
        path = self.root / (request + '.json')
        path.write_text(json.dumps(argv or [sys.executable, '-m', 'unittest', '-v']), encoding='utf-8')
        return self.call('check', '--as', 'pi', '--request-id', request, '--command-file', path)

    def review(self, snapshot, decision='accept', request='review-1', *extra, **kwargs):
        return self.call('review', '--as', 'pi', '--request-id', request, '--snapshot', snapshot,
                         '--decision', decision, '--text-file', self.feedback, *extra, **kwargs)

    def accept(self):
        result = self.run_worker()
        self.check()
        self.review(result['evidence']['snapshot'], 'accept', 'accept-1', '--check-id', 'check-1')
        return result

    def test_init_copies_dirty_source_and_preserves_head_and_index(self):
        (self.project / 'staged.txt').write_text('staged version')
        self.git('add', 'staged.txt')
        (self.project / 'staged.txt').write_text('unstaged version')
        (self.project / 'notes.txt').write_text('untracked user notes')
        before = (self.git('rev-parse', 'HEAD'), self.git('diff', '--cached'), self.git('status', '--porcelain'))
        result = self.init()
        self.assertEqual(result['status']['task_state'], 'ready')
        self.assertEqual((self.worktree / 'staged.txt').read_text(), 'unstaged version')
        self.assertEqual((self.worktree / 'notes.txt').read_text(), 'untracked user notes')
        self.assertEqual(before, (self.git('rev-parse', 'HEAD'), self.git('diff', '--cached'), self.git('status', '--porcelain')))
        self.assertFalse(self.calls())
        self.assertTrue(self.init()['already_initialized'])
        self.init('--attempts', '2', ok=False)

    def test_cli_and_web_share_session_fifo_and_revisions_use_original_worktree(self):
        session = '12345678-1234-4321-8abc-123456781234'
        self.cli.write_text(FAKE_IMPLEMENTER, encoding='utf-8')
        self.control(backend='codex', session=session, require_resume=True)
        self.init('--backend', 'codex', '--session-id', session)
        viewer = self.command('view.py', 'start')
        origin, token = viewer['url'].split('/#')
        hold = self.root / 'hold-worker'
        hold.touch()
        process = subprocess.Popen([sys.executable, str(SCRIPTS / 'task.py'), 'run', '--room', str(self.room),
                                    '--request-id', 'host-run'], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   env={**os.environ, 'XDG_CACHE_HOME': str(self.root / 'cache')})

        def api(path, body=None, headers=None):
            defaults = {'Authorization': 'Bearer ' + token, 'Origin': origin, 'Content-Type': 'application/json'}
            request = Request(origin + path, data=json.dumps(body).encode() if body is not None else None,
                              headers={**defaults, **(headers or {})})
            with urlopen(request, timeout=3) as response:
                return json.load(response)

        def wait_for(predicate):
            until = time.monotonic() + 12
            while time.monotonic() < until:
                if outcome := predicate():
                    return outcome
                time.sleep(0.1)
            self.fail('timed out waiting for task transition')

        def job_state(id):
            jobs = api('/api/state')['task_queue']['jobs']
            return next((job['state'] for job in jobs if job['id'] == id), None)

        follow = 'a' * 32
        separate = 'b' * 32
        cancelled = 'c' * 32
        try:
            wait_for(self.calls)
            wait_for(lambda: api('/api/state')['worker'].get('task_stage') == 'command_running')
            live = api('/api/state')
            self.assertTrue(live['worker']['last_progress_at'])
            started = next(event['body'] for event in live['events'] if event['kind'] == 'task_started')
            self.assertLessEqual(started['enqueued_at'], started['dequeued_at'])
            self.assertTrue(live['status']['run_metrics']['first_progress_at'])
            self.assertNotIn('PRIVATE_COMMAND_FIXTURE', json.dumps(live))
            records = api('/api/task/transcript')
            self.assertEqual(records['rows'][0]['blocks'][0]['name'], 'command_execution')
            self.assertNotIn('PRIVATE_COMMAND_FIXTURE', json.dumps(records))
            detail_path = '/api/task/transcript/command?attempt=1&step=' + records['rows'][0]['id']
            self.assertEqual(api(detail_path)['fields']['command']['text'], 'PRIVATE_COMMAND_FIXTURE')
            with self.assertRaises(HTTPError) as unauthenticated:
                api(detail_path, headers={'Authorization': ''})
            self.assertEqual(unauthenticated.exception.code, 401)
            body = {'id': separate, 'kind': 'new', 'text': 'Independently check another file.'}
            with self.assertRaises(HTTPError) as denied:
                api('/api/tasks', body, {'Origin': 'https://example.com'})
            self.assertEqual(denied.exception.code, 403)
            self.assertEqual(api('/api/tasks', body)['state'], 'queued')
            self.assertEqual(api('/api/tasks', body)['id'], separate)
            api('/api/tasks', {**body, 'id': cancelled})
            api('/api/tasks/cancel', {'id': cancelled})
            self.assertEqual(job_state(cancelled), 'cancelled')
            self.assertEqual(len(self.calls()), 1)
            # A browser connection is unnecessary for the detached worker to finish.
            self.command('view.py', 'close')
            hold.unlink()
            stdout, stderr = process.communicate(timeout=12)
            self.assertEqual(process.returncode, 0, stderr)
            first = json.loads(stdout)
            wait_for(lambda: len(self.calls()) == 2)
            viewer = self.command('view.py', 'start')
            origin, token = viewer['url'].split('/#')
            wait_for(lambda: job_state(separate) == 'ready_for_review')
            self.assertEqual(api('/api/state?task=' + separate)['worker'], {})
            api('/api/tasks', {'id': follow, 'kind': 'revise', 'snapshot': first['evidence']['snapshot'],
                               'text': 'Continue from the original worktree.'})
            wait_for(lambda: job_state(follow) == 'ready_for_review')
            calls = self.calls()
            self.assertEqual([entry['requested'] for entry in calls], [session] * 3)
            self.assertEqual(calls[0]['cwd'], calls[2]['cwd'])
            self.assertNotEqual(calls[0]['cwd'], calls[1]['cwd'])
            self.assertIn('Continue from the original worktree.', calls[2]['prompt'])
            self.assertEqual(api('/api/state?task=' + separate)['status']['task_state'], 'ready_for_review')
            self.assertNotIn(session, json.dumps(api('/api/state')))
        finally:
            hold.unlink(missing_ok=True)
            if process.poll() is None:
                process.communicate(timeout=12)
            self.command('view.py', 'close')

    def test_web_antigravity_waits_for_native_slot_and_retries_in_same_worktree(self):
        session = '12345678-1234-4321-8abc-123456781234'
        self.cli.write_text(FAKE_IMPLEMENTER, encoding='utf-8')
        self.control(backend='antigravity', session=session, fail_after_start=True)
        self.init('--main', 'claude', '--backend', 'antigravity', '--session-id', session)
        with mock.patch.dict(os.environ, {'XDG_CACHE_HOME': str(self.root / 'cache')}):
            value = taskqueue.binding(self.room)

            def wait_for(job_id, state, require_reason=False):
                until = time.monotonic() + 12
                while time.monotonic() < until:
                    _, row = taskqueue.lookup(value, job_id)
                    if row['state'] == state and (not require_reason or row['reason']):
                        return row
                    time.sleep(0.1)
                self.fail(f'task did not reach {state}')

            job = 'e' * 32
            root = taskqueue.lane(value)
            lock = task.runtime.control(Path.home()) / 'task-sessions' / root.name
            with task.peer.participant_lock(lock):
                taskqueue.submit(self.room, 'Review the project.', 'new', None, job)
                wait_for(job, 'queued', require_reason=True)
                self.assertFalse(self.calls())
            failed = wait_for(job, 'failed')
            self.assertEqual(len(self.calls()), 1)
            self.control(backend='antigravity', session=session)
            retry = 'f' * 32
            taskqueue.retry(value, job, retry)
            result = wait_for(retry, 'ready_for_review')
            self.assertEqual(failed['room'], result['room'])
            self.assertEqual([entry['requested'] for entry in self.calls()], [session, session])
            self.assertEqual(self.calls()[0]['cwd'], self.calls()[1]['cwd'])

    def test_ignoring_agent_meet_at_repository_level_allows_task_snapshots(self):
        managed = self.project / '.agent-meet'
        managed.mkdir()
        (managed / '.gitignore').write_text('*\n', encoding='utf-8')
        stored = managed / 'saved-data.txt'
        stored.write_text('existing task data', encoding='utf-8')
        for name in ('.gitignore', '.git/info/exclude'):
            with self.subTest(ignore_file=name):
                ignore = self.project / name
                original = ignore.read_bytes()
                try:
                    ignore.write_bytes(original + b'\n.agent-meet/\n')
                    self.room = managed / ('root-ignore' if name == '.gitignore' else 'info-exclude') / 'task.sqlite'
                    before = self.git('ls-files', '--stage')
                    self.init()
                    self.assertFalse((self.worktree / '.agent-meet').exists())
                    result = self.run_worker()
                    self.assertEqual(set(result['evidence']['changed_files']), {'app.py', 'test_app.py'})
                    self.assertEqual(self.git('ls-files', '--stage'), before)
                    self.assertEqual(stored.read_text(encoding='utf-8'), 'existing task data')
                finally:
                    ignore.write_bytes(original)

    def test_snapshot_omits_agent_meet_entries_from_the_temporary_index(self):
        managed = self.project / '.agent-meet'
        managed.mkdir()
        stored = managed / 'saved-data.txt'
        stored.write_text('existing task data', encoding='utf-8')
        self.git('add', '--', '.agent-meet/saved-data.txt')
        self.git('commit', '-qm', 'Tracked fixture')
        (self.project / 'app.py').write_text('def answer():\n    return 1\n', encoding='utf-8')
        self.git('add', '--', 'app.py')
        before = self.git('ls-files', '--stage')
        snapshot = task.taskgit.tree(self.project, self.root)
        contents = self.git('ls-tree', '-r', '--name-only', snapshot).decode().splitlines()
        self.assertEqual(set(contents), {'.gitignore', 'app.py'})
        self.assertEqual(stored.read_text(encoding='utf-8'), 'existing task data')
        self.assertEqual(self.git('ls-files', '--stage'), before)

    def test_worker_diff_review_rework_resumes_exact_session_and_deduplicates(self):
        self.init()
        original = (self.project / 'app.py').read_text()
        first = self.run_worker()
        self.assertEqual((self.project / 'app.py').read_text(), original)
        self.assertEqual(set(first['evidence']['changed_files']), {'app.py', 'test_app.py'})
        self.assertIn('+    return 42', Path(first['evidence']['diff_file']).read_text())
        self.assertTrue(self.run_worker()['duplicate'])
        self.assertEqual(len(self.calls()), 1)
        self.run_worker('unreviewed', ok=False)
        self.review(first['evidence']['snapshot'], 'revise', 'revise-1')
        second = self.run_worker('run-2')
        calls = self.calls()
        self.assertIn('--session-id', calls[0]['args'])
        self.assertIn('--resume', calls[1]['args'])
        self.assertEqual(calls[0]['session'], calls[1]['session'])
        self.assertIn('修复后继续原会话', calls[1]['prompt'])
        self.assertIn('Edit', calls[0]['args'][calls[0]['args'].index('--allowedTools') + 1])
        self.assertNotIn('--dangerously-skip-permissions', calls[0]['args'])
        self.assertEqual(second['status']['task_state'], 'ready_for_review')

    def test_codex_and_antigravity_resume_explicit_session_for_implementation(self):
        self.cli.write_text(FAKE_IMPLEMENTER, encoding='utf-8')
        session = '12345678-1234-4321-8abc-123456781234'
        for host, backend in (('antigravity', 'codex'), ('codex', 'antigravity')):
            with self.subTest(host=host, backend=backend):
                self.room = self.project / '.agent-meet' / backend / 'task.sqlite'
                (self.root / 'calls.jsonl').unlink(missing_ok=True)
                self.control(backend=backend, session=session, require_resume=True)
                initialized = self.init('--main', host, '--backend', backend, '--session-id', session)
                self.assertEqual(initialized['status']['backend'], backend)
                first = self.run_worker()
                self.assertEqual(first['evidence']['changed_files'], ['app.py'])
                self.call('review', '--as', host, '--request-id', 'revise', '--snapshot',
                          first['evidence']['snapshot'], '--decision', 'revise', '--text-file', self.feedback)
                self.run_worker('rework')
                calls = self.calls()
                self.assertEqual([entry['requested'] for entry in calls], [session, session])
                self.assertEqual([entry['cwd'] for entry in calls], [str(self.worktree)] * 2)
                self.assertIn(self.spec['instructions'], calls[0]['prompt'])
                self.assertIn(self.feedback.read_text(encoding='utf-8'), calls[1]['prompt'])
                self.assertEqual(self.call('status')['native_session_id'], session)
                self.assertNotIn(session, json.dumps(view.snapshot(str(self.room))))
                self.assertIn('return 0', (self.project / 'app.py').read_text())

    def test_fresh_implementation_preserves_session_after_incomplete_first_call(self):
        self.cli.write_text(FAKE_IMPLEMENTER, encoding='utf-8')
        session = '87654321-4321-4321-8abc-123456781234'
        for backend in ('codex', 'antigravity'):
            with self.subTest(backend=backend):
                self.room = self.project / '.agent-meet' / backend / 'task.sqlite'
                (self.root / 'calls.jsonl').unlink(missing_ok=True)
                self.control(backend=backend, session=session, fail_after_start=True)
                self.init('--backend', backend)
                self.run_worker(ok=False)
                self.assertEqual(self.call('status')['native_session_id'], session)
                self.control(backend=backend, session=session, require_resume=True)
                result = self.run_worker('retry')
                self.assertEqual(result['evidence']['changed_files'], ['app.py'])
                calls = self.calls()
                self.assertEqual([entry['requested'] for entry in calls], [None, session])
                self.assertIn(self.spec['instructions'], calls[1]['prompt'])

    def test_antigravity_checks_requested_session_before_sending_task(self):
        self.cli.write_text(FAKE_IMPLEMENTER, encoding='utf-8')
        expected = '12345678-1234-4321-8abc-123456781234'
        fallback = '87654321-4321-4321-8abc-123456781234'
        self.control(backend='antigravity', session=fallback)
        self.init('--backend', 'antigravity', '--session-id', expected)
        result = self.run_worker(ok=False)
        self.assertIn('exact requested session', result['error'])
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.call('status')['native_session_id'], expected)
        self.assertEqual(self.call('inspect')['evidence']['changed_files'], [])

    def test_real_checks_accept_and_apply_preserve_user_index_and_unrelated_edits(self):
        (self.project / 'notes.txt').write_text('before')
        self.git('add', 'notes.txt')
        before_index = self.git('diff', '--cached')
        before_head = self.git('rev-parse', 'HEAD')
        self.init()
        result = self.accept()
        self.assertEqual((self.project / 'app.py').read_text(), 'def answer():\n    return 0\n')
        (self.project / 'unrelated.txt').write_text('late unrelated edit')
        applied = self.call('apply', '--as', 'pi', '--request-id', 'apply-1')
        self.assertTrue(applied['applied'])
        self.assertTrue(self.call('apply', '--as', 'pi', '--request-id', 'apply-1')['duplicate'])
        self.assertEqual((self.project / 'app.py').read_text(), 'def answer():\n    return 42\n')
        self.assertEqual((self.project / 'unrelated.txt').read_text(), 'late unrelated edit')
        self.assertEqual(self.git('diff', '--cached'), before_index)
        self.assertEqual(self.git('rev-parse', 'HEAD'), before_head)
        self.assertEqual(self.call('status')['status']['accepted_snapshot'], result['evidence']['snapshot'])

    def test_failed_checks_block_acceptance_and_rework_gets_actual_output(self):
        self.init()
        self.control(answer=7)
        result = self.run_worker()
        check = self.check()
        self.assertFalse(check['passed'])
        self.assertIn('AssertionError', check['stderr'])
        self.assertTrue(self.check()['duplicate'])
        self.review(result['evidence']['snapshot'], 'accept', 'bad-accept', '--check-id', 'check-1', ok=False)
        self.review(result['evidence']['snapshot'], 'accept', 'bad-hidden', '--no-check-reason', 'skip', ok=False)
        self.review(result['evidence']['snapshot'], 'revise', 'revise', '--check-id', 'check-1')
        self.control()
        result = self.run_worker('run-2')
        self.assertIn('AssertionError', self.calls()[-1]['prompt'])
        check = self.check('check-2')
        self.assertTrue(check['passed'])
        self.review(result['evidence']['snapshot'], 'accept', 'good', '--check-id', 'check-2')

    def test_stale_snapshot_and_changed_during_check_are_rejected(self):
        self.init()
        result = self.run_worker()
        self.check(argv=[sys.executable, '-c', "from pathlib import Path; Path('extra.txt').write_text('changed')"])
        evidence = self.call('inspect')['evidence']
        self.review(result['evidence']['snapshot'], 'accept', 'stale', '--no-check-reason', 'skip', ok=False)
        self.review(evidence['snapshot'], 'accept', 'stale-check', '--check-id', 'check-1', ok=False)
        self.check('fresh')
        self.review(evidence['snapshot'], 'accept', 'good', '--check-id', 'fresh')

    def test_apply_refuses_source_conflicts_and_duplicate_does_not_overwrite_later_edits(self):
        self.init()
        self.accept()
        source = self.project / 'app.py'
        source.write_text('late edit\n')
        self.call('apply', '--as', 'pi', '--request-id', 'apply-1', ok=False)
        self.assertEqual(source.read_text(), 'late edit\n')
        source.write_text('def answer():\n    return 0\n')
        self.call('apply', '--as', 'pi', '--request-id', 'apply-1')
        source.write_text('later edit after apply\n')
        self.call('apply', '--as', 'pi', '--request-id', 'apply-1', ok=False)
        self.assertEqual(source.read_text(), 'later edit after apply\n')

    def test_apply_changes_staged_and_unstaged_task_path_without_rewriting_source_index(self):
        source = self.project / 'app.py'
        source.write_text('def answer():\n    return 1\n')
        self.git('add', 'app.py')
        source.write_text('def answer():\n    return 2\n')
        index_before = self.git('diff', '--cached')
        self.init()
        self.accept()
        self.call('apply', '--as', 'pi', '--request-id', 'apply')
        self.assertIn('return 42', source.read_text())
        self.assertEqual(index_before, self.git('diff', '--cached'))

    def test_binary_addition_deletion_and_executable_mode_survive_delivery(self):
        (self.project / 'remove.txt').write_text('remove this file')
        self.git('add', '.')
        self.git('commit', '-qm', 'more baseline')
        self.init()
        self.run_worker()
        binary = b'\0\xff\x80\n' * 100
        (self.worktree / 'asset.bin').write_bytes(binary)
        (self.worktree / 'remove.txt').unlink()
        (self.worktree / 'app.py').chmod(0o755)
        evidence = self.call('inspect')['evidence']
        self.check()
        self.review(evidence['snapshot'], 'accept', 'accept', '--check-id', 'check-1')
        self.call('apply', '--as', 'pi', '--request-id', 'apply')
        self.assertEqual((self.project / 'asset.bin').read_bytes(), binary)
        self.assertFalse((self.project / 'remove.txt').exists())
        self.assertTrue((self.project / 'app.py').stat().st_mode & 0o100)

    def test_source_conflict_detection_uses_literal_filenames(self):
        special = 'file[1].txt'
        (self.project / special).write_text('baseline\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'special filename')
        self.init()
        self.run_worker()
        (self.worktree / special).write_text('worker\n')
        evidence = self.call('inspect')['evidence']
        self.check()
        self.review(evidence['snapshot'], 'accept', 'accept', '--check-id', 'check-1')
        (self.project / special).write_text('late user edit\n')
        self.call('apply', '--as', 'pi', '--request-id', 'apply', ok=False)
        self.assertEqual((self.project / special).read_text(), 'late user edit\n')

    def test_newer_failed_check_is_not_hidden_by_older_success(self):
        self.init()
        result = self.run_worker()
        argv = [sys.executable, '-c', "import pathlib, sys; sys.exit(1 if pathlib.Path('.agent-meet/fail').exists() else 0)"]
        self.check('pass', argv)
        ignored = self.worktree / '.agent-meet'
        ignored.mkdir()
        (ignored / 'fail').write_text('fail now')
        self.assertFalse(self.check('fail', argv)['passed'])
        self.review(result['evidence']['snapshot'], 'accept', 'bad', '--check-id', 'pass', ok=False)
        (ignored / 'fail').unlink()
        self.assertTrue(self.check('pass-later', argv)['passed'])
        self.review(result['evidence']['snapshot'], 'accept', 'good', '--check-id', 'pass-later')

    def test_running_worker_can_be_stopped_without_database_lock_or_orphan(self):
        self.init()
        self.control(child=True, sleep=True)
        process = subprocess.Popen([sys.executable, str(SCRIPTS / 'task.py'), 'run', '--room', str(self.room), '--request-id', 'stop-running'],
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            until = time.monotonic() + 5
            while not (self.root / 'child.pid').exists() and time.monotonic() < until:
                time.sleep(0.05)
            self.assertTrue((self.root / 'child.pid').exists())
            self.command('chat.py', 'stop', '--reason', 'user clicked stop')
            _, stderr = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 1, stderr)
            self.assertEqual(self.call('status')['status']['close_reason'], 'stopped: user clicked stop')
            proc = Path('/proc') / (self.root / 'child.pid').read_text() / 'stat'
            if proc.exists():
                self.assertEqual(proc.read_text().split()[2], 'Z')
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()

    def test_compaction_failure_keeps_edits_and_original_session_for_explicit_retry(self):
        self.init()
        self.control(fail=True)
        failure = self.run_worker(ok=False)
        self.assertIn('preserved', failure['error'])
        self.assertIn('42', (self.worktree / 'app.py').read_text())
        self.assertEqual(self.call('status')['status']['task_state'], 'failed')
        self.run_worker(ok=False)  # Failed request ID must never silently rerun edits.
        self.assertEqual(len(self.calls()), 1)
        self.control()
        self.run_worker('explicit-retry')
        self.assertEqual(self.calls()[0]['session'], self.calls()[1]['session'])
        self.assertIn('--resume', self.calls()[1]['args'])

    def test_different_native_session_is_not_accepted(self):
        self.init()
        self.control(wrong_session=True)
        self.run_worker(ok=False)
        self.assertEqual(self.call('status')['status']['task_state'], 'failed')

    def test_budget_extension_keeps_worktree_and_session(self):
        self.init('--attempts', '1')
        result = self.run_worker()
        self.review(result['evidence']['snapshot'], 'revise', 'revise-1')
        self.run_worker('over-budget', ok=False)
        self.call('extend', '--as', 'pi', '--request-id', 'extend-1', '--attempts', '1', '--reason', '用户要求继续修复')
        self.run_worker('run-2')
        self.assertEqual(self.calls()[0]['session'], self.calls()[1]['session'])
        self.assertEqual(self.calls()[0]['cwd'], self.calls()[1]['cwd'])

    def test_no_check_reason_allowed_and_host_cannot_be_impersonated_by_worker(self):
        self.init()
        result = self.run_worker()
        self.review(result['evidence']['snapshot'], ok=False)
        self.call('review', '--as', 'claude-worker', '--request-id', 'self-accept', '--snapshot', result['evidence']['snapshot'],
                  '--decision', 'accept', '--text-file', self.feedback, '--no-check-reason', 'skip', ok=False)
        self.review(result['evidence']['snapshot'], 'accept', 'review-1', '--no-check-reason', '人工检查此次小改动，原因记录在此')

    def test_discussion_mutations_rejected_task_view_and_export_do_not_claim_discussion_consensus(self):
        self.init()
        result = self.run_worker()
        self.command('chat.py', 'send', '--as', 'pi', '--request-id', 'bypass', '--text', 'bypass', ok=False)
        self.command('chat.py', 'join', '--as', 'pi', ok=False)
        self.command('chat.py', 'extend', '--as', 'pi', '--request-id', 'bypass', '--minutes', '5', '--reason', 'bypass', ok=False)
        self.check()
        snapshot = view.snapshot(self.room)
        self.assertEqual(snapshot['status']['mode'], 'task')
        encoded = json.dumps(snapshot)
        for secret in ('native_session_id', 'stdout_file', 'stderr_file', str(self.cli)):
            self.assertNotIn(secret, encoded)
        self.assertIn('worker claims only', encoded)
        output = self.root / 'report.md'
        self.command('chat.py', 'export', '--output', output)
        self.assertIn('任务记录', output.read_text())
        self.assertNotIn('双方已确认', output.read_text())
        self.command('chat.py', 'export', '--output', output, ok=False)

    def test_worker_cannot_change_task_git_branch(self):
        self.init()
        subprocess.check_call(['git', '-C', str(self.worktree), 'checkout', '-qb', 'wrong'])
        self.run_worker(ok=False)
        self.assertFalse(self.calls())

    def test_invalid_init_does_not_modify_source(self):
        self.init('--minutes', 'nan', ok=False)
        self.assertFalse(self.room.exists())
        self.init('--cli', 'missing-agent-meet-cli', ok=False)
        self.assertFalse(self.room.exists())
        self.assertFalse(self.calls())

    def test_stop_retains_files_and_explicit_extension_resumes(self):
        self.init()
        self.command('chat.py', 'stop', '--reason', 'user stop')
        self.run_worker(ok=False)
        self.assertFalse(self.calls())
        self.call('extend', '--as', 'pi', '--request-id', 'extend-1', '--minutes', '2', '--reason', '用户明确继续')
        self.run_worker()

    def test_timeout_kills_worker_and_ordinary_descendants(self):
        self.init()
        self.control(child=True, sleep=True)
        self.call('run', '--request-id', 'timeout', '--turn-timeout', '1', ok=False)
        pid = int((self.root / 'child.pid').read_text())
        proc = Path('/proc') / str(pid) / 'stat'
        if proc.exists():
            self.assertEqual(proc.read_text().split()[2], 'Z')  # reaped by init eventually
        self.assertEqual(self.call('status')['status']['task_state'], 'failed')
        self.assertIn('42', (self.worktree / 'app.py').read_text())

    def test_normal_completion_does_not_leave_worker_descendants(self):
        self.init()
        self.control(child=True)
        self.run_worker()
        proc = Path('/proc') / (self.root / 'child.pid').read_text() / 'stat'
        if proc.exists():
            self.assertEqual(proc.read_text().split()[2], 'Z')


if __name__ == '__main__':
    unittest.main()

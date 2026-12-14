"""Persistent FIFO for task calls sharing a native Agent session."""

import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

import chat
import peer
import processes
import runtime
import storage


def binding(room):
    import task
    with chat.database(room) as conn:
        return task.config(conn)


def lane(value):
    native = value['native_session_id']
    if not native:
        return None
    key = hashlib.sha256((value.get('backend', 'claude') + ':' + native).encode()).hexdigest()
    return runtime.control(Path.home()) / 'task-queues' / key


def web_lane(value):
    if value.get('host_ops') or not (value['session_started'] or value['init'].get('session_id')):
        return None
    return lane(value)


@contextmanager
def database(root):
    root.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(root / 'queue.sqlite', timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        with conn:
            conn.execute('''CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, origin TEXT NOT NULL, state TEXT NOT NULL,
                anchor TEXT NOT NULL, project TEXT NOT NULL, sender TEXT NOT NULL,
                title TEXT NOT NULL, intent TEXT NOT NULL, room TEXT, reason TEXT, enqueued_at REAL)''')
            if not any(column['name'] == 'enqueued_at' for column in conn.execute('PRAGMA table_info(jobs)')):
                conn.execute('BEGIN IMMEDIATE')
                if not any(column['name'] == 'enqueued_at' for column in conn.execute('PRAGMA table_info(jobs)')):
                    conn.execute('ALTER TABLE jobs ADD COLUMN enqueued_at REAL')
            yield conn
    finally:
        conn.close()


def enqueue(root, job, origin, room, value, title, intent):
    room = str(Path(room).resolve())
    encoded = json.dumps(intent, ensure_ascii=False, sort_keys=True)
    with database(root) as conn:
        conn.execute('''INSERT OR IGNORE INTO jobs
            (id,origin,state,anchor,project,sender,title,intent,enqueued_at) VALUES (?,?,'queued',?,?,?,?,?,?)''',
                     (job, origin, room, value['source'], value['main'], title, encoded, time.time()))
        row = conn.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
        if (row['origin'], row['anchor'], row['intent']) != (origin, room, encoded):
            chat.fail('任务请求已存在，请重新提交。')
        return row['state']


def queue_state(value, *, for_host=False):
    root = lane(value) if for_host else web_lane(value)
    if not root:
        return None
    with database(root) as conn:
        jobs = []
        for row in conn.execute('SELECT * FROM jobs WHERE project=? ORDER BY rowid', (value['source'],)):
            entry = {key: row[key] for key in ('id', 'origin', 'state', 'sender', 'title', 'reason')}
            entry['has_room'] = row['room'] is not None
            if for_host:
                entry['room'] = row['room']
            entry['retryable'] = (row['origin'] == 'web' and row['state'] == 'failed' and entry['has_room']
                                  and row['reason'] != CHANGED_REASON)
            jobs.append(entry)
    return {'project': Path(value['source']).name, 'jobs': jobs}


def lookup(value, job):
    root = web_lane(value)
    if root:
        with database(root) as conn:
            row = conn.execute('SELECT * FROM jobs WHERE id=? AND project=?', (job, value['source'])).fetchone()
            if row:
                return root, row
    chat.fail('当前会话中找不到这项任务。')


def set_state(root, job, state, reason=None):
    with database(root) as conn:
        conn.execute('UPDATE jobs SET state=?, reason=? WHERE id=?', (state, reason, job))


def cancel(value, job):
    root, _ = lookup(value, job)
    with database(root) as conn:
        updated = conn.execute("UPDATE jobs SET state='cancelled' WHERE id=? AND state='queued'", (job,))
        if not updated.rowcount:
            chat.fail('任务已经开始或结束。')


def validate_job_id(job):
    if not isinstance(job, str) or len(job) != 32 or any(c not in '0123456789abcdef' for c in job):
        chat.fail('无效的任务请求 ID。')


def submit(room, text, kind, snapshot, job):
    import task
    value = binding(room)
    root = web_lane(value)
    if not root:
        chat.fail('派活需要已绑定的原生会话和隔离任务权限。')
    validate_job_id(job)
    text = chat.nonempty(text, '任务内容')
    if len(text) > 6000 or kind not in ('new', 'revise') or (snapshot is not None and not isinstance(snapshot, str)):
        chat.fail('请选择任务类型，内容最多 6000 字。')
    intent = {'text': text, 'kind': kind, 'snapshot': snapshot}
    if kind == 'revise':
        with database(root) as conn:
            previous = conn.execute('SELECT intent FROM jobs WHERE id=?', (job,)).fetchone()
        if previous:
            intent['attempts'] = json.loads(previous['intent']).get('attempts')
        else:
            with chat.database(room) as conn:
                task.active(conn)
                current = task.config(conn)
                if current['state'] not in ('ready_for_review', 'blocked') or not snapshot or snapshot != current.get('snapshot'):
                    chat.fail('请查看最新任务结果后再提交返工。')
                intent['attempts'] = current['attempts']
    title = text.splitlines()[0][:90] if kind == 'new' else '继续修改 · ' + value['spec']['title']
    state = enqueue(root, job, 'web', room, value, title, intent)
    if state == 'queued':
        kick(room)
    return {'id': job, 'state': state}


def retry(value, previous, job):
    import task
    validate_job_id(job)
    root, row = lookup(value, previous)
    if (row['origin'] != 'web' or row['state'] != 'failed' or not row['room'] or
            row['reason'] == CHANGED_REASON):
        chat.fail('请先查看任务最新结果。')
    with chat.database(row['room']) as conn:
        current = task.config(conn)
        task.active(conn)
        last_call = conn.execute("SELECT request_id FROM task_calls WHERE kind='run' ORDER BY rowid DESC LIMIT 1").fetchone()
        if current['state'] != 'ready' and (current['state'] != 'failed' or not last_call or last_call[0] != 'web-' + previous):
            chat.fail('任务已有新的执行记录，请查看最新结果。')
    intent = {'kind': 'retry', 'attempts': current['attempts']}
    state = enqueue(root, job, 'web', row['room'], current, '重试 · ' + current['spec']['title'], intent)
    if state == 'queued':
        kick(row['room'])
    return {'id': job, 'state': state}


def kick(room):
    root = web_lane(binding(room))
    if not root:
        return
    with database(root) as conn:
        conn.execute('BEGIN IMMEDIATE')
        pending = conn.execute("SELECT 1 FROM jobs WHERE origin='web' AND state IN ('queued','running') LIMIT 1").fetchone()
        if not pending:
            return
        try:
            with peer.participant_lock(root / 'pump'):
                pass
        except peer.AlreadyRunning:
            return
        with (root / 'runner.log').open('ab') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(Path(room).resolve())],
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                       **processes.launch_options(background=True))
            threading.Thread(target=process.wait, daemon=True).start()


def claim(root, cli_job=None):
    # Called under the dispatch lock, which outlives the process running the agent.
    with database(root) as conn:
        conn.execute("""UPDATE jobs SET state='interrupted', reason='执行中断，请检查工作副本和原会话。'
                        WHERE state='running'""")
        for row in conn.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY rowid").fetchall():
            if row['origin'] == 'cli' and row['id'] != cli_job:
                try:
                    with peer.participant_lock(root / 'cli' / row['id']):
                        conn.execute("UPDATE jobs SET state='interrupted', reason='发起端已退出。' WHERE id=?", (row['id'],))
                except peer.AlreadyRunning:
                    return None
                continue
            if cli_job is not None and row['id'] != cli_job:
                return None
            conn.execute("UPDATE jobs SET state='running',reason=NULL WHERE id=?", (row['id'],))
            return {**row, 'dequeued_at': time.time()}
    return None


CHANGED_REASON = '任务结果已更新，请查看最新结果后再提交。'


def retry_before_call(root, row, execute):
    import task
    try:
        receipt = execute()
    except task.SessionBusy:
        # Only the Agent-Meet native-session lock is classified as retryable.
        # An arbitrary CLI error may have occurred after the worker made edits.
        set_state(root, row['id'], 'queued', '等待已启动的 Agent-Meet 调用释放会话。')
        return None
    except task.ResultChanged:
        set_state(root, row['id'], 'failed', CHANGED_REASON)
        raise
    except (Exception, KeyboardInterrupt):
        set_state(root, row['id'], 'failed', '执行未完成，请检查任务记录和原会话。')
        raise
    set_state(root, row['id'], receipt['status']['task_state'])
    return receipt


def run_cli(args):
    import task
    value = binding(args.room)
    root = lane(value)
    if not root:
        return task.run_direct(args)
    with chat.database(args.room) as conn:
        prior = conn.execute('SELECT 1 FROM task_calls WHERE request_id=?', (args.request_id,)).fetchone()
    if prior:
        return task.run_direct(args)
    job = uuid.uuid4().hex
    with peer.participant_lock(root / 'cli' / job):
        enqueue(root, job, 'cli', args.room, value, value['spec']['title'], {'request_id': args.request_id})
        with database(root) as conn:
            conn.execute('UPDATE jobs SET room=anchor WHERE id=?', (job,))
        try:
            if web_lane(value):
                kick(args.room)
            while True:
                with database(root) as conn:
                    current = conn.execute('SELECT state FROM jobs WHERE id=?', (job,)).fetchone()[0]
                if current == 'cancelled':
                    chat.fail('任务已从队列取消。')
                with chat.database(args.room) as conn:
                    task.active(conn)
                try:
                    with peer.participant_lock(root / 'dispatch'):
                        row = claim(root, job)
                        if row:
                            run_args = argparse.Namespace(**{**vars(args), 'enqueued_at': row['enqueued_at'],
                                                              'dequeued_at': row['dequeued_at']})
                            result = retry_before_call(root, row, lambda: task.run_direct(run_args))
                            if result is not None:
                                return result
                except peer.AlreadyRunning:
                    with database(root) as conn:
                        if conn.execute('SELECT state FROM jobs WHERE id=?', (job,)).fetchone()[0] == 'failed':
                            raise
                time.sleep(0.25)
        finally:
            with database(root) as conn:
                conn.execute("UPDATE jobs SET state='interrupted' WHERE id=? AND state='queued'", (job,))


def execute_web(root, row):
    import task
    intent = json.loads(row['intent'])
    value = binding(row['anchor'])
    if web_lane(value) != root or value['source'] != row['project']:
        chat.fail('任务会话绑定已改变。')
    room = row['anchor']
    if intent['kind'] == 'new':
        folder = storage.managed_root(value['source']) / ('web-' + row['id'])
        storage._mkdir_managed(folder, exist_ok=True)
        room = str(folder / 'discussion.sqlite')
        spec = folder / 'task.json'
        peer.write_json(spec, {'title': row['title'], 'instructions': intent['text'],
                               'context': 'This task was submitted from the local Agent-Meet page. Resume the bound conversation.',
                               'constraints': ['Keep changes in the assigned worktree.'],
                               'acceptance_criteria': ['Address the submitted instruction and report verifiable results.']})
        task.init(argparse.Namespace(room=room, cwd=value['source'], main=value['main'], task_file=spec,
                                     backend=value.get('backend', 'claude'), cli=value['cli'], model=value['model'],
                                     session_id=value['native_session_id'], minutes=value['init']['minutes'],
                                     attempts=value['max_attempts']))
    with database(root) as conn:
        conn.execute('UPDATE jobs SET room=? WHERE id=?', (room, row['id']))
    return task.run_direct(argparse.Namespace(room=room, request_id='web-' + row['id'], turn_timeout=900,
                                             enqueued_at=row['enqueued_at'], dequeued_at=row['dequeued_at'],
                                             web_feedback=intent if intent['kind'] == 'revise' else None,
                                             retry_attempts=intent['attempts'] if intent['kind'] == 'retry' else None))


def serve(room):
    root = web_lane(binding(room))
    if not root:
        return
    with ExitStack() as pump:
        try:
            pump.enter_context(peer.participant_lock(root / 'pump'))
        except peer.AlreadyRunning:
            return
        while True:
            try:
                with peer.participant_lock(root / 'dispatch'):
                    row = claim(root)
                    if row:
                        try:
                            retry_before_call(root, row, lambda: execute_web(root, row))
                        except Exception as exc:
                            print(str(exc), file=sys.stderr, flush=True)
            except peer.AlreadyRunning:
                pass
            with database(root) as conn:
                # Release before a concurrent enqueue commits so its launcher sees an idle pump.
                conn.execute('BEGIN IMMEDIATE')
                pending = conn.execute("SELECT 1 FROM jobs WHERE origin='web' AND state='queued' LIMIT 1").fetchone()
                if not pending:
                    pump.close()
                    return
            time.sleep(0.25)


if __name__ == '__main__':
    sys.modules['taskqueue'] = sys.modules[__name__]
    serve(sys.argv[1])

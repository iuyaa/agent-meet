// Optional browser check. All worker output uses the simulated CLI from test_task.py.
const { chromium } = require('playwright');
const { execFile, execFileSync } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { promisify } = require('node:util');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const assert = require('node:assert/strict');
const python = process.env.PYTHON || 'python3';
const scripts = path.resolve(__dirname, '../scripts');
const root = fs.mkdtempSync(path.join(os.tmpdir(), 'agent-meet-task-browser-'));
const project = path.join(root, 'project');
const room = path.join(project, '.agent-meet', 'demo', 'discussion.sqlite');
const cli = path.join(root, 'fake-claude');
function command(script, action, ...args) {
  return JSON.parse(
    execFileSync(python, [path.join(scripts, script), action, '--room', room, ...args], {
      encoding: 'utf8',
    }),
  );
}
function git(...args) {
  return execFileSync('git', ['-C', project, ...args], { encoding: 'utf8' });
}
let browser;
(async () => {
  fs.mkdirSync(project);
  git('init', '-q');
  git('config', 'user.name', 'Browser Test');
  git('config', 'user.email', 'browser@test.invalid');
  fs.writeFileSync(path.join(project, 'app.py'), 'def answer():\n    return 0\n');
  fs.writeFileSync(path.join(project, '.gitignore'), '__pycache__/\n');
  git('add', '.');
  git('commit', '-qm', 'initial');
  const fake = execFileSync(
    python,
    [
      '-c',
      'import sys; sys.path.insert(0, sys.argv[1]); from test_task import FAKE; print(FAKE)',
      __dirname,
    ],
    { encoding: 'utf8' },
  );
  fs.writeFileSync(cli, fake, { mode: 0o755 });
  const session = randomUUID();
  process.env.CLAUDE_CONFIG_DIR = path.join(root, 'claude-config');
  const nativeProject = path.join(process.env.CLAUDE_CONFIG_DIR, 'projects', 'project');
  fs.mkdirSync(nativeProject, { recursive: true });
  const oldMessage = { type: 'user', sessionId: session, message: { role: 'user', content: 'Earlier native conversation' } };
  fs.writeFileSync(path.join(nativeProject, session + '.jsonl'), JSON.stringify(oldMessage) + '\n');
  fs.writeFileSync(path.join(root, 'control.json'), JSON.stringify({ native_project: nativeProject }));
  const specFile = path.join(root, 'task.json');
  fs.writeFileSync(
    specFile,
    JSON.stringify({
      title: '任务演示：修复答案并验收',
      instructions: '让 **answer()** 返回 42，补上回归测试。',
      context: '沿用原主持人的约束与判断。',
      constraints: ['保留原项目改动'],
      acceptance_criteria: ['返回 42', '测试通过'],
    }),
  );
  command(
    'task.py',
    'init',
    '--cwd',
    project,
    '--main',
    'pi',
    '--task-file',
    specFile,
    '--cli',
    cli,
    '--session-id',
    session,
  );
  const started = command('view.py', 'start');
  browser = await chromium.launch({
    headless: true,
    executablePath: process.env.CHROMIUM || '/usr/bin/chromium',
    args: ['--no-sandbox'],
  });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 1080 },
    acceptDownloads: true,
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(started.url);
  await page.waitForFunction(() => document.getElementById('phase').textContent === '待执行');
  assert.match(await page.locator('#assessment').innerText(), /返回 42/);
  const hold = path.join(root, 'hold-worker');
  fs.writeFileSync(hold, '');
  const run = promisify(execFile)(python, [path.join(scripts, 'task.py'), 'run', '--room', room,
    '--request-id', 'run-1', '--turn-timeout', '20'], { encoding: 'utf8' });
  // Capture a process error even if the progress assertion fails first.
  const completed = run.catch((error) => ({ error }));
  try {
    await page.waitForFunction(() =>
      /CLI 已启动，等待首次输出.*已运行/.test(document.getElementById('activity').textContent),
      undefined, { timeout: 5000 },
    );
    const entries = page.locator('#transcript-entries');
    await entries.getByText('Live session transcript').waitFor({ timeout: 5000 });
    await page.locator('#task-call-summary').getByText(/claude-fixture · 本轮会话/).waitFor({ timeout: 5000 });
    assert.doesNotMatch(await entries.innerText(), /Earlier native conversation/);
    await page.locator('#transcript-history').click();
    await entries.getByText('Earlier native conversation').waitFor({ timeout: 5000 });
    await page.locator('#transcript-current').click();
    await entries.getByText('Live session transcript').waitFor({ timeout: 5000 });
    const card = entries.locator('.transcript-tool');
    await card.getByText('执行中').waitFor({ timeout: 5000 });
    assert.match(await card.innerText(), /运行命令/);
    await card.click();
    await entries.getByText('printf fixture', { exact: true }).waitFor({ timeout: 5000 });
  } finally {
    fs.unlinkSync(hold);
  }
  const { stdout, error } = await completed;
  if (error) throw error;
  const first = JSON.parse(stdout);
  assert.equal(first.run_metrics.usage.output, 5);
  assert.equal(first.run_metrics.model.value, 'claude-fixture');
  await page.waitForFunction(
    () => document.getElementById('phase').textContent === '等待主持人验收',
  );
  const tool = page.locator('#transcript-entries .transcript-tool');
  await tool.getByText('已完成').waitFor();
  assert.match(await page.locator('#task-call-summary').innerText(), /输入 Token\s+12/);
  await page.locator('#task-call-details summary').click();
  assert.match(await page.locator('#task-call-fields').innerText(), /dontAsk/);
  assert.match(await page.locator('#task-call-fields').innerText(), /本次调用上限\s+20 秒/);
  assert.equal(await tool.count(), 1);
  const output = page.locator('#transcript-entries .transcript-command-body');
  await output.getByText('<b>fixture stdout</b>', { exact: true }).waitFor();
  assert.equal(await output.locator('b').count(), 0);
  await page.locator('#transcript-heading').click();
  assert.match(await page.locator('#transcript-heading').innerText(), /执行过程 · 1 步 · \d\d:\d\d/);
  await page.locator('#transcript-heading').click();
  await page.locator('#expand-all').click();
  assert.equal(await page.locator('.task_result strong').first().innerText(), '实现');
  assert.match(await page.locator('.task_result').innerText(), /尚非宿主验证/);
  assert.match(await page.locator('#outcome').innerText(), /test_app.py/);
  await page.locator('.task_result .message-toggle').click();
  await page.reload();
  await page.waitForSelector('.task_result');
  await tool.getByText('已完成').waitFor();
  assert.equal(await tool.count(), 1);
  assert.equal(await page.locator('.task_result .message-body').isVisible(), false);
  const argvFile = path.join(root, 'check.json');
  fs.writeFileSync(argvFile, JSON.stringify([python, '-m', 'unittest', '-v']));
  command('task.py', 'check', '--as', 'pi', '--request-id', 'check-1', '--command-file', argvFile);
  await page.waitForSelector('.task_check');
  await page.locator('#expand-all').click();
  assert.match(await page.locator('.task_check').innerText(), /检查通过/);
  const feedback = path.join(root, 'feedback.txt');
  fs.writeFileSync(feedback, '已检查差异与测试，接受这次实现。');
  command(
    'task.py',
    'review',
    '--as',
    'pi',
    '--request-id',
    'accept-1',
    '--decision',
    'accept',
    '--snapshot',
    first.evidence.snapshot,
    '--text-file',
    feedback,
    '--check-id',
    'check-1',
  );
  await page.waitForFunction(() => document.getElementById('phase').textContent === '验收通过');
  assert.match(await page.locator('#activity').innerText(), /仍在隔离工作副本/);
  assert.match(fs.readFileSync(path.join(project, 'app.py'), 'utf8'), /return 0/);
  command('task.py', 'apply', '--as', 'pi', '--request-id', 'apply-1');
  await page.waitForFunction(
    () => document.getElementById('phase').textContent === '已应用到原项目',
  );
  const downloaded = page.waitForEvent('download');
  await page.locator('#export').click();
  const download = await downloaded;
  const exported = path.join(root, 'export.md');
  await download.saveAs(exported);
  assert.match(fs.readFileSync(exported, 'utf8'), /task_applied/);
  const snapshot = await page.evaluate(async () =>
    (
      await fetch('/api/state', {
        headers: { Authorization: 'Bearer ' + sessionStorage.getItem('agent-chat-token') },
      })
    ).json(),
  );
  assert(!JSON.stringify(snapshot).includes('native_session_id'));
  assert(!JSON.stringify(snapshot).includes('stdout_file'));
  await page.locator('#task-text').fill('用网页提交一项独立任务');
  await page.locator('#task-submit').click();
  const webJob = page.locator('.task-queue-item').filter({ hasText: '用网页提交一项独立任务' });
  await webJob.getByText(/你 · 网页 → Claude · 待验收/).waitFor();
  await webJob.getByRole('button', { name: '查看任务' }).click();
  await page.getByRole('heading', { name: '用网页提交一项独立任务' }).waitFor();
  assert.equal(await page.locator('#task-kind option[value="revise"]').isEnabled(), true);
  await page.locator('#task-kind').selectOption('revise');
  await page.locator('#task-text').fill('继续检查输入为空的情况');
  await page.locator('#task-submit').click();
  const rework = page.locator('.task-queue-item').filter({ hasText: '继续修改 · 用网页提交一项独立任务' });
  await rework.getByText(/你 · 网页 → Claude · 待验收/).waitFor();
  await page.reload();
  await page.getByRole('heading', { name: '用网页提交一项独立任务' }).waitFor();
  await page.locator('#task-back').click();
  await page.getByRole('heading', { name: '任务演示：修复答案并验收' }).waitFor();
  const calls = fs.readFileSync(path.join(root, 'calls.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
  assert.equal(calls.length, 3);
  assert.equal(calls[0].session, calls[1].session);
  assert.equal(calls[1].session, calls[2].session);
  assert.notEqual(calls[0].cwd, calls[1].cwd);
  assert.equal(calls[1].cwd, calls[2].cwd);
  if (process.argv[2])
    await page.screenshot({ path: path.resolve(process.argv[2]), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.deepEqual(errors, []);
  console.log(
    'Task browser checks passed: live progress, native transcript, session history, submissions, revisions, reload, Markdown, checks, export, privacy, and mobile layout.',
  );
})()
  .finally(async () => {
    try {
      command('view.py', 'close');
    } catch (_) {}
    if (browser) await browser.close();
    fs.rmSync(root, { recursive: true, force: true });
  })
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });

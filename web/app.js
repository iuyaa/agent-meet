'use strict';
function engineName(backend) {
  return (
    {
      codex: 'Codex',
      claude: 'Claude',
      pi: 'pi',
      opencode: 'OpenCode',
      dsh: 'DeepSeek Harness',
      qwen: 'Qwen Code',
      zcode: 'ZCode',
      hermes: 'Hermes Agent',
      qoder: 'Qoder',
      antigravity: 'Antigravity',
    }[backend] || backend
  );
}

const $ = (id) => document.getElementById(id);
// Theme toggle (light/dark) persisted in localStorage
(function initTheme() {
  const saved = localStorage.getItem('agent-meet-theme');
  const preferred =
    saved || (window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.dataset.theme = preferred;
  const syncBtn = () => {
    const btn = $('theme-toggle');
    if (!btn) return;
    const dark = document.documentElement.dataset.theme === 'dark';
    btn.textContent = dark ? '☀ 亮色' : '◐ 暗色';
  };
  syncBtn();
  $('theme-toggle')?.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem('agent-meet-theme', next);
    } catch (_) {}
    syncBtn();
  });
})();

function formatElapsed(isoTime, end = Date.now()) {
  const start = Date.parse(isoTime);
  if (!Number.isFinite(start)) return '';
  const secs = Math.max(0, Math.floor((end - start) / 1000));
  const m = String(Math.floor(secs / 60)).padStart(2, '0');
  const s = String(secs % 60).padStart(2, '0');
  return `${m}:${s}`;
}

function attachCopyButton(pre) {
  if (pre.parentElement?.classList.contains('code-wrap')) return;
  const wrap = node('div', undefined, 'code-wrap');
  const btn = node('button', '复制', 'copy-btn');
  btn.type = 'button';
  btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(pre.textContent || '');
      btn.textContent = '已复制';
      setTimeout(() => {
        btn.textContent = '复制';
      }, 1500);
    } catch (_) {
      btn.textContent = '复制失败';
    }
  });
  pre.replaceWith(wrap);
  wrap.append(pre, btn);
}

function fileChips(parent, title, files) {
  if (title) parent.append(node('h3', title));
  if (!files || !files.length) {
    parent.append(node('p', '无改动文件', 'muted'));
    return;
  }
  const wrap = node('div', undefined, 'file-chips');
  files.forEach((f) => wrap.append(node('span', f, 'file-chip')));
  parent.append(wrap);
}

function checklist(parent, title, items, checked = false) {
  if (title) parent.append(node('h3', title));
  if (!items || !items.length) {
    parent.append(node('p', '未提供', 'muted'));
    return;
  }
  const ul = node('ul', undefined, 'checklist' + (checked ? ' done' : ''));
  items.forEach((item) => {
    const li = node('li');
    li.append(node('span', checked ? '✓' : '', 'check-box'), markdown(item));
    ul.append(li);
  });
  parent.append(ul);
}

const fragment = location.hash.slice(1);
if (/^[A-Za-z0-9_-]{40,}$/.test(fragment)) {
  sessionStorage.setItem('agent-chat-token', fragment);
  history.replaceState(null, '', location.pathname + location.search);
}
const token = sessionStorage.getItem('agent-chat-token') || '';
let lastEvents = '',
  lastBriefing = '',
  lastOutcome = '',
  lastRoster = '',
  lastWork = '',
  lastAssessment = '',
  stopped = false;
let foldState;
try {
  foldState = JSON.parse(sessionStorage.getItem('agent-chat-folds'));
} catch (_) {}
if (!foldState || typeof foldState !== 'object') foldState = {};
foldState.events ||= {};
foldState.details ||= {};
function saveFolds() {
  try {
    sessionStorage.setItem('agent-chat-folds', JSON.stringify(foldState));
  } catch (_) {}
}
function foldMessage(article, collapsed) {
  article.querySelector('.message-body').hidden = collapsed;
  article.querySelector('.message-preview').hidden = !collapsed;
  const button = article.querySelector('.message-toggle');
  button.textContent = collapsed ? '展开' : '折叠';
  button.setAttribute('aria-expanded', String(!collapsed));
  article.classList.toggle('collapsed', collapsed);
}
function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function escapeHTML(text) {
  return text.replace(
    /[&<>"']/g,
    (char) =>
      ({
        '&': '&amp;',
        '<': '&lt;',
        '>': '&gt;',
        '"': '&quot;',
        "'": '&#39;',
      })[char],
  );
}
const markdownParser = new marked.Marked({
  gfm: true,
  breaks: true,
  renderer: {
    // Raw HTML remains visible text. Images become links, avoiding automatic remote requests.
    html: ({ text }) => escapeHTML(text),
    image: ({ href, text }) =>
      `<a href="${escapeHTML(href)}">图片：${escapeHTML(text || '查看图片')}</a>`,
    checkbox: ({ checked }) => (checked ? '☑ ' : '☐ '),
  },
});
function markdown(text, cls = '') {
  const el = node('div', undefined, 'markdown ' + cls);
  try {
    const fragment = DOMPurify.sanitize(markdownParser.parse(String(text)), {
      ALLOWED_TAGS: [
        'p',
        'br',
        'hr',
        'h1',
        'h2',
        'h3',
        'h4',
        'h5',
        'h6',
        'strong',
        'em',
        'del',
        'code',
        'pre',
        'blockquote',
        'ul',
        'ol',
        'li',
        'a',
        'table',
        'thead',
        'tbody',
        'tr',
        'th',
        'td',
      ],
      ALLOWED_ATTR: ['href', 'title', 'class', 'start', 'align'],
      ALLOW_DATA_ATTR: false,
      ALLOW_ARIA_ATTR: false,
      RETURN_DOM_FRAGMENT: true,
    });
    el.append(fragment);
    for (const link of el.querySelectorAll('a')) {
      const href = link.getAttribute('href') || '';
      if (/^#event-\d+$/.test(href)) continue;
      let protocol;
      try {
        protocol = new URL(href).protocol;
      } catch (_) {
        /* Not an absolute URL. */
      }
      if (!['https:', 'http:', 'mailto:'].includes(protocol)) {
        link.removeAttribute('href');
      } else {
        link.setAttribute('rel', 'noopener noreferrer');
        link.setAttribute('target', '_blank');
      }
    }
    for (const table of el.querySelectorAll('table')) {
      const scroll = node('div', undefined, 'table-scroll');
      scroll.tabIndex = 0;
      scroll.setAttribute('role', 'region');
      scroll.setAttribute('aria-label', '表格，可横向滚动');
      table.replaceWith(scroll);
      scroll.append(table);
    }
    for (const pre of el.querySelectorAll('pre')) {
      attachCopyButton(pre);
    }
  } catch (_) {
    // Rendering failures must not hide an agent's message or interrupt the discussion.
    el.textContent = String(text);
    el.classList.add('plain-fallback');
  }
  return el;
}
async function api(path, method = 'GET', body) {
  const headers = { Authorization: 'Bearer ' + token };
  if (body) headers['Content-Type'] = 'application/json';
  const response = await fetch(path, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    cache: 'no-store',
  });
  if (!response.ok) {
    if (response.status === 401) throw new Error('请使用启动命令返回的完整本地链接打开页面。');
    const error = await response.json();
    throw new Error(error.error || '无法读取讨论记录');
  }
  return response;
}
function list(parent, title, items) {
  parent.append(node('h3', title));
  if (!items || !items.length) {
    parent.append(node('p', '未提供', 'muted'));
    return;
  }
  const ul = node('ul');
  items.forEach((item) => {
    const li = node('li');
    li.append(markdown(item));
    ul.append(li);
  });
  parent.append(ul);
}
function conclusion(body) {
  const el = node('div', undefined, 'structured');
  el.append(markdown(body.summary, 'summary'));
  list(el, '共识', body.agreements);
  list(el, '保留分歧', body.disagreements);
  list(el, '待验证', body.open_questions);
  const refs = node('div', '依据消息', 'evidence');
  body.evidence_message_ids.forEach((id) => {
    const a = node('a', '#' + id);
    a.href = '#event-' + id;
    refs.append(a);
  });
  el.append(refs);
  return el;
}
function reviewResolutions(body) {
  const el = node('div', undefined, 'review-resolutions');
  const labels = {
    incorporated: '已采纳',
    already_covered: '原文已覆盖',
    not_adopted: '未采纳',
    follow_up: '后续验证',
  };
  el.append(node('h3', '最后审核意见处理'));
  for (const item of body.resolutions) {
    el.append(
      node('h4', '#' + item.review_id + ' · ' + labels[item.disposition]),
      markdown(item.point),
      markdown(item.resolution),
    );
  }
  if (body.change_type === 'clarification')
    el.append(node('p', '基于已审核草案补充说明；主持人整理后的措辞未再次送审。', 'muted'));
  return el;
}
function assessmentView(value) {
  const el = node('div', undefined, 'structured');
  el.append(
    node(
      'span',
      value.decision === 'conclude' ? '可以总结' : '建议继续讨论',
      'outcome-status ' + (value.decision === 'conclude' ? '' : 'unconfirmed'),
    ),
    markdown(value.reason),
  );
  for (const [key, title] of [
    ['blocking_questions', '关键缺口'],
    ['accepted_uncertainties', '明确保留的不确定性'],
    ['next_steps', '下一步'],
  ]) {
    if (value[key].length) list(el, title, value[key]);
  }
  return el;
}
function message(event, data) {
  const role = data.roles?.find((role) => role.id === event.sender);
  const reviewer = role ? event.sender !== data.main : event.sender === data.reviewer;
  const isTask = data.status.mode === 'task';
  const worker = engineName(data.status.backend || 'claude');
  // Compact single-line milestone row for lightweight task lifecycle events
  if (
    isTask &&
    ((event.kind === 'task_started' && !event.body.feedback) || event.kind === 'task_applied')
  ) {
    const el = node('article', undefined, 'message milestone ' + event.kind);
    el.id = 'event-' + event.id;
    const isApplied = event.kind === 'task_applied';
    el.append(node('div', isApplied ? '✓' : '▶', 'avatar'));
    const bar = node('div', undefined, 'milestone-bar ' + (isApplied ? 'ok' : 'info'));
    bar.append(
      node('span', isApplied ? '已合回主仓' : '开始执行', 'milestone-badge'),
      node(
        'span',
        isApplied
          ? `已应用 ${(event.body.changed_files || []).length} 个变更文件到原项目`
          : `第 ${event.body.attempt} 次尝试 · ${worker} 启动中`,
        'milestone-text',
      ),
    );
    const meta = node('span', undefined, 'milestone-meta');
    const time = node(
      'time',
      new Date(event.created).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
    );
    time.dateTime = event.created;
    time.title = new Date(event.created).toLocaleString();
    const id = node('a', '#' + event.id, 'event-id');
    id.href = '#event-' + event.id;
    meta.append(time, id);
    bar.append(meta);
    el.append(bar);
    return el;
  }
  const el = node('article', undefined, 'message ' + (reviewer ? 'reviewer ' : '') + event.kind);
  el.id = 'event-' + event.id;
  el.append(
    node('div', role ? role.title.charAt(0) : event.sender.charAt(0).toUpperCase(), 'avatar'),
  );
  const content = node('div');
  const meta = node('div', undefined, 'message-meta');
  const name = isTask && reviewer ? worker : role ? role.title : engineName(event.sender);
  meta.append(
    node('span', name, 'sender'),
    node(
      'span',
      isTask
        ? reviewer
          ? '任务执行者'
          : '原会话主持'
        : role
          ? role.backend === 'existing'
            ? '当前会话'
            : engineName(role.backend)
          : reviewer
            ? '讨论伙伴'
            : '主参与者',
      'role',
    ),
  );
  if (event.round_index) meta.append(node('span', '第 ' + event.round_index + ' 轮', 'round-tag'));
  const time = node(
    'time',
    new Date(event.created).toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
    }),
    'time',
  );
  time.dateTime = event.created;
  time.title = new Date(event.created).toLocaleString();
  const id = node('a', '#' + event.id, 'event-id');
  id.href = '#event-' + event.id;
  meta.append(time, id);
  content.append(meta);
  const bubble = node('div', undefined, 'bubble');
  const body = node('div', undefined, 'message-body');
  body.id = 'body-' + event.id;
  if (event.kind.startsWith('task_')) {
    body.append(taskEvent(event, engineName(data.status.backend || 'claude')));
  } else if (event.kind.startsWith('meeting_')) {
    body.append(meetingEvent(event, data.roles));
  } else if (event.kind === 'finalization') {
    const historical = data.status.latest_finalization?.id !== event.id;
    body.append(
      node('div', historical ? '历史最终结论' : '最终结论 · 已处理最后审核意见', 'proposal-label'),
      conclusion(event.body.conclusion),
      reviewResolutions(event.body),
    );
  } else if (event.kind === 'assessment') {
    body.append(
      node('div', '主持人结束前评估', 'decision-label'),
      assessmentView(event.body.assessment),
    );
  } else if (event.kind === 'extension') {
    body.append(
      node('span', '已追加讨论 · 第 ' + event.body.epoch + ' 次续聊', 'decision-label'),
      node(
        'p',
        '追加 ' + event.body.added_rounds + ' 轮 · 延长 ' + event.body.added_minutes + ' 分钟',
      ),
      markdown(event.body.reason),
    );
    if (event.body.previous_proposal_id)
      body.append(
        node(
          'p',
          '旧草案 #' + event.body.previous_proposal_id + ' 及审核保留为历史，本次继续后重新评估。',
          'muted',
        ),
      );
  } else if (event.kind === 'proposal') {
    const reviews = data.events.filter(
      (item) => item.kind === 'review' && item.reply_to === event.id,
    );
    const review = reviews[0];
    const label =
      data.status.mode === 'group'
        ? reviews.some((r) => r.body.decision === 'reject')
          ? '有角色提出异议'
          : reviews.length === data.roles.length - 1
            ? '全体已确认记录'
            : '审核 ' + reviews.length + ' / ' + (data.roles.length - 1)
        : review
          ? review.body.decision === 'accept'
            ? '已确认记录'
            : '对方提出异议'
          : data.status.phase === 'closed'
            ? '尚未确认'
            : '等待对方审核';
    const historical = data.status.latest_extension && event.id < data.status.latest_extension.id;
    body.append(
      node(
        'span',
        historical
          ? '历史草案 · 已进入追加讨论'
          : '结论草案 · ' +
              (data.status.finalization_required &&
              data.status.latest_proposal?.id === event.id &&
              data.status.finalization_status === 'pending'
                ? '已审核，待主持人处理最后意见'
                : label),
        'proposal-label',
      ),
      conclusion(event.body),
    );
  } else if (event.kind === 'review') {
    const accepted = event.body.decision === 'accept';
    body.append(
      node(
        'span',
        accepted ? '✓ 已确认记录准确' : '提出异议 · 需要修订',
        'review-label ' + (accepted ? '' : 'rejected'),
      ),
      markdown(event.body.comment),
    );
  } else if (data.briefing && event.request_id === 'consult-opening') {
    body.append(
      node('div', '带入本次讨论的上下文', 'opening-label'),
      markdown(data.briefing.current_view, 'opening-view'),
    );
    const details = node('details');
    details.append(node('summary', '查看完整开场简报'), markdown(event.body, 'full-brief'));
    body.append(details);
  } else {
    body.append(markdown(event.body));
  }
  const preview = node(
    'div',
    (event.kind === 'task_created' ? '初始任务规格已同步到右侧栏 · 点击展开全文' : body.textContent.trim().slice(0, 180) + (body.textContent.length > 180 ? '…' : '')),
    'message-preview',
  );
  preview.addEventListener('click', () => {
    foldState.events[event.id] = false;
    foldMessage(el, false);
    saveFolds();
  });
  const toggle = node('button', '折叠', 'message-toggle');
  toggle.type = 'button';
  toggle.setAttribute('aria-controls', body.id);
  toggle.addEventListener('click', () => {
    const collapsed = !body.hidden;
    foldState.events[event.id] = collapsed;
    foldMessage(el, collapsed);
    saveFolds();
  });
  meta.insertBefore(toggle, time);
  for (const [index, details] of [...body.querySelectorAll('details')].entries()) {
    const key = event.id + ':' + index;
    details.open = Boolean(foldState.details[key]);
    details.addEventListener('toggle', () => {
      foldState.details[key] = details.open;
      saveFolds();
    });
  }
  bubble.append(preview, body);
  content.append(bubble);
  el.append(content);
  const long =
    event.kind === 'task_created' ||
    JSON.stringify(event.body).length > 1200 ||
    String(event.body).split('\n').length > 18;
  foldMessage(
    el,
    foldState.events[event.id] ?? (foldState.mode ? foldState.mode === 'collapsed' : long),
  );
  return el;
}
const workStates = {
  assigned: '待执行', running: '执行中', ready_for_review: '待验收', blocked: '受阻',
  failed: '执行失败', changes_requested: '待返工', accepted: '已验收', cancelled: '已取消',
};

function eventLink(id, label = '#' + id) {
  const link = node('a', label);
  link.href = '#event-' + id;
  return link;
}

function meetingEvent(event, roles) {
  const body = event.body;
  const labels = {
    meeting_invite: '邀请加入', meeting_assignment: '分派任务', meeting_started: '开始执行',
    meeting_result: '提交任务结果', meeting_failed: '任务执行失败', meeting_review: '任务审核',
    meeting_cancelled: '取消任务', meeting_check: '任务检查', meeting_applied: '应用变更', meeting_extended: '追加任务预算',
  };
  const title = body.role?.title || body.task_id;
  const content = node('div');
  content.append(node('div', labels[event.kind] + ' · ' + title, 'proposal-label'));
  if (body.spec) {
    const assignee = roles.find((role) => role.id === body.assignee)?.title || body.assignee;
    const taskType = body.web_search ? '公开网页查证' : body.type === 'readonly' ? '只读任务' : '实现任务';
    content.append(node('p', assignee + ' · ' + taskType),
      node('strong', body.spec.title), markdown(body.spec.instructions), markdown(body.spec.context));
    list(content, '约束', body.spec.constraints);
    list(content, '验收标准', body.spec.acceptance_criteria);
  }
  if (body.context) content.append(markdown(body.context));
  if (body.summary) content.append(markdown(body.summary));
  if (body.comment || body.reason) content.append(markdown(body.comment || body.reason));
  if (body.state && !body.spec) content.append(node('p', workStates[body.state], 'muted'));
  if (body.result_id) content.append(eventLink(body.result_id, '查看审核结果所依据的提交'));
  if (body.evidence_event_ids?.length) {
    const evidence = node('p', '会议依据 ');
    for (const id of body.evidence_event_ids) evidence.append(eventLink(id), ' ');
    content.append(evidence);
  }
  if (event.kind === 'meeting_check') content.append(node('p', body.passed ? '通过' : '未通过'));
  if (body.changed_files?.length) list(content, '变更文件', body.changed_files);
  if (body.worker_tests?.length) list(content, '执行者报告的测试', body.worker_tests);
  if (body.remaining_issues?.length) list(content, '待解决问题', body.remaining_issues);
  return content;
}

function renderMeetingWork(data) {
  const items = data.status.work_items || [];
  const signature = JSON.stringify([items, data.roles]);
  if (signature === lastWork) return;
  $('work-panel').hidden = !items.length;
  $('work-list').replaceChildren(...items.map((item) => {
    const row = node('div', undefined, 'role-card');
    const assignee = data.roles.find((role) => role.id === item.assignee)?.title || item.assignee;
    row.append(node('strong', item.title), node('span', assignee + ' · ' + (item.applied ? '已应用' : workStates[item.state])),
      eventLink(item.result_id || item.event_id, item.result_id ? '查看任务结果' : '查看任务记录'));
    return row;
  }));
  lastWork = signature;
}

function taskEvent(event, worker) {
  const b = event.body;
  const el = node('div', undefined, 'structured');
  const labels = {
    created: '任务要求',
    started: '开始执行',
    result: worker + ' 提交结果',
    check: '主持人检查',
    review: '主持人验收',
    applied: '已应用到原项目',
    failed: '调用未完成',
    extended: '追加任务预算',
  };
  if (event.kind === 'task_result') {
    const header = node('div', undefined, 'card-header-row');
    const isBlocked = b.worker_report.status === 'blocked';
    header.append(
      node('span', labels.result, 'status-badge info'),
      node(
        'span',
        isBlocked ? '受阻 · 需宿主介入' : '待宿主验收',
        'status-badge ' + (isBlocked ? 'warn' : ''),
      ),
    );
    el.append(header, markdown(b.worker_report.summary, 'summary'));
    if (b.git.changed_files?.length) fileChips(el, 'Git 记录的改动文件', b.git.changed_files);
    if (b.worker_report.tests?.length) list(el, worker + ' 报告的检查（尚非宿主验证）', b.worker_report.tests);
    if (b.worker_report.remaining_issues?.length) list(el, '剩余问题', b.worker_report.remaining_issues);
    if (b.git.stat && b.git.stat.trim()) {
      const statDetails = node('details');
      statDetails.append(node('summary', '查看 Diff 统计'), markdown('```text\n' + b.git.stat + '\n```'));
      el.append(statDetails);
    }
    return el;
  }
  if (event.kind === 'task_check') {
    const header = node('div', undefined, 'card-header-row');
    header.append(
      node('span', b.passed ? '✓ 宿主检查通过' : '✕ 宿主检查未通过', 'status-badge ' + (b.passed ? '' : 'danger')),
      node('span', 'exit ' + b.exit_code, 'status-badge ' + (b.exit_code === 0 ? 'info' : 'danger')),
    );
    el.append(header, node('div', (b.argv || []).join(' '), 'cmd-bar'));
    if (b.error) el.append(markdown(b.error));
    const combined = [b.stdout, b.stderr].filter(Boolean).join('\n').trim();
    if (combined) {
      const log = node('details');
      log.open = !b.passed;
      const pre = node('pre', combined, 'terminal-pre');
      log.append(node('summary', '查看终端输出'), pre);
      attachCopyButton(pre);
      if (b.stdout_truncated || b.stderr_truncated)
        log.append(node('p', '输出已截断，完整日志由原主持人在本地查看。', 'muted'));
      el.append(log);
    }
    if (b.snapshot !== b.after_snapshot)
      el.append(node('p', '检查修改了文件，需重新检查当前快照。', 'notice'));
    return el;
  }
  if (event.kind === 'task_review') {
    const accepted = b.decision === 'accept';
    const header = node('div', undefined, 'card-header-row');
    header.append(
      node(
        'span',
        accepted ? '✓ 宿主验收通过' : '↻ 要求原会话返工',
        'status-badge ' + (accepted ? '' : 'warn'),
      ),
    );
    el.append(header, markdown(b.comment));
    if (b.no_check_reason) el.append(markdown('未运行检查的理由：' + b.no_check_reason));
    return el;
  }
  if (event.kind === 'task_failed') {
    const header = node('div', undefined, 'card-header-row');
    header.append(node('span', '✕ 调用未完成', 'status-badge danger'));
    el.append(header, markdown(b.summary), markdown(b.reason));
    return el;
  }
  el.append(node('div', labels[event.kind.slice(5)] || event.kind, 'proposal-label'));
  if (event.kind === 'task_created') {
    el.append(markdown(b.spec.instructions), markdown(b.spec.context));
    list(el, '约束', b.spec.constraints);
    checklist(el, '验收标准', b.spec.acceptance_criteria, false);
  } else if (event.kind === 'task_started') {
    el.append(node('p', '第 ' + b.attempt + ' 次执行'));
    if (b.feedback) el.append(markdown(b.feedback.comment));
  } else if (event.kind === 'task_extended') {
    el.append(
      node('p', '追加 ' + b.attempts + ' 次执行，' + b.minutes + ' 分钟'),
      markdown(b.reason),
    );
  } else if (event.kind === 'task_applied') {
    el.append(markdown(b.note));
    fileChips(el, '已应用文件', b.changed_files);
  }
  return el;
}

function renderTaskOverview(s, events, worker) {
  const host = $('task-overview');
  host.hidden = false;
  const isOps = Boolean(s.host_ops);
  const checks = s.checks || [];
  const passedChecks = checks.filter((c) => c.passed).length;
  const failedChecks = checks.length - passedChecks;
  const state = s.task_state;
  const stepStates = [
    'done',
    state === 'running'
      ? 'active'
      : state === 'blocked'
        ? 'warn'
        : state === 'failed'
          ? 'danger'
          : ['ready_for_review', 'changes_requested', 'accepted'].includes(state)
            ? 'done'
            : '',
    checks.length
      ? failedChecks > 0 && state !== 'accepted'
        ? 'warn'
        : 'done'
      : state === 'ready_for_review'
        ? 'active'
        : '',
    s.applied || (state === 'accepted' && isOps)
      ? 'done'
      : state === 'accepted'
        ? 'active'
        : '',
  ];
  const stepLabels = [
    '任务创建',
    worker + ' 执行',
    '宿主检查',
    isOps ? '验收闭环' : '验收 / 合入',
  ];
  const stepper = node('div', undefined, 'stepper');
  stepLabels.forEach((txt, i) => {
    const item = node('div', undefined, 'step-item ' + stepStates[i]);
    const dotText =
      stepStates[i] === 'done'
        ? '✓'
        : stepStates[i] === 'warn'
          ? '!'
          : stepStates[i] === 'danger'
            ? '×'
            : String(i + 1);
    item.append(node('span', dotText, 'step-dot'), node('span', txt));
    stepper.append(item);
  });
  const kpis = node('div', undefined, 'kpi-strip');
  const addPill = (label, val, cls = '') => {
    const p = node('span', undefined, 'kpi-pill ' + cls);
    p.append(document.createTextNode(label + ' '), node('strong', String(val)));
    kpis.append(p);
  };
  addPill('模式', isOps ? '宿主机运维 (host-ops)' : '隔离工作树', isOps ? 'ops' : '');
  addPill('尝试', `${s.attempts} / ${s.max_attempts}`);
  addPill('改动文件', (s.changed_files || []).length);
  addPill(
    '宿主检查',
    checks.length ? `${passedChecks} 通过${failedChecks ? ` / ${failedChecks} 失败` : ''}` : '待运行',
    passedChecks > 0 && failedChecks === 0 ? 'pass' : '',
  );
  if (s.snapshot) addPill('快照', s.snapshot.slice(0, 8));
  host.replaceChildren(stepper, kpis);
}

let selectedTask = new URLSearchParams(location.search).get('task');
let currentTaskState;
let queueSignature;
let pendingSubmission;
let revisionSnapshot;

function taskPath(path) {
  return selectedTask ? `${path}?task=${encodeURIComponent(selectedTask)}` : path;
}

async function showTask(id) {
  const url = new URL(location.href);
  if (id) url.searchParams.set('task', id);
  else url.searchParams.delete('task');
  history.replaceState(null, '', url);
  selectedTask = id;
  resetTranscript();
  $('task-kind').value = 'new';
  revisionSnapshot = null;
  $('task-submit').disabled = true;
  lastEvents = '';
  try {
    await refreshState();
  } catch (error) {
    failure(error);
  }
}

function renderTaskQueue(queue, state, worker) {
  currentTaskState = state;
  $('task-compose').hidden = !queue;
  $('task-queue-panel').hidden = !queue && !selectedTask;
  $('task-back').hidden = !selectedTask;
  document.querySelector('.compose-hint').hidden = Boolean(queue);
  if (!queue) {
    $('task-queue').replaceChildren();
    queueSignature = undefined;
    return;
  }
  $('task-submit').disabled = $('task-compose').getAttribute('aria-busy') === 'true';
  $('task-target').textContent = `发给 ${worker} · ${queue.project}`;
  const canRevise = state.phase !== 'closed' && Boolean(state.snapshot) &&
    ['ready_for_review', 'blocked'].includes(state.task_state);
  $('task-kind').options[1].disabled = !canRevise;
  const signature = JSON.stringify([selectedTask, queue.jobs]);
  if (signature === queueSignature) return;
  const labels = {
    queued: '排队中', running: '执行中', ready_for_review: '待验收', blocked: '受阻',
    cancelled: '已取消', failed: '执行未完成', interrupted: '已中断',
  };
  const rows = queue.jobs.map((job) => {
    const row = node('li', undefined, 'task-queue-item');
    const controls = node('div', undefined, 'task-queue-actions');
    const source = job.origin === 'web' ? '你 · 网页' : job.sender;
    row.append(node('strong', job.title), node('span', `${source} → ${worker} · ${labels[job.state] || job.state}`));
    if (job.reason) row.append(node('p', job.reason));
    if (job.has_room && job.id !== selectedTask) {
      const open = node('button', '查看任务');
      open.addEventListener('click', () => showTask(job.id));
      controls.append(open);
    }
    if (job.state === 'queued') {
      const cancel = node('button', '取消');
      cancel.addEventListener('click', async () => {
        cancel.disabled = true;
        try {
          await api('/api/tasks/cancel', 'POST', { id: job.id });
          await refreshState();
        } catch (error) {
          taskSubmitStatus(error.message);
        } finally {
          cancel.disabled = false;
        }
      });
      controls.append(cancel);
    }
    if (job.retryable) {
      const retry = node('button', '重试');
      retry.addEventListener('click', async () => {
        if (!window.confirm('上次调用可能留下了改动。确认检查过工作副本，并在同一会话重试？')) return;
        retry.disabled = true;
        try {
          await api('/api/tasks/retry', 'POST', {
            previous: job.id, id: crypto.randomUUID().replaceAll('-', ''),
          });
          await refreshState();
        } catch (error) {
          taskSubmitStatus(error.message);
        } finally {
          retry.disabled = false;
        }
      });
      controls.append(retry);
    }
    row.append(controls);
    return row;
  });
  const list = node('ol', undefined, 'task-queue-list');
  list.append(...rows);
  $('task-queue').replaceChildren(list);
  if (!rows.length) $('task-queue').append(node('p', '暂无排队记录', 'muted'));
  queueSignature = signature;
}

function taskSubmitStatus(text) {
  $('task-submit-status').hidden = !text;
  $('task-submit-status').textContent = text;
}

$('task-back').addEventListener('click', () => showTask(null));
$('task-kind').addEventListener('change', () => {
  revisionSnapshot = $('task-kind').value === 'revise' ? currentTaskState.snapshot : null;
});
$('task-compose').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const text = $('task-text').value.trim();
  if (!text || form.getAttribute('aria-busy') === 'true') return;
  const kind = $('task-kind').value;
  if (kind === 'revise' && ($('task-kind').options[1].disabled || revisionSnapshot !== currentTaskState.snapshot)) {
    taskSubmitStatus('结果已更新，请查看最新结果并重新选择任务方式。');
    $('task-kind').value = 'new';
    return;
  }
  const body = { text, kind, task: selectedTask, snapshot: kind === 'revise' ? revisionSnapshot : null };
  const signature = JSON.stringify(body);
  if (!pendingSubmission || pendingSubmission.signature !== signature) {
    pendingSubmission = { signature, id: crypto.randomUUID().replaceAll('-', '') };
  }
  const submission = pendingSubmission;
  form.setAttribute('aria-busy', 'true');
  $('task-submit').disabled = true;
  $('task-text').readOnly = true;
  taskSubmitStatus('正在提交…');
  try {
    await api('/api/tasks', 'POST', { ...body, id: submission.id });
    $('task-text').value = '';
    $('task-kind').value = 'new';
    pendingSubmission = null;
    taskSubmitStatus('已提交，执行状态见任务队列。');
    await refreshState();
  } catch (error) {
    taskSubmitStatus(error.message);
  } finally {
    form.removeAttribute('aria-busy');
    $('task-text').readOnly = false;
    $('task-submit').disabled = false;
  }
});

const taskStageLabels = {
  preparing: '正在准备执行',
  waiting_output: 'CLI 已启动，等待首次输出',
  session_ready: 'CLI 已报告会话，等待输出',
  model_processing: '模型有处理进展',
  model_reply: '已收到模型输出',
  command_running: '命令已开始执行',
  command_finished: '命令执行已结束',
  command_failed: '命令返回错误',
  file_operation: '正在操作文件',
  file_operation_finished: '文件操作已结束',
  file_operation_failed: '文件操作报错',
  files_changed: '已报告文件改动',
  tool_running: '工具调用已开始',
  tool_finished: '工具调用已结束',
  collecting_result: '正在读取执行结果',
  checking_changes: '正在核对工作副本改动',
};

let transcriptView;
let runDuration = '';

function resetTranscript(scope = 'run', attempt = null) {
  transcriptView = { scope, attempt, source: null, rows: new Map(), after: null, before: null, cursor: null };
  $('transcript-current').setAttribute('aria-pressed', String(scope === 'run'));
  $('transcript-history').setAttribute('aria-pressed', String(scope === 'history'));
  $('transcript-older').hidden = true;
  $('transcript-entries').replaceChildren();
  $('transcript-source').textContent = '正在读取…';
  updateTranscriptHeading();
}

function updateTranscriptHeading() {
  const view = transcriptView;
  const label = view.scope === 'history' ? '会话历史' : '执行过程';
  const count = view.scope === 'run' && Number.isInteger(view.steps) ? ` · ${view.steps} 步` : '';
  const duration = view.scope === 'run' && runDuration ? ` · ${runDuration}` : '';
  $('transcript-heading').textContent = label + count + duration;
}

function commandAccordion(row, view, summary) {
  const details = node('details', undefined, 'transcript-command');
  const body = node('div', undefined, 'transcript-command-body');
  summary.append(node('span', '命令与输出', 'transcript-command-label'));
  details.append(summary, body);
  const params = new URLSearchParams({ step: row.id, attempt: view.attempt });
  if (selectedTask) params.set('task', selectedTask);
  let loaded = false;
  let loading = false;
  details.addEventListener('toggle', async () => {
    if (!details.open || loading || loaded) return;
    loading = true;
    body.textContent = '正在读取命令详情…';
    try {
      const { fields } = await (await api('/api/task/transcript/command?' + params)).json();
      body.replaceChildren();
      const labels = { command: '命令', stdout: '标准输出', stderr: '标准错误', output: '合并输出' };
      for (const [name, label] of Object.entries(labels)) {
        const field = fields[name];
        if (!field) continue;
        body.append(node('h3', label), node('pre', field.text || '（无内容）', 'terminal-pre'));
        if (field.truncated) body.append(node('p', name === 'command' ? '仅显示命令开头' : '仅显示输出末尾', 'muted'));
      }
      if (!body.children.length) body.append(node('p', '原日志中已无法读取这条命令的详情。', 'muted'));
      else if (!fields.output && !fields.stdout && !fields.stderr) body.append(node('p', 'CLI 暂未记录输出。', 'muted'));
      loaded = true;
    } catch (error) {
      body.textContent = error.message;
    } finally {
      loading = false;
    }
  });
  return details;
}

function transcriptRow(row, view) {
  const element = node('div', undefined, 'transcript-row');
  if (row.position !== undefined) element.dataset.position = row.position;
  for (const block of row.blocks) {
    if (block.kind === 'tool') {
      const label = { started: '执行中', finished: '已完成', failed: '失败', unreported: '结束状态未知' }[block.status] || '已上报';
      const names = { command_execution: '运行命令', run_command: '运行命令', Bash: '运行命令',
        file_change: '修改文件', Edit: '修改文件', Write: '写入文件', Read: '读取文件',
        web_search: '网页搜索', mcp_tool_call: 'MCP 工具' };
      const card = node(block.command_details ? 'summary' : 'div', undefined, 'transcript-tool');
      card.append(node('strong', names[block.name] || block.name || '工具调用'),
        node('span', label, `transcript-tool-status ${block.status || ''}`));
      if (Number.isInteger(block.exit_code)) card.append(node('span', `退出码 ${block.exit_code}`, 'muted'));
      element.append(block.command_details ? commandAccordion(row, view, card) : card);
      continue;
    }
    const entry = node('section', undefined, 'transcript-message');
    const streaming = block.kind === 'output_delta';
    entry.append(node('h3', streaming ? 'Agent 实时输出' : block.kind === 'user' ? '用户' : 'Agent'),
      streaming ? node('pre', block.text, 'transcript-output') : markdown(block.text));
    if (block.truncated) entry.append(node('p', '已截取部分内容', 'muted'));
    element.append(entry);
  }
  return element;
}

async function refreshTranscript(older = false) {
  const panel = $('task-transcript');
  const view = transcriptView;
  if (panel.hidden || !view || (!panel.open && view.scope === 'history') || view.busy || (older && view.before === null)) return;
  if (!older && view.scope === 'run' && view.complete) return;
  const params = new URLSearchParams({ scope: view.scope });
  if (selectedTask) params.set('task', selectedTask);
  const offset = older ? view.before : view.after;
  if (offset !== null && view.cursor) {
    params.set(older ? 'before' : 'after', offset);
    params.set('cursor', view.cursor);
  }
  view.busy = true;
  try {
    const data = await (await api('/api/task/transcript?' + params)).json();
    if (view !== transcriptView) return;
    const list = $('transcript-entries');
    if (!data.incremental) {
      list.replaceChildren();
      view.rows.clear();
      view.before = data.before ?? null;
    }
    const fragment = document.createDocumentFragment();
    for (const incoming of data.rows) {
      let row = incoming;
      const existing = view.rows.get(row.id);
      const block = row.blocks[0];
      if (existing && block.kind === 'output_delta' && data.source !== 'timeline') {
        const prior = existing.row.blocks[0];
        const text = older ? block.text + prior.text : prior.text + block.text;
        row = { ...row, blocks: [{ ...block, text: text.slice(-6000),
          truncated: block.truncated || prior.truncated || text.length > 6000 }] };
      } else if (existing && older) continue;
      const signature = JSON.stringify(row);
      if (existing?.signature === signature) continue;
      const element = transcriptRow(row, view);
      if (existing?.element.querySelector('.transcript-command[open]')) {
        const details = element.querySelector('.transcript-command');
        if (details) details.open = true;
      }
      view.rows.set(row.id, { element, row, signature });
      if (existing) existing.element.replaceWith(element);
      else if (data.source === 'timeline' && data.incremental && !older) {
        const next = Array.from(list.children).find((child) => Number(child.dataset.position) > row.position);
        list.insertBefore(element, next || null);
      } else fragment.append(element);
    }
    if (older && data.incremental) {
      list.prepend(fragment);
      view.before = data.before ?? null;
    } else {
      list.append(fragment);
      view.after = data.after ?? null;
      view.cursor = data.cursor ?? null;
      view.complete = data.closed && Boolean(data.source) && data.after === data.page_end;
    }
    view.steps = data.steps;
    updateTranscriptHeading();
    const status = view.rows.size
      ? ({ native: '原生会话记录', timeline: '', runner: '本次 CLI 输出' }[data.source] || '')
      : view.scope === 'history' ? (data.source ? '暂无可显示的历史消息' : '未找到可读取的会话历史') : '等待执行记录';
    if ($('transcript-source').textContent !== status) $('transcript-source').textContent = status;
    $('transcript-older').hidden = view.before === null;
  } catch (error) {
    if (view === transcriptView) $('transcript-source').textContent = error.message;
  } finally {
    view.busy = false;
  }
}

for (const [id, scope] of [['transcript-current', 'run'], ['transcript-history', 'history']]) {
  $(id).addEventListener('click', () => {
    if (transcriptView?.scope === scope) return;
    resetTranscript(scope, currentTaskState?.attempts);
    refreshTranscript();
  });
}
$('task-transcript').addEventListener('toggle', () => refreshTranscript());
$('transcript-older').addEventListener('click', () => refreshTranscript(true));

let metricsSignature;

function renderCallMetrics(s, lastStarted) {
  const metrics = s.run_metrics || {};
  const usage = metrics.usage || {};
  const execution = s.execution || {};
  const start = lastStarted?.body || {};
  const basis = { cli: 'CLI 上报', session: '本轮会话', model_tier: '模型档位' };
  const describe = (value, requested) => value
    ? `${value.value} · ${basis[value.source] || '本轮记录'}`
    : requested ? `${requested} · 指定值` : '未上报';
  const duration = (from, to) => {
    const end = Date.parse(to);
    return Number.isFinite(end) && end >= Date.parse(from) ? formatElapsed(from, end) : '—';
  };
  const summary = [
    ['模型', describe(metrics.model, metrics.requested_model)],
    ['推理级别', describe(metrics.effort)],
    ['本轮耗时', runDuration || '—'],
    ...Object.entries({ input: '输入', output: '输出', cached: '缓存命中', reasoning: '推理' })
      .map(([key, name]) => [name + ' Token', Number.isInteger(usage[key]) ? usage[key].toLocaleString() : '未上报']),
  ];
  const fields = [
    ['执行目录', execution.cwd || '—'],
    ['分支', execution.branch || '—'],
    ['执行范围', execution.mode === 'host_ops' ? '直接在原项目运行' : '隔离工作树'],
    ['CLI 权限模式', execution.permission_mode || '—'],
    ['指定模型', metrics.requested_model || '沿用 CLI 设置'],
    ['排队时间', duration(start.enqueued_at, start.dequeued_at)],
    ['启动后首条进展', duration(metrics.call_started_at, metrics.first_progress_at)],
    ['CLI 执行耗时', duration(metrics.call_started_at, metrics.call_finished_at)],
    ['本次调用上限', Number.isInteger(start.turn_timeout) ? `${start.turn_timeout} 秒` : '—'],
  ];
  const signature = JSON.stringify([summary, fields]);
  if (metricsSignature === signature) return;
  metricsSignature = signature;
  const bar = $('task-call-summary');
  bar.hidden = false;
  bar.replaceChildren(...summary.map(([label, text]) => {
    const item = node('span', undefined, 'kpi-pill');
    item.append(document.createTextNode(label + ' '), node('strong', text));
    return item;
  }));
  $('task-call-fields').replaceChildren(...fields.flatMap(([label, text]) => [node('dt', label), node('dd', text)]));
  $('task-call-details').hidden = false;
}

function renderTask(data) {
  const s = data.status;
  if (!transcriptView || transcriptView.attempt !== s.attempts) resetTranscript(transcriptView?.scope, s.attempts);
  $('task-transcript').hidden = false;
  const worker = engineName(s.backend || 'claude');
  const isOps = Boolean(s.host_ops);
  stopped = s.phase === 'closed';
  const labels = {
    ready: '待执行',
    running: worker + ' 执行中',
    ready_for_review: '等待主持人验收',
    blocked: '受阻 · 需宿主处理',
    failed: '执行未完成',
    changes_requested: '待原会话返工',
    accepted: isOps ? '运维验收通过' : '验收通过',
  };
  const label = s.applied
    ? '已应用到原项目'
    : s.close_reason === 'expired'
      ? '时间已到'
      : s.close_reason?.startsWith('stopped:')
        ? '已停止'
        : labels[s.task_state] || s.task_state;
  $('topic').textContent = s.topic;
  document.title = s.topic + ' · Agent-Meet 任务';
  const localBadge = document.querySelector('.local');
  localBadge.textContent = isOps ? '宿主机运维' : '本地任务';
  localBadge.classList.toggle('ops', isOps);
  const eyebrowMode = $('eyebrow-mode');
  if (eyebrowMode) eyebrowMode.textContent = isOps ? 'HOST OPS TASK' : 'TASK ROOM';
  $('participants').textContent = s.main + ' 主持 / ' + worker + ' 执行';
  $('participant-count').textContent = isOps ? '／ DIRECT HOST OPS' : '／ TASK WORKTREE';
  $('count').textContent = s.attempts + ' / ' + s.max_attempts + ' 次执行';
  $('round-progress').textContent = '截止时间：' + new Date(s.expires_at).toLocaleString();
  const phaseEl = $('phase');
  phaseEl.textContent = label;
  phaseEl.className =
    'phase ' +
    (stopped
      ? s.task_state === 'accepted'
        ? ''
        : 'closed'
      : s.task_state === 'running'
        ? 'running'
        : s.task_state === 'blocked' || s.task_state === 'changes_requested'
          ? 'warn'
          : s.task_state === 'failed'
            ? 'danger'
            : '');
  const lastStarted = [...data.events].reverse().find((e) => e.kind === 'task_started');
  const running = !stopped && s.task_state === 'running';
  const elapsed = running && lastStarted ? formatElapsed(lastStarted.created) : '';
  const lastResult = [...data.events].reverse().find((e) => ['task_result', 'task_failed', 'stopped'].includes(e.kind));
  const startedAt = Date.parse(lastStarted?.created);
  const finishedAt = Date.parse(lastResult?.created);
  runDuration = elapsed || (finishedAt >= startedAt ? formatElapsed(lastStarted.created, finishedAt) : '');
  updateTranscriptHeading();
  renderCallMetrics(s, lastStarted);
  const stage = running ? taskStageLabels[data.worker?.task_stage] || '等待进展上报' : '';
  const sinceProgress = running ? formatElapsed(data.worker?.last_progress_at) : '';
  $('activity').textContent =
    label +
    (stage ? ` · ${stage}` : '') +
    (elapsed ? ` · 已运行 ${elapsed}` : '') +
    (sinceProgress ? ` · 距上次进展 ${sinceProgress}` : '') +
    (!isOps && s.task_state === 'accepted' && !s.applied ? ' · 改动仍在隔离工作副本，待 apply' : '');
  $('activity').classList.toggle('busy', running);
  renderTaskOverview(s, data.events, worker);
  $('notice').hidden = true;
  $('stop').textContent = '停止任务';
  $('stop').disabled = stopped;
  $('export').disabled = false;
  document.querySelector('#stop-dialog h2').textContent = '停止这次任务？';
  document.querySelector('#stop-dialog p').textContent =
    '取消正在执行的调用或检查；保留已有上下文、原生会话和记录。';
  document.querySelector('#stop-dialog button[value="cancel"]').textContent = '继续任务';
  document.querySelector('#stop-dialog button[value="stop"]').textContent = '停止任务';
  document.querySelector('.compose-hint div').textContent = isOps
    ? '宿主机运维模式：在发起任务的原会话中完成探活校验与验收，无需 apply。'
    : '绑定原生会话后，可从网页提交后续任务。';
  renderTaskQueue(data.task_queue, s, worker);
  document.querySelector('.sidebar-note').textContent = isOps
    ? '宿主机运维任务直接在主仓运行并具备网络/SSH 权限，不执行 worktree apply。'
    : worker + ' 的完成说明与主持人实际检查分别记录。验收通过后仍需应用到原项目。';
  document.querySelector('#assessment-panel h2').textContent = '验收标准';
  document.querySelector('.conclusion-panel h2').textContent = '任务结果';
  const signature = JSON.stringify([s, data.events]);
  if (signature === lastEvents) return;
  const nearBottom =
    window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 180;
  const initial = !lastEvents;
  $('messages').replaceChildren(...data.events.map((event) => message(event, data)));
  $('briefing').replaceChildren(markdown(s.spec.instructions), markdown(s.spec.context));
  list($('briefing'), '约束', s.spec.constraints);
  $('assessment').replaceChildren();
  checklist($('assessment'), '验收检查项', s.spec.acceptance_criteria, s.task_state === 'accepted');
  const out = $('outcome');
  out.replaceChildren(
    node(
      'span',
      label,
      'outcome-status ' +
        (s.task_state === 'failed'
          ? 'disputed'
          : s.task_state === 'blocked' || s.task_state === 'changes_requested'
            ? 'unconfirmed'
            : ''),
    ),
  );
  if (s.last_result) out.append(markdown(s.last_result.summary));
  fileChips(out, 'Git 记录的改动文件', s.changed_files);
  out.append(node('p', '已记录 ' + s.checks.length + ' 次主持人检查', 'muted'));
  if (s.snapshot) out.append(node('p', '快照：' + s.snapshot.slice(0, 12), 'muted'));
  lastEvents = signature;
  if (!initial && nearBottom) $('activity').scrollIntoView({ block: 'nearest' });
}

function callFailureLabel(worker) {
  if (worker.error_code === 'turn_timeout') return '调用超时';
  if (worker.error_code === 'idle_timeout') return '等待进展超时';
  if (worker.error_code === 'discussion_budget') return '讨论时限已到';
  if (worker.error_code === 'backend_timeout') return 'CLI 超时';
  return '调用失败';
}

function callProgressLabel(worker) {
  const now = Date.now();
  const elapsed = Math.floor((now - Date.parse(worker.call_started_at)) / 1000);
  if (!Number.isFinite(elapsed) || elapsed < 15) return '正在回复…';
  const recent = now - Date.parse(worker.last_progress_at) < 30000;
  const minutes = Math.floor(elapsed / 60);
  const duration = (minutes ? minutes + ' 分 ' : '') + (elapsed % 60) + ' 秒';
  return (recent ? '仍在处理' : '等待回复') + ' · 已等待 ' + duration;
}

function render(data) {
  if (data.status.mode === 'task') return renderTask(data);
  const s = data.status,
    model = data.model,
    worker = data.worker;
  stopped = s.phase === 'closed';
  const isGroup = s.mode === 'group';
  renderMeetingWork(data);
  const display = (id) => data.roles?.find((role) => role.id === id)?.title || id;
  const active = Object.entries(data.workers || {}).filter(([, w]) =>
    ['thinking', 'calling', 'response_ready'].includes(w.state),
  );
  const failed = Object.entries(data.workers || {}).filter(([, w]) => w.state === 'failed');
  const singleFailure = model.state === 'failed' ? model : worker.state === 'failed' ? worker : null;
  $('topic').textContent = s.topic;
  document.title = s.topic + ' · Meet';
  $('participants').textContent = s.participants.map(display).join('  +  ');
  $('participant-count').textContent =
    '／ ' + String(s.participants.length).padStart(2, '0') + ' PARTICIPANTS';
  $('round-progress').textContent = isGroup
    ? '第 ' + s.current_round + ' / ' + s.max_rounds + ' 轮 · ' + s.completed_rounds + ' 轮已完成'
    : '长消息可折叠查看';
  $('count').textContent = s.message_count + ' / ' + s.max_messages + ' 条发言';
  let activity;
  if (s.continuation_needs_approval) {
    activity = '主持人建议继续 · 等待用户决定是否追加讨论';
  } else if (s.phase === 'finalizing') {
    activity = '草案已审核 · 等待主持人处理最后意见并保存最终结论';
  } else if (stopped) {
    activity =
      s.close_reason === 'agreement'
        ? isGroup
          ? '讨论结束 · 全体角色已确认记录'
          : '讨论结束 · 双方已确认记录'
        : s.close_reason === 'expired'
          ? '讨论期限已到 · 未确认的草案仍保留原状态'
          : '讨论已停止 · 已有记录已保留';
  } else if (isGroup) {
    activity = active.length
      ? active.map(([id, w]) => display(id) + ' ' + callProgressLabel(w)).join(' ／ ')
      : failed.length
        ? failed.map(([id, w]) => display(id) + ' ' + callFailureLabel(w)).join(' · ') +
          ' · 请在原会话处理'
        : s.pending_reviewers.length
          ? '等待审核：' + s.pending_reviewers.map(display).join('、')
          : s.phase === 'summarizing'
            ? '轮次或讨论时间已到 · 等待主持人评估是否结束'
            : s.pending_speakers.length
              ? '等待发言：' + s.pending_speakers.map(display).join('、')
              : '本轮已完成 · 等待原主持人追问或总结';
  } else if (singleFailure) {
    activity = '本轮' + callFailureLabel(singleFailure) + ' · 请在原会话检查后处理';
  } else if (model.state === 'calling' || worker.state === 'thinking') {
    activity = data.reviewer + ' ' + callProgressLabel(worker.state === 'thinking' ? worker : model);
  } else if (s.latest_proposal && !s.latest_review) {
    activity = '等待结论审核';
  } else if (s.phase === 'summarizing') {
    activity = '预算已用完 · 等待主持人评估结束或申请继续';
  } else {
    activity = '等待 ' + s.next_speaker + ' 发言';
  }
  $('activity').textContent = activity;
  $('activity').classList.toggle(
    'busy',
    !stopped && (active.length > 0 || model.state === 'calling' || worker.state === 'thinking'),
  );
  $('phase').textContent =
    s.phase === 'finalizing'
      ? '待整理最终结论'
      : stopped
        ? s.close_reason === 'agreement'
          ? '已确认记录'
          : s.close_reason === 'expired'
            ? '已超时'
            : '已停止'
        : s.phase === 'summarizing'
          ? '总结中'
          : '讨论中';
  $('phase').classList.toggle('closed', stopped);
  const error =
    !stopped &&
    (isGroup
      ? failed
          .map(([id, w]) => display(id) + ' ' + callFailureLabel(w) + (w.detail ? '：' + w.detail : ''))
          .join('\n')
      : singleFailure && (singleFailure.detail || callFailureLabel(singleFailure)));
  $('notice').hidden = !error;
  $('notice').textContent = error || '';
  $('stop').disabled = stopped;
  $('export').disabled = false;
  const assessmentSig = JSON.stringify([
    s.latest_assessment,
    s.assessment_fresh,
    s.epoch,
    s.phase,
    s.continuation_needs_approval,
  ]);
  if (assessmentSig !== lastAssessment) {
    const area = $('assessment');
    area.replaceChildren();
    if (s.latest_assessment) {
      area.append(assessmentView(s.latest_assessment.body.assessment));
      if (s.continuation_needs_approval)
        area.append(
          node('p', '请在发起讨论的原会话确认追加轮次或时间；确认后恢复原角色会话。', 'muted'),
        );
      else if (!s.assessment_fresh && !stopped)
        area.append(node('p', '有新发言或审核，下一份草稿前需重新评估。', 'muted'));
    } else
      area.append(
        node(
          'p',
          s.epoch
            ? '已继续原讨论；本轮结束后重新评估。'
            : '结论草稿前先判断是否已讨论充分，或仍有关键缺口。',
          'muted',
        ),
      );
    lastAssessment = assessmentSig;
  }
  const sig = JSON.stringify([data.events, s.phase]);
  if (sig !== lastEvents) {
    const nearBottom =
      window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 180;
    const initial = !lastEvents;
    const elements = [];
    let round = 0;
    for (const event of data.events) {
      if (isGroup && event.round_index !== round) {
        round = event.round_index;
        elements.push(node('div', '第 ' + round + ' 轮', 'round-divider'));
      }
      elements.push(message(event, data));
    }
    $('messages').replaceChildren(...elements);
    if (!data.events.length)
      $('messages').append(node('p', '讨论室已就绪，等待第一条发言。', 'empty'));
    lastEvents = sig;
    // Follow new messages only when the reader was already near the latest message.
    if (!initial && nearBottom) $('activity').scrollIntoView({ block: 'nearest' });
  }
  const briefSig = JSON.stringify(data.briefing);
  if (briefSig !== lastBriefing) {
    $('briefing').replaceChildren();
    if (data.briefing) {
      const b = data.briefing;
      $('briefing').append(node('h3', '讨论目标'), markdown(b.goal));
      list($('briefing'), '约束', b.constraints);
      list($('briefing'), '已有决策', b.decisions);
      const more = node('details');
      more.append(node('summary', '否决方案、依据与未知信息'));
      list(more, '已否决方案', b.rejected_options);
      list(more, '代码与证据', b.code_references);
      list(more, '未知信息', b.unknowns);
      $('briefing').append(more);
    } else {
      $('briefing').append(node('p', '此讨论没有保存结构化简报；请阅读开场消息。', 'muted'));
    }
    lastBriefing = briefSig;
  }
  const outcomeSig = JSON.stringify([
    s.latest_proposal,
    s.reviews,
    s.latest_review,
    s.latest_finalization,
    s.phase,
  ]);
  if (outcomeSig !== lastOutcome) {
    const out = $('outcome');
    out.replaceChildren();
    if (s.latest_proposal) {
      const labels = {
        unconfirmed: '草案 · 尚未确认',
        confirmed: '双方已确认记录',
        disputed: '有异议 · 尚未确认',
      };
      if (isGroup)
        Object.assign(labels, {
          unconfirmed: '草案 · 等待全体审核',
          confirmed: '全体角色已确认记录',
          disputed: '有角色异议 · 尚未全体确认',
        });
      out.append(
        node(
          'div',
          s.latest_finalization
            ? '最终结论 · 已处理最后审核意见'
            : s.finalization_status === 'pending'
              ? '草案已审核 · 等待主持人整理'
              : labels[s.conclusion_status],
          'outcome-status ' + s.conclusion_status,
        ),
        conclusion(
          s.latest_finalization ? s.latest_finalization.body.conclusion : s.latest_proposal.body,
        ),
      );
      if (s.latest_finalization) out.append(reviewResolutions(s.latest_finalization.body));
      if (isGroup)
        out.prepend(
          node(
            'p',
            '已审核 ' + s.reviews.length + ' / ' + (data.roles.length - 1),
            'review-progress',
          ),
        );
    } else {
      out.append(
        node(
          'p',
          s.epoch
            ? '追加讨论进行中；旧结论及审核保留在消息历史中。'
            : stopped
              ? '讨论结束，尚无结论草案。'
              : '结论形成后，共识、分歧与待验证问题会出现在这里。',
          'muted',
        ),
      );
    }
    lastOutcome = outcomeSig;
  }
  const rosterSig = JSON.stringify([
    data.roles,
    data.workers,
    s.current_round,
    s.phase,
    s.pending_speakers,
    s.reviews,
  ]);
  if (isGroup && rosterSig !== lastRoster) {
    $('roles-panel').hidden = false;
    $('roles-list').replaceChildren(
      ...data.roles.map((role) => {
        const row = node('div', undefined, 'role-card');
        const w = data.workers[role.id] || {};
        const review = s.reviews.find((item) => item.sender === role.id);
        const currentMessage = data.events.some(
          (event) =>
            event.sender === role.id &&
            event.kind === 'message' &&
            event.round_index === s.current_round,
        );
        const label =
          role.backend === 'existing'
            ? '原会话主持'
            : stopped
              ? review?.body.decision === 'accept'
                ? '已确认'
                : review
                  ? '保留异议'
                  : '已结束'
              : ['thinking', 'calling', 'response_ready'].includes(w.state)
                ? '回复中'
                : w.state === 'failed'
                  ? callFailureLabel(w)
                  : s.pending_reviewers.includes(role.id)
                    ? '待审核'
                    : review
                      ? review.body.decision === 'accept'
                        ? '已确认记录'
                        : '保留异议'
                      : currentMessage
                        ? '本轮已回复'
                        : '待发言';
        row.append(
          node('strong', role.title),
          node('span', (role.backend === 'existing' ? '当前会话' : engineName(role.backend)) + ' · ' + label),
          node('p', role.focus),
        );
        return row;
      }),
    );
    lastRoster = rosterSig;
  }
}
function failure(error) {
  $('connection').textContent = '连接中断';
  $('connection').classList.add('offline');
  $('notice').hidden = false;
  $('notice').textContent = error.message + '（已有记录仍保留；页面会自动重连。）';
  $('activity').textContent = '连接中断 · 暂停更新状态';
  $('activity').classList.remove('busy');
  $('stop').disabled = true;
  $('export').disabled = true;
}
async function poll() {
  try {
    await refreshState();
    $('connection').textContent = '已同步';
    $('connection').classList.remove('offline');
  } catch (error) {
    failure(error);
  }
  setTimeout(poll, 1000);
}
async function refreshState() {
  const path = taskPath('/api/state');
  const data = await (await api(path)).json();
  if (path === taskPath('/api/state')) {
    render(data);
    if (data.status.mode === 'task') refreshTranscript();
  }
}
$('stop').addEventListener('click', () => {
  if (!stopped) $('stop-dialog').showModal();
});
for (const [id, collapsed] of [
  ['expand-all', false],
  ['collapse-all', true],
]) {
  $(id).addEventListener('click', () => {
    foldState.mode = collapsed ? 'collapsed' : 'expanded';
    foldState.events = {};
    document.querySelectorAll('.message:not(.milestone)').forEach((article) => foldMessage(article, collapsed));
    saveFolds();
  });
}
const jumpBtn = $('jump-latest');
if (jumpBtn) {
  const syncJump = () => {
    const gap = document.documentElement.scrollHeight - (window.scrollY + window.innerHeight);
    jumpBtn.hidden = gap < 260;
  };
  window.addEventListener('scroll', syncJump, { passive: true });
  jumpBtn.addEventListener('click', () => {
    $('activity').scrollIntoView({ behavior: 'smooth', block: 'end' });
  });
}
addEventListener('hashchange', () => {
  if (!/^#event-\d+$/.test(location.hash)) return;
  const article = document.getElementById(location.hash.slice(1));
  if (article) {
    foldState.events[location.hash.slice(7)] = false;
    foldMessage(article, false);
    saveFolds();
  }
});
$('stop-dialog').addEventListener('close', async () => {
  if ($('stop-dialog').returnValue !== 'stop') return;
  $('stop').disabled = true;
  try {
    await api(taskPath('/api/stop'), 'POST');
    await refreshState();
  } catch (error) {
    failure(error);
  }
});
$('export').addEventListener('click', async () => {
  try {
    const blob = await (await api(taskPath('/api/export'))).blob();
    const url = URL.createObjectURL(blob);
    const a = node('a');
    a.href = url;
    a.download = 'agent-meet-report.md';
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) {
    failure(error);
  }
});
poll();

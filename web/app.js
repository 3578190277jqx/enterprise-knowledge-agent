'use strict';

const $ = (selector) => document.querySelector(selector);
const statuses = {
  completed: '本轮完成',
  needs_input: '需要补充信息',
  awaiting_confirmation: '等待你确认',
  failed: '处理失败',
};
const draftStatuses = {
  pending: ['待确认', 'pending'],
  submitted: ['已登记', 'good'],
  cancelled: ['已取消', 'muted-badge'],
};
const labels = {
  read_skill: '读取办理步骤',
  search_knowledge: '查询制度依据',
  get_leave_balance: '查询当前余额',
  create_leave_draft: '校验并生成草稿',
};
const MAX_MESSAGE_LENGTH = 2000;
const REQUEST_TIMEOUT_MS = 65000;

let busy = false;
let currentRun = null;
let catalogLoaded = false;

const make = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

function formatApiError(payload, fallbackStatus) {
  if (payload && typeof payload.detail === 'string') {
    return payload.detail;
  }
  if (payload && Array.isArray(payload.detail) && payload.detail.length) {
    const first = payload.detail[0];
    const message = typeof first?.msg === 'string' ? first.msg : '';
    if (message.includes('String should have at least')) return '请输入有效内容后再提交。';
    if (message.includes('String should have at most')) return '输入内容超过长度上限，请精简后重试。';
    if (message) return `请求未通过校验：${message}`;
  }
  return fallbackStatus ? `请求失败（HTTP ${fallbackStatus}），请稍后重试。` : '请求未通过校验，请检查填写的信息。';
}

async function api(path, options = {}) {
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(path, { ...options, signal: controller.signal });
    const text = await response.text();
    let payload = null;
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = null;
      }
    }
    if (!response.ok) {
      throw new Error(formatApiError(payload, response.status));
    }
    if (payload === null) {
      throw new Error('服务返回了无法解析的响应格式。');
    }
    return payload;
  } catch (error) {
    if (error && error.name === 'AbortError') {
      throw new Error('请求超时，请检查最近运行记录确认是否已处理完成。');
    }
    throw error;
  } finally {
    clearTimeout(timeoutId);
  }
}

function post(path, body) {
  return api(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

function showError(text) {
  $('#request-error').textContent = text;
  $('#request-error').hidden = !text;
}

function updateCharCount() {
  const len = $('#request').value.length;
  const counter = $('#char-count');
  counter.textContent = `${len} / ${MAX_MESSAGE_LENGTH}`;
  counter.classList.toggle('near-limit', len >= Math.floor(MAX_MESSAGE_LENGTH * 0.9));
}

function setBusy(value) {
  busy = value;
  $('#send').disabled = value;
  $('#send').textContent = value ? '正在处理…' : '开始处理';
  $('#request').disabled = value;
  $('#clear-input').disabled = value;
  document.querySelectorAll('[data-example],.history-button,.confirm-button,.cancel-button').forEach((button) => {
    button.disabled = value;
  });
  $('.result').setAttribute('aria-busy', String(value));
}

function activateTab(name) {
  document.querySelectorAll('.aside-tab').forEach((tab) => {
    const selected = tab.dataset.tab === name;
    tab.setAttribute('aria-selected', String(selected));
    const panel = document.getElementById(`panel-${tab.dataset.tab}`);
    if (panel) panel.hidden = !selected;
  });
  if (name === 'history') {
    void refreshHistory().catch((error) => showError(error.message));
  } else if (name === 'drafts') {
    void refreshDraftsList().catch((error) => showError(error.message));
  } else if (name === 'catalog' && !catalogLoaded) {
    void refreshCatalog().catch((error) => showError(error.message));
  }
}

async function refreshStatus() {
  const [health, balance] = await Promise.all([api('/health'), api('/balance')]);
  $('#connection').textContent = health.mode === 'live' ? `真实模型 ${health.model}` : '规则演示';
  $('#balance').textContent = `${balance.remaining_days} 天`;
  $('#mode-note').textContent = health.mode === 'live'
    ? (health.key_configured
      ? '正在使用真实模型。制度结论可在回答下方核对来源。'
      : '真实模型尚未配置密钥。请先在本机 .env 填写配置并重启服务。')
    : '当前为规则演示模式。填写本机模型配置并重启后，可验证真实模型表现。';
}

function renderTrace(run) {
  $('#events').replaceChildren();
  $('#trace-empty').hidden = Boolean(run.events?.length);
  for (const event of run.events || []) {
    const item = make('li', event.ok === false || event.type === 'error' ? 'error' : '');
    const title = event.type === 'model'
      ? `模型判断 · 第 ${event.step} 轮`
      : event.type === 'tool'
        ? (labels[event.name] || '工具校验')
        : event.type === 'quality_repair' || event.type === 'quality_check'
          ? '检查回答依据'
          : '运行提示';
    item.append(make('strong', '', title));
    item.append(make('span', '', event.error || event.message || (event.ok === false ? '未通过校验' : `${event.duration_ms ?? 0} ms`)));
    $('#events').append(item);
  }
  $('#duration').textContent = `${((run.duration_ms ?? 0) / 1000).toFixed(2)} 秒`;
  const usage = run.usage || {};
  const tokenText = usage.prompt_tokens !== undefined
    ? `输入 ${usage.prompt_tokens} / 输出 ${usage.completion_tokens ?? 0} / 总计 ${usage.total_tokens ?? 0} tokens`
    : `已记录 ${usage.total_tokens ?? 0} tokens`;
  $('#run-meta').replaceChildren(
    make('div', '', `运行编号 ${run.run_id}`),
    make('div', '', `模型 ${run.model || '规则演示'} · ${tokenText}`),
  );
  $('#run-meta').hidden = false;
}

function highlightSource(chunkId) {
  const details = document.querySelector(`.source[data-chunk-id="${CSS.escape(chunkId)}"]`);
  if (!details) return;
  details.open = true;
  details.classList.remove('highlight');
  void details.offsetWidth;
  details.classList.add('highlight');
  details.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  setTimeout(() => details.classList.remove('highlight'), 1800);
}

function renderAnswer(text, sources) {
  const container = $('#answer');
  container.replaceChildren();
  const display = (text || '').replace('请检查后调用独立确认接口。', '请检查下方申请内容，再确认提交。');
  const knownIds = new Set((sources || []).map((source) => source.chunk_id));
  const pattern = /[\[【]([a-zA-Z0-9_-]+)[\]】]/g;
  let lastIndex = 0;
  let match;
  while ((match = pattern.exec(display)) !== null) {
    if (match.index > lastIndex) {
      container.append(document.createTextNode(display.slice(lastIndex, match.index)));
    }
    const chunkId = match[1];
    if (knownIds.has(chunkId)) {
      const chip = make('button', 'cite-chip', `[${chunkId}]`);
      chip.type = 'button';
      chip.setAttribute('aria-label', `查看来源 ${chunkId}`);
      chip.addEventListener('click', () => highlightSource(chunkId));
      container.append(chip);
    } else {
      container.append(document.createTextNode(match[0]));
    }
    lastIndex = pattern.lastIndex;
  }
  if (lastIndex < display.length) {
    container.append(document.createTextNode(display.slice(lastIndex)));
  }
}

function renderSources(sources) {
  const root = $('#sources');
  root.replaceChildren();
  if (!sources?.length) {
    root.className = '';
    return;
  }
  root.className = 'sources';
  root.append(make('h3', '', `引用依据 · ${sources.length} 段原文`));
  for (const source of sources) {
    const details = make('details', 'source');
    details.dataset.chunkId = source.chunk_id;
    const heading = source.section ? `${source.title} · ${source.section}` : source.title;
    details.append(make('summary', '', `[${source.chunk_id}] ${heading} · ${source.source}`));
    details.append(make('p', '', source.text));
    root.append(details);
  }
}

function showSubmitted(runId, remainingDays) {
  if (currentRun?.run_id !== runId) return;
  $('#run-status').textContent = '申请已登记';
  $('#run-status').className = 'status good';
  const draft = currentRun.drafts[0];
  renderAnswer(
    `这份申请已登记到演示系统：从 ${draft.start_date} 开始，${draft.days} 天，原因：${draft.reason}。${remainingDays === undefined ? '' : `剩余年假 ${remainingDays} 天。`}下方执行记录保留的是草稿生成过程。`,
    currentRun.sources,
  );
}

function showCancelled(runId, remainingDays) {
  if (currentRun?.run_id !== runId) return;
  $('#run-status').textContent = '草稿已取消';
  $('#run-status').className = 'status muted-badge';
  const draft = currentRun.drafts[0];
  renderAnswer(
    `已取消草稿：从 ${draft.start_date} 开始，${draft.days} 天，原因：${draft.reason}。${remainingDays === undefined ? '' : `当前剩余年假 ${remainingDays} 天，未扣减余额。`}`,
    currentRun.sources,
  );
}

async function renderDrafts(drafts, runId) {
  const container = $('#drafts');
  container.replaceChildren();
  for (const draft of drafts || []) {
    const box = make('section', 'draft');
    box.append(make('h3', '', '检查申请内容'));
    const list = make('dl');
    for (const [label, value] of [
      ['开始日期', draft.start_date],
      ['请假天数', `${draft.days} 天`],
      ['请假原因', draft.reason],
    ]) {
      list.append(make('dt', '', label), make('dd', '', value));
    }
    const actions = make('div', 'draft-actions');
    const confirmButton = make('button', 'confirm-button', '确认提交这份申请');
    confirmButton.type = 'button';
    const cancelButton = make('button', 'secondary-button danger cancel-button', '取消草稿');
    cancelButton.type = 'button';
    actions.append(confirmButton, cancelButton);
    const note = make('p', 'draft-note', '草稿尚未提交，确认后才扣减演示余额。');
    box.append(list, actions, note);
    container.append(box);

    try {
      const latest = await api(`/drafts/${encodeURIComponent(draft.draft_id)}`);
      if (currentRun?.run_id !== runId) return;
      if (latest.status === 'submitted') {
        confirmButton.textContent = '这份申请已提交';
        confirmButton.disabled = true;
        cancelButton.hidden = true;
        note.textContent = '已登记到演示系统。重复确认不会再次扣减。';
        showSubmitted(runId);
      } else if (latest.status === 'cancelled') {
        confirmButton.textContent = '草稿已取消';
        confirmButton.disabled = true;
        cancelButton.hidden = true;
        note.textContent = '该草稿已取消，不会扣减年假余额。';
        showCancelled(runId);
      }
    } catch (error) {
      note.textContent = `无法读取当前申请状态：${error.message}`;
      confirmButton.disabled = true;
      cancelButton.disabled = true;
    }

    confirmButton.addEventListener('click', async () => {
      if (busy || confirmButton.disabled) return;
      confirmButton.disabled = true;
      cancelButton.disabled = true;
      confirmButton.textContent = '正在提交…';
      try {
        const submitted = await post(`/drafts/${encodeURIComponent(draft.draft_id)}/confirm`, {
          confirmation_token: draft.confirmation_token,
        });
        confirmButton.textContent = '这份申请已提交';
        cancelButton.hidden = true;
        note.textContent = `已登记到演示系统，剩余年假 ${submitted.remaining_days} 天。`;
        $('#balance').textContent = `${submitted.remaining_days} 天`;
        showSubmitted(runId, submitted.remaining_days);
        await Promise.allSettled([refreshDraftsList(), refreshStatus()]);
      } catch (error) {
        confirmButton.textContent = '确认提交这份申请';
        confirmButton.disabled = false;
        cancelButton.disabled = false;
        note.textContent = `提交未成功：${error.message}`;
      }
    });

    cancelButton.addEventListener('click', async () => {
      if (busy || cancelButton.disabled) return;
      confirmButton.disabled = true;
      cancelButton.disabled = true;
      cancelButton.textContent = '正在取消…';
      try {
        const cancelled = await post(`/drafts/${encodeURIComponent(draft.draft_id)}/cancel`, {
          confirmation_token: draft.confirmation_token,
        });
        confirmButton.textContent = '草稿已取消';
        cancelButton.hidden = true;
        note.textContent = `草稿已取消，剩余年假 ${cancelled.remaining_days} 天。`;
        $('#balance').textContent = `${cancelled.remaining_days} 天`;
        showCancelled(runId, cancelled.remaining_days);
        await Promise.allSettled([refreshDraftsList(), refreshStatus()]);
      } catch (error) {
        confirmButton.disabled = false;
        cancelButton.disabled = false;
        cancelButton.textContent = '取消草稿';
        note.textContent = `取消未成功：${error.message}`;
      }
    });
  }
}

function renderResult(run) {
  currentRun = run;
  $('#run-status').textContent = statuses[run.status] || run.status;
  $('#run-status').className = `status ${run.status === 'failed' ? 'bad' : run.status === 'completed' ? 'good' : 'pending'}`;
  renderAnswer(run.answer, run.sources);
  const copyButton = $('#copy-answer');
  copyButton.hidden = !run.answer;
  copyButton.textContent = '复制回答';
  const quality = run.quality;
  $('#quality').hidden = !quality || quality.status === 'not_applicable';
  if (quality) {
    $('#quality').className = `quality ${quality.warnings?.length ? 'warning' : ''}`;
    $('#quality').textContent = quality.warnings?.length
      ? `依据检查：${quality.warnings.map((item) => item.message).join('；')}`
      : '引用编号与已知数字未发现冲突。请结合原文核对回答。';
  }
  renderSources(run.sources);
  renderTrace(run);
  void renderDrafts(run.drafts, run.run_id);
}

async function refreshHistory() {
  const history = await api('/runs?limit=8');
  const root = $('#history-list');
  root.replaceChildren();
  if (!history.length) {
    root.append(make('p', 'muted', '还没有运行记录。完成一次查询后会显示在这里。'));
    return;
  }
  for (const run of history) {
    const button = make('button', 'history-button');
    button.append(make('p', 'history-preview', run.answer_preview || '查看这次运行'));
    button.type = 'button';
    button.disabled = busy;
    const historicalStatus = run.status === 'awaiting_confirmation'
      ? '草稿生成记录'
      : (statuses[run.status] || run.status);
    button.append(make('span', '', `${run.mode === 'live' ? '真实模型' : '规则演示'} · ${historicalStatus}`));
    button.addEventListener('click', async () => {
      if (busy) return;
      try {
        renderResult(await api(`/runs/${encodeURIComponent(run.run_id)}`));
        showError('');
        activateTab('trace');
      } catch (error) {
        showError(error.message);
      }
    });
    root.append(button);
  }
}

async function refreshDraftsList() {
  const items = await api('/drafts?limit=12');
  const root = $('#drafts-list');
  root.replaceChildren();
  if (!items.length) {
    root.append(make('p', 'muted', '暂无申请草稿记录。'));
    return;
  }
  for (const item of items) {
    const card = make('div', 'draft-list-item');
    const head = make('div', 'draft-list-head');
    head.append(make('strong', '', `${item.start_date} · ${item.days} 天`));
    const [label, cls] = draftStatuses[item.status] || [item.status, 'neutral'];
    head.append(make('span', `status ${cls}`, label));
    card.append(head);
    card.append(make('p', '', `原因：${item.reason}`));
    if (item.created_at) {
      card.append(make('p', '', `创建于 ${item.created_at.replace('T', ' ')}`));
    }
    root.append(card);
  }
}

async function refreshCatalog() {
  const [docs, skills] = await Promise.all([api('/knowledge'), api('/skills')]);
  const root = $('#catalog-list');
  root.replaceChildren();
  root.append(make('h3', 'catalog-subtitle', `已索引制度 · ${docs.length} 份`));
  for (const doc of docs) {
    const card = make('div', 'doc-card');
    card.append(make('strong', '', `${doc.title}`));
    card.append(make('p', '', `${doc.source} · ${doc.chunk_count} 段原文`));
    root.append(card);
  }
  root.append(make('h3', 'catalog-subtitle', `可用技能 · ${skills.length} 项`));
  for (const skill of skills) {
    const item = make('div', 'skill-item');
    item.append(make('strong', '', skill.name));
    item.append(make('p', '', skill.description));
    root.append(item);
  }
  catalogLoaded = true;
}

$('#request-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  const message = $('#request').value.trim();
  if (busy || !message) return;
  showError('');
  setBusy(true);
  $('#copy-answer').hidden = true;
  $('#run-status').textContent = '正在处理';
  $('#run-status').className = 'status neutral busy';
  $('#answer').textContent = '正在查询、核对并整理结果。真实模型可能需要多轮处理。';
  $('#sources').replaceChildren();
  $('#drafts').replaceChildren();
  $('#quality').hidden = true;
  $('#events').replaceChildren();
  $('#trace-empty').textContent = '结束后显示完整执行步骤。';
  $('#trace-empty').hidden = false;
  activateTab('trace');
  const started = Date.now();
  const timer = setInterval(() => {
    $('#duration').textContent = `${Math.floor((Date.now() - started) / 1000)} 秒`;
  }, 1000);
  try {
    renderResult(await post('/agent/run', { message }));
  } catch (error) {
    $('#run-status').textContent = '连接失败';
    $('#run-status').className = 'status bad';
    $('#answer').textContent = '没有收到处理结果，请先查看最近运行，确认是否已经生成草稿。';
    showError(error.message);
  } finally {
    clearInterval(timer);
    setBusy(false);
    await Promise.allSettled([refreshStatus(), refreshHistory(), refreshDraftsList()]);
  }
});

$('#request').addEventListener('input', updateCharCount);
$('#request').addEventListener('keydown', (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key === 'Enter' && !busy) {
    event.preventDefault();
    $('#request-form').requestSubmit();
  }
});

$('#clear-input').addEventListener('click', () => {
  if (busy) return;
  $('#request').value = '';
  updateCharCount();
  showError('');
  $('#request').focus();
});

$('#copy-answer').addEventListener('click', async () => {
  if (!currentRun?.answer) return;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(currentRun.answer);
      $('#copy-answer').textContent = '已复制';
    } else {
      throw new Error('clipboard unavailable');
    }
  } catch {
    $('#copy-answer').textContent = '复制失败';
  }
  setTimeout(() => {
    $('#copy-answer').textContent = '复制回答';
  }, 1500);
});

document.querySelectorAll('[data-example]').forEach((button) => {
  button.addEventListener('click', () => {
    const future = new Date(Date.now() + 7 * 86400000).toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' });
    const examples = {
      policy: '申请年假需要哪些信息？',
      expense: '差旅报销需要什么材料？',
      balance: '我还剩多少年假余额？',
      draft: `帮我申请年假2天，开始日期${future}，原因：家庭事务`,
      missing: '帮我申请年假2天',
    };
    $('#request').value = examples[button.dataset.example];
    updateCharCount();
    $('#request').focus();
  });
});

document.querySelectorAll('.aside-tab').forEach((tab, index, allTabs) => {
  tab.addEventListener('click', () => activateTab(tab.dataset.tab));
  tab.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
      event.preventDefault();
      const delta = event.key === 'ArrowRight' ? 1 : -1;
      const next = allTabs[(index + delta + allTabs.length) % allTabs.length];
      next.focus();
      activateTab(next.dataset.tab);
    }
  });
});

$('#refresh-history').addEventListener('click', () => {
  void refreshHistory().catch((error) => showError(error.message));
});
$('#refresh-drafts').addEventListener('click', () => {
  void refreshDraftsList().catch((error) => showError(error.message));
});
$('#refresh-catalog').addEventListener('click', () => {
  void refreshCatalog().catch((error) => showError(error.message));
});

updateCharCount();
void Promise.all([refreshStatus(), refreshHistory()]).catch((error) => {
  $('#connection').textContent = '连接失败';
  showError(`服务不可用：${error.message}`);
});

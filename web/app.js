'use strict';
const $ = (selector) => document.querySelector(selector);
const statuses = {completed:'本轮完成',needs_input:'需要补充信息',awaiting_confirmation:'等待你确认',failed:'处理失败'};
const labels = {read_skill:'读取办理步骤',search_knowledge:'查询制度依据',get_leave_balance:'查询当前余额',create_leave_draft:'校验并生成草稿'};
let busy = false;
let currentRun = null;
const make = (tag, className, text) => { const node = document.createElement(tag); if(className) node.className = className; if(text !== undefined) node.textContent = text; return node; };
async function api(path, options={}) {
  const response = await fetch(path, options);
  const payload = await response.json();
  if(!response.ok) {
    const detail = typeof payload.detail === 'string' ? payload.detail : '请求未通过校验，请检查填写的信息。';
    throw new Error(detail);
  }
  return payload;
}
function post(path, body) { return api(path, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}); }
function showError(text) { $('#request-error').textContent = text; $('#request-error').hidden = !text; }
function setBusy(value) {
  busy = value;
  $('#send').disabled = value;
  $('#send').textContent = value ? '正在处理…' : '开始处理';
  $('#request').disabled = value;
  document.querySelectorAll('[data-example],.history-button,.confirm-button').forEach(button => { button.disabled = value; });
  $('.result').setAttribute('aria-busy', String(value));
}
async function refreshStatus() {
  const [health, balance] = await Promise.all([api('/health'),api('/balance')]);
  $('#connection').textContent = health.mode === 'live' ? `真实模型 ${health.model}` : '规则演示';
  $('#balance').textContent = `${balance.remaining_days} 天`;
  $('#mode-note').textContent = health.mode === 'live'
    ? (health.key_configured ? '正在使用真实模型。制度结论可在回答下方核对来源。' : '真实模型尚未配置密钥。请先在本机 .env 填写配置并重启服务。')
    : '当前为规则演示模式。填写本机模型配置并重启后，可验证真实模型表现。';
}
function renderTrace(run) {
  $('#events').replaceChildren();
  $('#trace-empty').hidden = Boolean(run.events?.length);
  for(const event of run.events || []) {
    const item = make('li', event.ok === false || event.type === 'error' ? 'error' : '');
    const title = event.type === 'model' ? `模型判断 · 第 ${event.step} 轮`
      : event.type === 'tool' ? (labels[event.name] || '工具校验')
      : event.type === 'quality_repair' || event.type === 'quality_check' ? '检查回答依据' : '运行提示';
    item.append(make('strong','',title));
    item.append(make('span','',event.error || event.message || (event.ok === false ? '未通过校验' : `${event.duration_ms ?? 0} ms`)));
    $('#events').append(item);
  }
  $('#duration').textContent = `${(run.duration_ms / 1000).toFixed(2)} 秒`;
  $('#run-meta').replaceChildren(make('div','',`运行编号 ${run.run_id}`), make('div','',`模型 ${run.model || '规则演示'} · 已记录 ${run.usage?.total_tokens ?? 0} tokens`));
  $('#run-meta').hidden = false;
}
function renderSources(sources) {
  $('#sources').replaceChildren();
  if(!sources?.length) return;
  $('#sources').className = 'sources';
  $('#sources').append(make('h3','',`引用依据 · ${sources.length} 段原文`));
  for(const source of sources) {
    const details = make('details','source');
    details.append(make('summary','',`[${source.chunk_id}] ${source.title} · ${source.source}`));
    details.append(make('p','',source.text));
    $('#sources').append(details);
  }
}
function showSubmitted(runId, remainingDays) {
  if(currentRun?.run_id !== runId) return;
  $('#run-status').textContent = '申请已登记';
  $('#run-status').className = 'status good';
  const draft = currentRun.drafts[0];
  $('#answer').textContent = `这份申请已登记到演示系统：从 ${draft.start_date} 开始，${draft.days} 天，原因：${draft.reason}。${remainingDays === undefined ? '' : `剩余年假 ${remainingDays} 天。`}下方执行记录保留的是草稿生成过程。`;
}
async function renderDrafts(drafts, runId) {
  $('#drafts').replaceChildren();
  for(const draft of drafts || []) {
    const box = make('section','draft');
    box.append(make('h3','', '检查申请内容'));
    const list = make('dl');
    for(const [label,value] of [['开始日期',draft.start_date],['请假天数',`${draft.days} 天`],['请假原因',draft.reason]]) {
      list.append(make('dt','',label),make('dd','',value));
    }
    const button = make('button','confirm-button','确认提交这份申请');
    button.type = 'button';
    const note = make('p','draft-note','草稿尚未提交，确认后才扣减演示余额。');
    box.append(list,button,note);
    $('#drafts').append(box);
    try {
      const latest = await api(`/drafts/${encodeURIComponent(draft.draft_id)}`);
      if(currentRun?.run_id !== runId) return;
      if(latest.status === 'submitted') {
        button.textContent = '这份申请已提交'; button.disabled = true;
        note.textContent = '已登记到演示系统。重复确认不会再次扣减。';
        showSubmitted(runId);
      }
    } catch(error) { note.textContent = `无法读取当前申请状态：${error.message}`; button.disabled = true; }
    button.addEventListener('click', async () => {
      if(busy || button.disabled) return;
      button.disabled = true; button.textContent = '正在提交…';
      try {
        const submitted = await post(`/drafts/${encodeURIComponent(draft.draft_id)}/confirm`,{confirmation_token:draft.confirmation_token});
        button.textContent = '这份申请已提交';
        note.textContent = `已登记到演示系统，剩余年假 ${submitted.remaining_days} 天。`;
        $('#balance').textContent = `${submitted.remaining_days} 天`;
        showSubmitted(runId,submitted.remaining_days);
      } catch(error) {
        button.textContent = '确认提交这份申请'; button.disabled = false;
        note.textContent = `提交未成功：${error.message}`;
      }
    });
  }
}
function renderResult(run) {
  currentRun = run;
  $('#run-status').textContent = statuses[run.status] || run.status;
  $('#run-status').className = `status ${run.status === 'failed' ? 'bad' : run.status === 'completed' ? 'good' : 'pending'}`;
  $('#answer').textContent = run.answer.replace('请检查后调用独立确认接口。','请检查下方申请内容，再确认提交。');
  const quality = run.quality;
  $('#quality').hidden = !quality || quality.status === 'not_applicable';
  if(quality) {
    $('#quality').className = `quality ${quality.warnings?.length ? 'warning' : ''}`;
    $('#quality').textContent = quality.warnings?.length
      ? `依据检查：${quality.warnings.map(item => item.message).join('；')}`
      : '引用编号与已知数字未发现冲突。请结合原文核对回答。';
  }
  renderSources(run.sources);
  renderTrace(run);
  void renderDrafts(run.drafts,run.run_id);
}
async function refreshHistory() {
  const history = await api('/runs?limit=6');
  $('#history-list').replaceChildren();
  if(!history.length) { $('#history-list').append(make('p','muted','还没有运行记录。完成一次查询后会显示在这里。')); return; }
  for(const run of history) {
    const button = make('button','history-button');
    button.append(make('p','history-preview',run.answer_preview || '查看这次运行'));
    button.type = 'button'; button.disabled = busy;
    const historicalStatus = run.status === 'awaiting_confirmation' ? '草稿生成记录' : (statuses[run.status] || run.status);
    button.append(make('span','',`${run.mode === 'live' ? '真实模型' : '规则演示'} · ${historicalStatus}`));
    button.addEventListener('click',async () => { if(busy) return; try { renderResult(await api(`/runs/${encodeURIComponent(run.run_id)}`)); showError(''); } catch(error) { showError(error.message); } });
    $('#history-list').append(button);
  }
}
$('#request-form').addEventListener('submit',async event => {
  event.preventDefault();
  const message = $('#request').value.trim();
  if(busy || !message) return;
  showError(''); setBusy(true);
  $('#run-status').textContent = '正在处理'; $('#run-status').className = 'status neutral busy';
  $('#answer').textContent = '正在查询、核对并整理结果。真实模型可能需要多轮处理。';
  $('#sources').replaceChildren(); $('#drafts').replaceChildren(); $('#quality').hidden = true;
  $('#events').replaceChildren(); $('#trace-empty').textContent = '结束后显示完整执行步骤。'; $('#trace-empty').hidden = false;
  const started = Date.now();
  const timer = setInterval(() => { $('#duration').textContent = `${Math.floor((Date.now()-started)/1000)} 秒`; },1000);
  try { renderResult(await post('/agent/run',{message})); }
  catch(error) { $('#run-status').textContent = '连接失败'; $('#run-status').className = 'status bad'; $('#answer').textContent = '没有收到处理结果，请先查看最近运行，确认是否已经生成草稿。'; showError(error.message); }
  finally { clearInterval(timer); setBusy(false); await Promise.allSettled([refreshStatus(),refreshHistory()]); }
});
document.querySelectorAll('[data-example]').forEach(button => button.addEventListener('click',()=> {
  const future = new Date(Date.now()+7*86400000).toLocaleDateString('sv-SE',{timeZone:'Asia/Shanghai'});
  const examples = {policy:'申请年假需要哪些信息？',balance:'我还剩多少年假余额？',draft:`帮我申请年假2天，开始日期${future}，原因：家庭事务`};
  $('#request').value = examples[button.dataset.example]; $('#request').focus();
}));
$('#refresh-history').addEventListener('click',()=> { void refreshHistory().catch(error => showError(error.message)); });
void Promise.all([refreshStatus(),refreshHistory()]).catch(error => { $('#connection').textContent = '连接失败'; showError(`服务不可用：${error.message}`); });

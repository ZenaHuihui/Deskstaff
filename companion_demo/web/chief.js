/* 幕僚 · Chief of Staff — 开发者控制台（无外部依赖） */
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function clear(el) { while (el && el.firstChild) el.removeChild(el.firstChild); }

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = String(v);
      else if (k === 'dataset') Object.assign(el.dataset, v);
      else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : String(v));
    }
  }
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.appendChild(typeof c === 'string' || typeof c === 'number' ? document.createTextNode(String(c)) : c);
  }
  return el;
}

const TASK_STATE = {
  PLANNING: ['规划中', 'blue'], AWAITING_APPROVAL: ['待审批', 'amber'], RUNNING: ['执行中', 'blue'],
  WAITING_USER: ['等待用户', 'amber'], WAITING_EXTERNAL: ['等待外部', 'purple'], VERIFYING: ['校验中', 'blue'],
  COMMITTING: ['提交中', 'blue'], COMPLETED: ['已完成', 'green'], FAILED: ['失败', 'red'],
  CANCELED: ['已取消', 'gray'], EXPIRED: ['已过期', 'gray'], GATE_DENIED: ['已拒绝', 'gray'],
};
const STEP_STATE = {
  PENDING: ['待执行', 'gray'], WAITING_APPROVAL: ['待审批', 'amber'], RUNNING: ['执行中', 'blue'],
  COMPLETED: ['完成', 'green'], FAILED: ['失败', 'red'], CANCELED: ['已取消', 'gray'], BLOCKED: ['已阻止', 'red'],
};
const JOB_STATE = {
  DISPATCHING: ['派发中', 'blue'], EXTERNAL_QUEUED: ['远端排队', 'blue'], EXTERNAL_RUNNING: ['远端执行', 'purple'],
  NEEDS_INPUT: ['需补充输入', 'amber'], NEEDS_AUTH: ['需授权', 'amber'], RESULT_VALIDATING: ['结果校验中', 'blue'],
  COMPLETED: ['已完成', 'green'], FAILED: ['失败', 'red'], CANCELED: ['已取消', 'gray'], REJECTED: ['被拒绝', 'red'],
  TIMED_OUT: ['超时', 'red'], VALIDATION_FAILED: ['校验失败', 'red'], PROTOCOL_ERROR: ['协议错误', 'red'], EXPIRED: ['已过期', 'gray'],
};
const APPROVAL_STATE = { pending: ['待审批', 'amber'], approved: ['已批准', 'green'], rejected: ['已拒绝', 'red'], canceled: ['已取消', 'gray'], expired: ['已过期', 'gray'] };
const TRIAL_STATE = { active: ['试聘中', 'blue'], adopted: ['已录用', 'green'], eliminated: ['已淘汰', 'gray'] };
const LEVEL_CLASS = { L0: 'gray', L1: 'blue', L2: 'amber', L3: 'red', L4: 'red' };
const MEMORY_TYPE = { semantic: ['语义', 'blue'], episodic: ['情景', 'purple'], procedural: ['程序性', 'green'] };
const TAB_INFO = {
  chat: ['对话与任务', '实时对话 / 立项分流 / 审批与外部委派'],
  duplex: ['实时双工', 'MiniCPM-o-4.5-Realtime audio / video 双工 · 输入开关 · 流式输入与输出'],
  tasks: ['任务与审批', '显式任务状态机 · 出站知情同意 · 外部任务生命周期 · 结果隔离区'],
  personas: ['人格试聘', '标准协议 chief.persona/v1 · 自定义人格 · 独立试聘会话 · 可用即录用，不用即销毁'],
  a2a: ['A2A 连接', 'A2A v1.0 · Agent Card · Egress Gate · ExternalJob · 哈希链审计'],
  knowledge: ['记忆与模型', '模型连接 · 向量检索 · 长期记忆'],
  debug: ['后台调试台', 'Duplex 输入采集 · 流式写入 · 原始事件 · 全局总线 · HTTP 回放（开发者内部使用）'],
  proactive: ['主动侦测测试', '实时双工感知回放 → 调用模型侦测五幕演示行为：入座唤醒 / 中途打断 / 屏幕停滞 / 指代消解 / 离开休眠'],
};

const state = {
  status: null, personas: [], trials: [], tasks: [], approvals: [], agents: [], grants: [], jobs: [],
  audits: [], auditChain: null, artifacts: [], memories: [], memoryStatus: null,
  mainSession: null, mainMessages: [], selectedTaskId: null, selectedTask: null,
  selectedTrialId: null, trialMessages: [], activeTab: 'chat', busy: {}, lastIntent: null, lastHits: [],
  probe: null, memorySearch: null, sse: 'connecting',
  duplexCapabilities: null, duplexSessions: [], duplexCurrent: null, duplexEvents: [], duplexTranscript: '',
  duplexSource: null, duplexFeed: { audio: false, video: false, audioTimer: null, videoTimer: null, audioSent: 0, videoSent: 0 },
  duplexCapture: { mic: null, camera: null, screen: null, lastError: '' },
  personaEditingId: null, personaSchema: null, personaCustomDir: '',
};

function fmtTime(ts) {
  if (!ts) return '—';
  const d = new Date(ts);
  if (isNaN(d.getTime())) return String(ts);
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
}
function shortHash(s, n = 12) { return s ? String(s).slice(0, n) + (String(s).length > n ? '…' : '') : '—'; }
function b64Bytes(b64) { if (!b64) return 0; const s = String(b64); const pad = s.endsWith('==') ? 2 : (s.endsWith('=') ? 1 : 0); return Math.max(0, Math.floor(s.length * 3 / 4) - pad); }
function fmtShortBytes(n) { n = Number(n) || 0; if (n < 1024) return n + 'B'; if (n < 1048576) return (n / 1024).toFixed(1) + 'KB'; return (n / 1048576).toFixed(2) + 'MB'; }
function f32ToB64(f32) {
  const buf = new ArrayBuffer(f32.length * 4); const view = new DataView(buf);
  for (let i = 0; i < f32.length; i += 1) view.setFloat32(i * 4, f32[i], true);
  const bytes = new Uint8Array(buf); let binary = ''; const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  return btoa(binary);
}
function chip(label, cls = 'gray') { return h('span', { class: 'chip ' + cls }, label); }
function stateChip(map, key, fallback) {
  const entry = map[key] || fallback || [key || '未知', 'gray'];
  return chip(entry[0], entry[1]);
}
function personaName(id) { const p = state.personas.find(x => x.id === id); return p ? p.name : (id || ''); }
function toast(message, kind = '') {
  const el = $('#toast');
  el.textContent = message;
  el.className = 'toast ' + (kind || '');
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => { el.className = 'toast hidden'; }, kind === 'err' ? 5200 : 3600);
}

async function api(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
  const res = await fetch(path, opts);
  const ct = res.headers.get('content-type') || '';
  const data = ct.includes('application/json') ? await res.json() : await res.text();
  if (!res.ok) {
    const msg = (data && data.error && data.error.message) || (typeof data === 'string' ? data : '') || ('HTTP ' + res.status);
    const error = new Error(msg);
    error.status = res.status;
    error.data = data;
    throw error;
  }
  return data;
}

/* ------------------------------------------------------------------ tabs */
function switchTab(tab) {
  state.activeTab = tab;
  $$('#nav button').forEach(b => b.classList.toggle('active', b.dataset.tab === tab));
  $$('.view').forEach(v => v.classList.toggle('active', v.id === 'view-' + tab));
  const info = TAB_INFO[tab] || ['幕僚', ''];
  $('#view-title').textContent = info[0];
  $('#view-sub').textContent = info[1];
  if (tab === 'tasks') scheduleRefresh('tasks');
  if (tab === 'duplex') refreshDuplex().catch(() => {});
  if (tab === 'a2a') scheduleRefresh('a2a');
  if (tab === 'personas') scheduleRefresh('personas');
  if (tab === 'knowledge') scheduleRefresh('memory');
  if (tab === 'debug' && window.ChiefDebug && typeof window.ChiefDebug.activate === 'function') {
    window.ChiefDebug.activate().catch(() => {});
  }
  if (tab === 'proactive' && window.ChiefProactive && typeof window.ChiefProactive.activate === 'function') {
    window.ChiefProactive.activate().catch(() => {});
  }
}

/* ----------------------------------------------------------------- status */
function renderStatus() {
  const st = state.status;
  if (!st) return;
  const m = st.model || {};
  const rt = m.realtime || {};
  const emb = st.embedding || {};
  const persona = st.persona && st.persona.active ? st.persona.active : null;

  const modelPill = $('#pill-model');
  const isMock = m.provider === 'mock';
  const modelOk = isMock || rt.api_key_configured !== false;
  modelPill.textContent = '模型 ' + (rt.model || m.display_name || '—');
  modelPill.className = 'pill ' + (modelOk ? 'ok' : 'warn');
  modelPill.title = isMock ? '本地 Mock 模型（零 Key）' : ('adapter=' + (rt.adapter || '') + ' · endpoint=' + (rt.endpoint || '') + ' · key=' + (rt.api_key_source || ''));

  const embPill = $('#pill-embed');
  const embOk = !emb.is_fallback && (!emb.api_key_required || emb.api_key_configured !== false);
  embPill.textContent = 'Embedding ' + (emb.model || '—');
  embPill.className = 'pill ' + (embOk ? 'ok' : (emb.is_fallback ? 'warn' : 'err'));
  embPill.title = 'provider=' + (emb.provider || '') + ' · mode=' + (emb.mode || '') + ' · dim=' + (emb.dimension || 0);

  const pPill = $('#pill-persona');
  pPill.textContent = '人格 ' + (persona ? persona.name + ' · ' + persona.archetype : '—');
  pPill.className = 'pill ok';

  $('#side-model').textContent = isMock ? 'Mock 模型' : (rt.model || m.provider || '—');
  $('#side-engine').textContent = st.persona?.engine === 'vector' ? '五维向量 · 第 24 层' : '提示词';
  $('#side-embed').textContent = (emb.model || '—').split('/').pop();
  $('#side-persona').textContent = persona ? persona.name + ' · ' + persona.archetype : '—';

  const warnings = st.warnings || [];
  const warnBox = $('#warnings');
  clear(warnBox);
  if (warnings.length) {
    warnBox.classList.remove('hidden');
    warnings.forEach(w => warnBox.appendChild(h('p', null, '⚠ ' + w)));
  } else { warnBox.classList.add('hidden'); }

  renderChatPersona();
  renderModelStatus();
  renderEmbeddingStatus();
  renderEmbeddingCatalog();
  renderA2AStatus();
}

function kvRow(label, value, valueClass) {
  return h('div', { class: 'kv-row' }, h('span', null, label), h('b', { class: valueClass || '' }, value == null || value === '' ? '—' : String(value)));
}

function renderModelStatus() {
  const box = $('#model-status'); if (!box || !state.status) return;
  clear(box);
  const m = state.status.model || {};
  const rt = m.realtime || {};
  box.appendChild(kvRow('Provider', m.provider));
  box.appendChild(kvRow('展示名', m.display_name));
  box.appendChild(kvRow('Adapter', rt.adapter));
  box.appendChild(kvRow('Model', rt.model));
  box.appendChild(kvRow('Endpoint', rt.endpoint, 'small'));
  if (rt.api_key_required === false) {
    box.appendChild(kvRow('连接', '本机端口 · 无需 API Key'));
  } else {
    box.appendChild(kvRow('API Key', rt.api_key_configured ? '已配置（' + (rt.api_key_source || 'env') + '）' : '未配置', rt.api_key_configured ? '' : 'error-text'));
    box.appendChild(kvRow('API Key 环境变量', rt.api_key_env || 'MAP_API_KEY'));
  }
  box.appendChild(kvRow('人格引擎', $('#side-engine').textContent));
  if (rt.stream_url) {
    box.appendChild(kvRow('SSE', rt.stream_url, 'small'));
    box.appendChild(h('p', { class: 'muted' }, '短文本使用 HTTP 流式接口，长文本和图片通过 WebSocket 分块提交。'));
  } else if (m.provider === 'minicpm_realtime') {
    box.appendChild(h('p', { class: 'muted' }, '远程 MiniCPM 通过 MAP WebSocket 的 chat 模式调用。'));
  }
}

function renderEmbeddingStatus() {
  const box = $('#embedding-status'); if (!box || !state.status) return;
  clear(box);
  const emb = state.status.embedding || {};
  const vs = state.status.vector_store || {};
  box.appendChild(kvRow('Provider', emb.provider));
  box.appendChild(kvRow('模式', emb.mode));
  box.appendChild(kvRow('模型', emb.model));
  box.appendChild(kvRow('Endpoint', emb.endpoint, 'small'));
  box.appendChild(kvRow('向量维度', emb.dimension || vs.dimension || '自动'));
  box.appendChild(kvRow('API Key', emb.api_key_required === false ? '无需配置' : (emb.api_key_configured ? '已配置' : '未配置（' + (emb.api_key_env || 'EMBEDDING_API_KEY') + '）')));
  box.appendChild(kvRow('向量索引', (vs.indexed_vectors ?? 0) + ' / ' + (vs.total_memories ?? 0) + ' 条 · ' + (vs.provider || '')));
  box.appendChild(kvRow('空间签名', shortHash(emb.signature || '', 34), 'small'));
  const probeBox = $('#probe-result');
  if (state.probe) {
    probeBox.textContent = state.probe.ok
      ? '连接检查通过：返回 ' + state.probe.embedding.dimension + ' 维向量（' + state.probe.embedding.model + '）'
      : '连接检查失败：' + (state.probe.embedding.error || '未知错误');
    probeBox.style.color = state.probe.ok ? 'var(--green)' : 'var(--red)';
  } else {
    probeBox.textContent = '';
  }
}

function renderEmbeddingCatalog() {
  const box = $('#embedding-catalog'); if (!box || !state.status) return;
  clear(box);
  if (state.status.model?.provider === 'hackson' && state.status.embedding?.model === 'Qwen3-Embedding-0.6B') {
    for (const [title, detail] of [
      ['独立嵌入服务', 'N1X 上的 Qwen3 通过本机 8001 端口提供向量。每条输入最多处理 2048 个 token。'],
      ['记忆如何保存', '点击「离线整理记忆」，由 MiniCPM 提取本轮主会话中的长期信息。Qwen3 将记忆编码为 1024 维向量，保存在 Mac 本地。'],
      ['对话如何使用记忆', '主会话按语义相关度、重要度和时间检索最多 3 条记忆。可在对话旁查看本次命中的内容。试聘会话独立。']
    ]) {
      box.appendChild(h('div', { class: 'catalog-card' }, h('b', null, title), h('div', null, detail)));
    }
    return;
  }
  const catalog = state.status.embedding_catalog || [];
  catalog.forEach(item => {
    box.appendChild(h('div', { class: 'catalog-card' },
      h('b', null, item.label),
      h('div', null, 'provider: ', h('code', null, item.provider)),
      h('div', null, '推荐: ', h('code', null, item.recommended_model), ' · 备选: ', h('code', null, (item.alternatives || []).join(', ') || '—')),
      h('div', { class: 'muted', style: 'margin-top:4px' }, item.notes)
    ));
  });
  box.appendChild(h('div', { class: 'catalog-card' },
    h('b', null, '为什么默认远程用 Qwen3-Embedding-0.6B'),
    h('div', null, 'Apache-2.0、1024 维、32K 上下文、中文语义强，硅基流动等平台有 OpenAI 兼容 /v1/embeddings；体量小（0.6B），后续可用 vLLM / SGLang / Ollama / llama.cpp 在本地起同形状服务。'),
    h('div', { class: 'muted', style: 'margin-top:4px' }, '备选 BAAI/bge-m3（1024 维、8K、MIT）适合长文档与多语种；切换模型或 provider 时签名变化会自动重建向量索引。')
  ));
}

/* ------------------------------------------------------------------- chat */
function describePersona(p) {
  const v = p.personality;
  if (!v) return '提示词人格';
  return '第 24 层向量 · 开放 ' + v.openness + ' · 尽责 ' + v.conscientiousness +
    ' · 外向 ' + v.extraversion + ' · 宜人 ' + v.agreeableness + ' · 情绪稳定 ' + v.emotional_stability;
}

function renderChatPersona() {
  const box = $('#chat-persona-card'); if (!box) return;
  clear(box);
  const activeId = state.status?.persona?.active_id;
  const p = state.personas.find(x => x.id === activeId);
  $('#chat-persona-name').textContent = p ? p.name + '（' + p.archetype + '）' : '—';
  if (!p) { box.textContent = '—'; return; }
  box.appendChild(h('div', null, h('b', null, p.name), ' · ' + p.mbti + ' · ' + p.archetype));
  box.appendChild(h('div', { style: 'margin-top:4px' }, '“' + p.tagline + '”'));
  box.appendChild(h('div', { class: 'muted', style: 'margin-top:6px' }, describePersona(p)));
}

function renderIntent() {
  const box = $('#chat-last-intent'); if (!box) return;
  clear(box);
  const intent = state.lastIntent;
  if (!intent) { box.className = 'intent-box muted'; box.textContent = '发送一条消息后，这里会显示意图路由结果与命中记忆。'; return; }
  box.className = 'intent-box';
  const channelLabel = { chat: '接话（实时通道）', task: '立项（立项通道）', clarify: '澄清' }[intent.channel] || intent.channel;
  box.appendChild(h('div', { class: 'kv' }, h('span', null, '通道'), h('b', null, channelLabel)));
  box.appendChild(h('div', { class: 'kv' }, h('span', null, '置信度'), h('b', null, Number(intent.confidence || 0).toFixed(2))));
  box.appendChild(h('div', { class: 'kv' }, h('span', null, '来源'), h('b', null, intent.source || '—')));
  box.appendChild(h('div', { class: 'kv' }, h('span', null, '理由'), h('b', null, intent.reason || '—')));
  if (intent.objective) box.appendChild(h('div', { class: 'muted', style: 'margin-top:6px' }, '目标：' + intent.objective));
  const info = state.lastInference;
  if (info) {
    box.appendChild(h('div', { class: 'muted' }, '模型首字 ' + info.first_text_ms +
      ' ms · 向量注入 ' + info.injection_steps + ' 次'));
  }
  const hits = state.lastHits || [];
  if (hits.length) {
    const wrap = h('div', { style: 'margin-top:8px' }, h('div', { class: 'muted' }, '命中长期记忆：'));
    hits.forEach(hit => wrap.appendChild(h('div', { class: 'muted', style: 'margin-top:3px' }, '· ' + (hit.content || '').slice(0, 72))));
    box.appendChild(wrap);
  }
}

function renderChat() {
  const box = $('#chat-messages'); if (!box) return;
  clear(box);
  if (!state.mainMessages.length) {
    box.appendChild(h('div', { class: 'empty' }, '还没有对话。发一句“你好”，或点下面的示例开始。'));
  }
  state.mainMessages.forEach(m => box.appendChild(renderMessage(m)));
  box.scrollTop = box.scrollHeight;
  renderIntent();
}

function renderMessage(m) {
  const isUser = m.role === 'user';
  const pName = personaName(m.persona_id) || '幕僚';
  const meta = h('div', { class: 'msg-meta' }, h('span', null, isUser ? '你' : pName), h('span', null, fmtTime(m.ts)));
  if (m.meta && m.meta.channel === 'task') meta.appendChild(chip('立项', 'blue'));
  if (m.meta && m.meta.channel === 'task_report') meta.appendChild(chip(m.meta.failed ? '任务未完成' : '任务汇报', m.meta.failed ? 'red' : 'green'));
  const body = h('div', { class: 'msg-body' }, meta, h('div', { class: 'bubble', text: m.content || '' }));
  if (m.meta && m.meta.task_id) {
    body.appendChild(h('div', { class: 'msg-extra' },
      h('button', { class: 'btn tiny', type: 'button', onclick: () => { switchTab('tasks'); selectTask(m.meta.task_id); } }, '查看任务详情 →')));
  }
  return h('div', { class: 'msg ' + (isUser ? 'user' : 'assistant') },
    h('div', { class: 'msg-avatar' }, isUser ? '你' : (pName[0] || '幕')), body);
}

async function loadMainMessages() {
  const data = await api('GET', '/api/chief/sessions/main');
  state.mainSession = data.session;
  state.mainMessages = data.messages || [];
  renderChat();
}

async function streamChat(payload, onText) {
  const response = await fetch('/api/chief/chat/stream', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload)
  });
  if (!response.ok) {
    const error = await response.json();
    throw new Error(error.error?.message || 'HTTP ' + response.status);
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) throw new Error('推理连接提前关闭');
      buffer += value;
      const events = buffer.split('\n\n');
      buffer = events.pop();
      for (const event of events) {
        if (!event.startsWith('data: ')) continue;
        const item = JSON.parse(event.slice(6));
        if (item.event === 'error') throw new Error(item.message);
        if (item.event === 'delta') onText(item.text);
        if (item.event === 'done') return item;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

async function sendMainChat(ev) {
  if (ev) ev.preventDefault();
  if (state.busy.chat) return;
  const input = $('#chat-input');
  const text = input.value.trim();
  if (!text) return;
  state.busy.chat = true;
  $('#chat-send').disabled = true;
  state.mainMessages.push({ id: 'tmp-' + Date.now(), role: 'user', content: text, persona_id: state.status?.persona?.active_id, meta: {}, ts: new Date().toISOString() });
  input.value = '';
  renderChat();
  const typing = h('div', { class: 'msg assistant', id: 'typing-indicator' },
    h('div', { class: 'msg-avatar' }, '幕'), h('div', { class: 'msg-body' }, h('div', { class: 'bubble muted' }, '正在思考…')));
  $('#chat-messages').appendChild(typing);
  $('#chat-messages').scrollTop = $('#chat-messages').scrollHeight;
  try {
    const force = $('#chat-channel').value || undefined;
    const payload = { message: text };
    if (force) payload.force_channel = force;
    let partial = '';
    const res = await streamChat(payload, delta => {
      partial += delta;
      const bubble = $('.bubble', typing);
      bubble.textContent = partial;
      bubble.classList.remove('muted');
      $('#chat-messages').scrollTop = $('#chat-messages').scrollHeight;
    });
    state.lastInference = res.inference || null;
    state.lastIntent = res.intent || null;
    state.lastHits = res.memories || [];
    if (res.task) {
      state.selectedTaskId = res.task.id;
      await refreshTasks();
      if (res.task.state === 'AWAITING_APPROVAL') toast('已立项并生成待审批项：请到「任务与审批」查看载荷预览并批准。', '');
      else if (res.task.state === 'FAILED') toast('任务失败：' + (res.task.error || '未知原因'), 'err');
      else toast('已立项：' + (res.task.title || ''), 'ok');
    }
    if (res.memory_warning) toast(res.memory_warning, '');
    await loadMainMessages();
    scheduleRefresh('status');
  } catch (err) {
    if (!input.value) input.value = text;
    toast('发送失败：' + err.message, 'err');
    try { await loadMainMessages(); } catch (_) { /* ignore */ }
  } finally {
    state.busy.chat = false;
    $('#chat-send').disabled = false;
    const t = $('#typing-indicator'); if (t) t.remove();
    renderChat();
  }
}

/* ------------------------------------------------------------------ tasks */
function renderTaskList() {
  const box = $('#task-list'); if (!box) return;
  clear(box);
  const pending = state.approvals.filter(a => a.state === 'pending').length;
  const badge = $('#badge-approvals');
  if (pending > 0) { badge.textContent = String(pending); badge.classList.remove('hidden'); }
  else badge.classList.add('hidden');
  if (!state.tasks.length) { box.appendChild(h('div', { class: 'empty' }, '还没有任务。到「对话与任务」发送一个任务型请求。')); return; }
  state.tasks.forEach(t => {
    const item = h('div', { class: 'task-item' + (t.id === state.selectedTaskId ? ' active' : ''), onclick: () => selectTask(t.id) },
      h('div', { class: 'task-item-top' }, h('div', { class: 'task-title' }, t.title || t.objective), stateChip(TASK_STATE, t.state)),
      h('div', { class: 'task-meta' },
        h('span', null, fmtTime(t.created_at)),
        h('span', null, '步骤 ' + t.steps_done + '/' + t.step_count),
        h('span', null, '规划 ' + (t.planner_source === 'model' ? '模型' : '兜底')),
        t.pending_approvals > 0 ? chip('待审批 ' + t.pending_approvals, 'amber') : null,
        t.error ? chip('有错误', 'red') : null
      ));
    box.appendChild(item);
  });
}

async function refreshTasks() {
  const [tasksData, approvalsData] = await Promise.all([
    api('GET', '/api/chief/tasks'),
    api('GET', '/api/chief/approvals'),
  ]);
  state.tasks = tasksData.tasks || [];
  state.approvals = approvalsData.approvals || [];
  renderTaskList();
  if (state.selectedTaskId) await selectTask(state.selectedTaskId, { silent: true });
}

async function selectTask(taskId, opts = {}) {
  if (!taskId) return;
  try {
    const data = await api('GET', '/api/chief/tasks/' + encodeURIComponent(taskId));
    state.selectedTaskId = taskId;
    state.selectedTask = data.task;
    renderTaskList();
    renderTaskDetail();
  } catch (err) {
    if (!opts.silent) toast('读取任务失败：' + err.message, 'err');
  }
}

function renderTaskDetail() {
  const box = $('#task-detail'); if (!box) return;
  clear(box);
  const t = state.selectedTask;
  if (!t) { box.appendChild(h('div', { class: 'empty' }, '选择左侧一个任务查看详情。')); return; }

  const finalStates = ['COMPLETED', 'FAILED', 'CANCELED', 'EXPIRED', 'GATE_DENIED'];
  const head = h('div', { class: 'detail-head' },
    h('div', null,
      h('div', { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:5px' }, stateChip(TASK_STATE, t.state), chip('规划：' + (t.planner_source === 'model' ? '模型结构化提案' : '确定性兜底'), t.planner_source === 'model' ? 'blue' : 'gray')),
      h('h3', { class: 'detail-title' }, t.title || '任务'),
      h('div', { class: 'detail-sub' }, t.id + ' · 创建 ' + fmtTime(t.created_at) + (t.completed_at ? ' · 完成 ' + fmtTime(t.completed_at) : ''))),
    h('div', { class: 'head-actions' },
      h('button', { class: 'btn ghost small', type: 'button', onclick: () => selectTask(t.id) }, '刷新'),
      !finalStates.includes(t.state) ? h('button', { class: 'btn danger small', type: 'button', onclick: () => cancelTask(t.id) }, '取消任务') : null));
  box.appendChild(head);
  box.appendChild(h('p', { style: 'margin:10px 0 0;font-size:13px;color:var(--ink-2)' }, '目标：' + t.objective));
  if (t.error) box.appendChild(h('div', { class: 'warnings', style: 'margin-top:10px' }, h('p', null, '原因：' + t.error)));

  // Steps
  box.appendChild(h('div', { class: 'section-title' }, '任务步骤 · 显式状态机'));
  const stepsBox = h('div', { class: 'steps' });
  (t.steps || []).forEach(s => {
    const sub = h('div', { class: 'step-sub' },
      chip(s.capability, 'blue'), chip(s.kind, 'gray'),
      s.started_at ? h('span', null, '开始 ' + fmtTime(s.started_at)) : null,
      s.finished_at ? h('span', null, '结束 ' + fmtTime(s.finished_at)) : null);
    const body = h('div', { class: 'step-body' }, h('div', { class: 'step-title' }, s.title || s.capability), sub);
    if (s.error) body.appendChild(h('div', { class: 'step-error' }, '错误：' + s.error));
    if (s.output && s.output.text && s.capability === 'local.summarize') {
      body.appendChild(h('details', { style: 'margin-top:6px' }, h('summary', { style: 'cursor:pointer;color:var(--blue);font-size:12px' }, '查看成稿中间结果'), h('pre', null, s.output.text)));
    }
    stepsBox.appendChild(h('div', { class: 'step' }, h('div', { class: 'step-idx' }, String(s.idx)), body, stateChip(STEP_STATE, s.state)));
  });
  box.appendChild(stepsBox);

  // Approvals
  if ((t.approvals || []).length) {
    box.appendChild(h('div', { class: 'section-title' }, '出站知情同意（Egress Gate）'));
    t.approvals.forEach(a => {
      const card = h('div', { class: 'approval-card' },
        h('div', { style: 'display:flex;justify-content:space-between;gap:8px;align-items:center;flex-wrap:wrap' },
          h('h4', null, a.title || '外部委派审批'), stateChip(APPROVAL_STATE, a.state)),
        h('div', { class: 'muted' }, a.summary || ''));
      const preview = a.payload_preview || {};
      const grid = h('div', { class: 'consent-grid' },
        h('div', null, h('b', null, '接收方：'), (preview.agent_name || a.agent_name || '—') + '（' + (preview.trust || 'external') + '）'),
        h('div', null, h('b', null, 'Skill：'), a.skill_id || '—'),
        h('div', null, h('b', null, '载荷哈希：'), a.payload_sha256_short || shortHash(a.payload_sha256, 16)),
        h('div', null, h('b', null, '有效期至：'), fmtTime(a.expires_at)),
        h('div', null, h('b', null, '脱敏命中：'), (preview.redaction_hits || []).join('、') || '无'));
      card.appendChild(grid);
      card.appendChild(h('div', { class: 'muted' }, '出站载荷预览（仅 query / constraints / schemaVersion）：'));
      card.appendChild(h('pre', null, JSON.stringify(preview.payload || {}, null, 2)));
      card.appendChild(h('div', { class: 'muted' }, '不会发送：' + ((preview.will_not_send || []).join('、') || '长期记忆、屏幕、文件路径、凭据等')));
      if (a.state === 'pending') {
        card.appendChild(h('div', { class: 'approval-actions' },
          h('button', { class: 'btn primary small', type: 'button', onclick: () => decideApproval(a.id, 'approve') }, '批准并委派'),
          h('button', { class: 'btn danger small', type: 'button', onclick: () => decideApproval(a.id, 'reject') }, '拒绝（仅保留本地）')));
      }
      box.appendChild(card);
    });
  }

  // Jobs
  if ((t.jobs || []).length) {
    box.appendChild(h('div', { class: 'section-title' }, '外部任务（A2A ExternalJob）'));
    t.jobs.forEach(j => {
      const line = h('div', { class: 'job-line' },
        stateChip(JOB_STATE, j.state),
        h('b', null, j.agent_name || j.agent_id),
        chip(j.skill_id, 'blue'),
        h('span', { class: 'muted' }, 'remote: ' + (j.remote_state || '—')),
        h('span', { class: 'muted' }, 'Task: ' + shortHash(j.remote_task_id, 12)),
        h('span', { class: 'muted' }, 'payload: ' + (j.payload_sha256_short || '—')),
        h('span', { class: 'muted' }, '更新 ' + fmtTime(j.updated_at)));
      const wrap = h('div', null, line);
      if (j.progress_message) wrap.appendChild(h('div', { class: 'muted', style: 'padding:0 0 8px' }, '进度：' + j.progress_message));
      if (j.state === 'NEEDS_INPUT') {
        const inp = h('input', { type: 'text', placeholder: '回答外部智能体的提问（将再次经过出站闸门）', style: 'flex:1;min-width:180px' });
        wrap.appendChild(h('div', { class: 'inline-form', style: 'margin:0 0 8px' }, inp,
          h('button', { class: 'btn primary small', type: 'button', onclick: () => respondJob(j.id, inp.value) }, '发送补充信息')));
      }
      box.appendChild(wrap);
    });
  }

  // Artifacts
  if ((t.artifacts || []).length) {
    box.appendChild(h('div', { class: 'section-title' }, '产物与结果隔离区'));
    t.artifacts.forEach(a => {
      const flags = a.injection_flags || [];
      const art = h('div', { class: 'artifact' },
        h('div', { class: 'artifact-head' },
          h('b', null, a.name || '产物'),
          chip(a.source === 'external' ? '外部结果' : '本地产物', a.source === 'external' ? 'amber' : 'green'),
          chip(a.trust, a.trust === 'UNTRUSTED_EXTERNAL' ? 'amber' : 'green'),
          h('span', { class: 'muted' }, a.mime_type || ''),
          h('span', { class: 'muted' }, 'sha256 ' + shortHash(a.sha256, 14))),
        flags.length ? h('div', { style: 'margin-top:6px;display:flex;gap:5px;flex-wrap:wrap' }, chip('检测到可疑指令特征', 'red'), flags.map(f => chip(f, 'red'))) : null,
        h('details', null, h('summary', null, '查看内容'), h('pre', null, (a.content_text || '').slice(0, 4000) || '（空）')));
      box.appendChild(art);
    });
  }

  // Result
  if (t.result_text) {
    box.appendChild(h('div', { class: 'section-title' }, '交付结果'));
    box.appendChild(h('div', { class: 'result-box' }, t.result_text));
  }
}

async function decideApproval(approvalId, action) {
  try {
    const data = await api('POST', '/api/chief/approvals/' + encodeURIComponent(approvalId) + '/' + action, action === 'reject' ? { reason: '用户在开发者控制台拒绝' } : {});
    state.selectedTask = data.task;
    state.selectedTaskId = data.task.id;
    toast(action === 'approve' ? '已批准：已经过出站闸门派发给外部智能体。' : '已拒绝：任务转 GATE_DENIED，仅保留本地处理。', action === 'approve' ? 'ok' : '');
    await refreshTasks();
    scheduleRefresh('a2a');
    scheduleRefresh('status');
  } catch (err) { toast('审批操作失败：' + err.message, 'err'); }
}

async function cancelTask(taskId) {
  try {
    const data = await api('POST', '/api/chief/tasks/' + encodeURIComponent(taskId) + '/cancel', {});
    state.selectedTask = data.task;
    toast('已请求取消任务。', '');
    await refreshTasks();
    scheduleRefresh('a2a');
  } catch (err) { toast('取消失败：' + err.message, 'err'); }
}

async function respondJob(jobId, answer) {
  if (!answer || !answer.trim()) { toast('请先填写补充内容', ''); return; }
  try {
    await api('POST', '/api/chief/jobs/' + encodeURIComponent(jobId) + '/respond', { answer: answer.trim() });
    toast('补充信息已发送，外部任务继续执行。', 'ok');
    await refreshTasks();
    scheduleRefresh('a2a');
  } catch (err) { toast('发送补充信息失败：' + err.message, 'err'); }
}

/* --------------------------------------------------------------- personas */
async function refreshPersonas() {
  const [p, t] = await Promise.all([api('GET', '/api/chief/personas'), api('GET', '/api/chief/personas/trials')]);
  state.personas = p.personas || [];
  state.trials = t.trials || [];
  renderPersonaView();
  renderTrialList();
  if (state.selectedTrialId) {
    const still = state.trials.find(x => x.id === state.selectedTrialId);
    if (still) await selectTrial(still.id, { silent: true });
    else { state.selectedTrialId = null; state.trialMessages = []; renderTrialConsole(); }
  } else {
    renderTrialConsole();
  }
  if (state.status) state.status.persona.active_id = p.active_persona_id || state.status.persona.active_id;
  state.personaCustomDir = p.custom_dir || state.personaCustomDir;
  renderChatPersona();
  syncDuplexPersonaOptions();
  const hint = $('#persona-dir-hint');
  if (hint) {
    const invalid = p.invalid_custom || [];
    hint.textContent = '自定义人格目录：' + (p.custom_dir || '—') + (invalid.length ? ' · 有 ' + invalid.length + ' 个无效文件（' + invalid.map(x => x.file).join('、') + '）' : '');
  }
}

function renderPersonaView() {
  const banner = $('#persona-active-banner'); if (!banner) return;
  clear(banner);
  const active = state.personas.find(p => p.active);
  const engineNote = state.status?.persona?.engine_note || '等待加载人格配置';
  banner.appendChild(h('div', { style: 'display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:center' },
    h('div', null,
      h('h3', null, active ? '当前幕僚：' + active.name + '（' + active.archetype + ' · ' + active.mbti + '）' : '尚未选择人格'),
      h('p', null, engineNote)),
    chip('人格引擎：' + (state.status?.persona?.engine || 'prompt'), 'green')));

  const grid = $('#persona-grid'); clear(grid);
  state.personas.forEach(p => {
    const card = h('div', { class: 'persona-card' + (p.active ? ' active' : ''), style: '--pc:' + (p.color || 'var(--blue)') },
      h('div', { class: 'persona-top' },
        h('div', null, h('h4', { class: 'persona-name' }, p.name), h('div', { class: 'persona-tag' }, p.mbti + ' · ' + p.archetype)),
        h('div', { style: 'display:flex;gap:5px;flex-wrap:wrap;justify-content:flex-end' },
          chip(p.custom ? '自定义' : '内置', p.custom ? 'purple' : 'gray'),
          p.active ? chip('当前启用', 'green') : null)),
      h('div', { class: 'persona-quote' }, '“' + p.tagline + '”'),
      h('div', { class: 'persona-block' }, h('b', null, '性格：'), (p.traits || []).join('、')),
      h('div', { class: 'persona-block' }, h('b', null, '擅长：'), (p.strengths || []).join(' · ')),
      h('div', { class: 'persona-block' }, h('b', null, '如实短板：'), (p.shortcomings || []).join('；')),
      h('div', { class: 'persona-block' }, h('b', null, '风格样本：'), h('ul', null, (p.style_samples || []).slice(0, 2).map(s => h('li', null, s)))),
      h('div', { class: 'persona-block' }, h('b', null, '工具白名单：'), h('div', { style: 'display:flex;gap:5px;flex-wrap:wrap;margin-top:4px' }, (p.tool_allowlist || []).map(t => chip(t, 'gray')))),
      h('div', { class: 'muted' }, (p.protocol || 'chief.persona/v1') + ' · ' + (p.version || '1.0.0') + ' · ' + describePersona(p)),
      h('div', { class: 'persona-actions' },
        h('button', { class: 'btn small', type: 'button', disabled: p.active, onclick: () => setActivePersona(p.id) }, p.active ? '已启用' : '设为当前'),
        h('button', { class: 'btn primary small', type: 'button', onclick: () => startTrial(p.id) }, '发起试聘'),
        h('button', { class: 'btn small', type: 'button', onclick: () => loadPersonaForEdit(p.id) }, p.custom ? '编辑 JSON' : '查看 / 另存 JSON'),
        p.custom ? h('button', { class: 'btn danger small', type: 'button', onclick: () => deleteCustomPersona(p.id) }, '删除') : null));
    grid.appendChild(card);
  });
}

async function setActivePersona(personaId) {
  try {
    await api('POST', '/api/chief/personas/active', { persona_id: personaId });
    toast('已切换当前人格：' + personaName(personaId), 'ok');
    await refreshStatus();
    await refreshPersonas();
    await loadMainMessages().catch(() => {});
  } catch (err) { toast('切换人格失败：' + err.message, 'err'); }
}

async function startTrial(personaId) {
  try {
    const data = await api('POST', '/api/chief/personas/trials', { persona_id: personaId });
    state.selectedTrialId = data.trial.id;
    state.trialMessages = [];
    toast('已发起试聘：' + data.persona.name + '（独立会话，不写长期记忆）', 'ok');
    await refreshPersonas();
    await selectTrial(data.trial.id);
  } catch (err) { toast('发起试聘失败：' + err.message, 'err'); }
}

function renderTrialList() {
  const box = $('#trial-list'); if (!box) return;
  clear(box);
  if (!state.trials.length) { box.appendChild(h('div', { class: 'empty' }, '还没有试聘会话。点击上方候选人卡片的“发起试聘”。')); return; }
  state.trials.forEach(t => {
    box.appendChild(h('div', { class: 'trial-item' + (t.id === state.selectedTrialId ? ' active' : ''), onclick: () => selectTrial(t.id) },
      h('div', { class: 'trial-item-top' }, h('span', { class: 'trial-name' }, t.persona_name || t.persona_id), stateChip(TRIAL_STATE, t.status)),
      h('div', { class: 'trial-meta' }, t.id + ' · ' + (t.message_count || 0) + ' 条消息 · ' + fmtTime(t.created_at))));
  });
}

function renderTrialConsole() {
  const box = $('#trial-console'); if (!box) return;
  clear(box);
  const trial = state.trials.find(t => t.id === state.selectedTrialId);
  if (!trial) {
    box.appendChild(h('div', { class: 'empty' }, '点击左侧试聘会话，在独立会话里试问候选人；或从上方候选人卡片发起新的试聘。'));
    return;
  }
  const head = h('div', { class: 'trial-head' },
    h('div', null, h('h4', null, '试聘 · ' + (trial.persona_name || trial.persona_id)), h('div', { class: 'muted' }, trial.id + ' · ' + stateChip(TRIAL_STATE, trial.status).textContent + ' · 独立 session_id & 临时记忆命名空间')),
    h('div', { class: 'trial-actions' },
      trial.status === 'active' ? h('button', { class: 'btn primary small', type: 'button', onclick: () => adoptTrial(trial.id) }, '录用为当前幕僚') : null,
      h('button', { class: 'btn danger small', type: 'button', onclick: () => eliminateTrial(trial.id) }, '淘汰并销毁会话')));
  box.appendChild(head);
  box.appendChild(h('div', { class: 'muted', style: 'margin-bottom:6px' }, '试聘期间只走对话通道：不立项、不检索/写入长期记忆；淘汰后消息、临时状态与授权级联删除。'));

  const messages = h('div', { class: 'messages' });
  if (!state.trialMessages.length) messages.appendChild(h('div', { class: 'empty' }, '试着问一个情景题，比如：“如果我把方案写砸了，你会怎么说？”'));
  state.trialMessages.forEach(m => messages.appendChild(renderMessage(m)));
  box.appendChild(messages);

  if (trial.status === 'active') {
    const inp = h('input', { type: 'text', maxlength: '2000', placeholder: '对候选人说点什么…（将写入该试聘的临时会话）' });
    const form = h('form', { class: 'trial-composer', onsubmit: (ev) => { ev.preventDefault(); sendTrialChat(trial.id, inp.value); } }, inp,
      h('button', { class: 'btn primary', type: 'submit' }, '发送'));
    box.appendChild(h('div', { class: 'samples', style: 'margin-top:8px' },
      h('button', { type: 'button', onclick: () => { inp.value = '如果我把方案写砸了，你会怎么说？'; inp.focus(); } }, '方案写砸了怎么办'),
      h('button', { type: 'button', onclick: () => { inp.value = '我忘了一个会议，现在有点慌。'; inp.focus(); } }, '忘记会议了')));
    box.appendChild(form);
  } else {
    box.appendChild(h('div', { class: 'muted', style: 'margin-top:8px' }, trial.status === 'adopted' ? '该候选人已录用为当前幕僚。' : '该试聘会话已结束。'));
  }
}

async function selectTrial(trialId, opts = {}) {
  try {
    const data = await api('GET', '/api/chief/sessions/' + encodeURIComponent(trialId) + '/messages');
    state.selectedTrialId = trialId;
    state.trialMessages = data.messages || [];
    renderTrialList();
    renderTrialConsole();
  } catch (err) {
    if (!opts.silent) toast('读取试聘会话失败：' + err.message, 'err');
    state.selectedTrialId = null; state.trialMessages = []; renderTrialConsole();
  }
}

async function sendTrialChat(trialId, text) {
  const message = String(text || '').trim();
  if (!message) return;
  try {
    await api('POST', '/api/chief/chat', { message, session_id: trialId });
    await refreshPersonas();
    await selectTrial(trialId);
    if (state.activeTab === 'personas') $('#trial-console input')?.focus();
  } catch (err) { toast('试聘对话失败：' + err.message, 'err'); }
}

async function adoptTrial(trialId) {
  try {
    const data = await api('POST', '/api/chief/personas/trials/' + encodeURIComponent(trialId) + '/adopt', {});
    toast('已录用：' + (data.persona?.name || '') + ' 成为当前幕僚。', 'ok');
    await refreshStatus();
    await refreshPersonas();
    await loadMainMessages().catch(() => {});
  } catch (err) { toast('录用失败：' + err.message, 'err'); }
}

async function eliminateTrial(trialId) {
  try {
    const data = await api('POST', '/api/chief/personas/trials/' + encodeURIComponent(trialId) + '/eliminate', {});
    toast('已淘汰：删除 ' + (data.deleted_messages || 0) + ' 条试聘消息，长期记忆库未受影响。', '');
    state.selectedTrialId = null; state.trialMessages = [];
    await refreshPersonas();
  } catch (err) { toast('淘汰失败：' + err.message, 'err'); }
}

/* -------------------------------------------------------------------- A2A */
async function refreshA2A() {
  const [agents, grants, jobs, audit] = await Promise.all([
    api('GET', '/api/chief/agents'), api('GET', '/api/chief/grants'),
    api('GET', '/api/chief/jobs'), api('GET', '/api/chief/audit'),
  ]);
  state.agents = agents.agents || [];
  state.grants = grants.grants || [];
  state.jobs = jobs.jobs || [];
  state.audits = audit.audits || [];
  state.auditChain = audit.chain || null;
  renderA2A();
}

function renderA2AStatus() {
  const st = state.status; if (!st) return;
  const counts = st.counts || {};
  const el = $('#a2a-agent-count'); if (el) el.textContent = String(state.agents.length || counts.agents || 0);
  const ge = $('#a2a-grant-count'); if (ge) ge.textContent = String(state.grants.filter(g => g.active).length || counts.active_grants || 0);
  const chain = state.auditChain;
  const cs = $('#a2a-chain-state'), cd = $('#a2a-chain-detail');
  if (cs) cs.textContent = chain ? (chain.ok ? '完整' : '异常') : '—';
  if (cd) cd.textContent = chain ? (chain.checked + ' 条出站/审批记录 · 哈希链校验') : '出站 / 审批记录';
}

function renderA2A() {
  renderA2AStatus();
  // agents
  const agentsBox = $('#agent-list'); if (agentsBox) {
    clear(agentsBox);
    if (!state.agents.length) agentsBox.appendChild(h('div', { class: 'empty' }, '还没有登记外部智能体。启动 run_chief.py 时会自动登记本地演示 Research Agent。'));
    state.agents.forEach(a => {
      const skills = (a.skills || []).map(s => chip((s.name || s.id) + ' · ' + s.id, 'blue'));
      const grants = (a.active_grants || []).map(g => chip('授权 ' + g.skill_id + ' 至 ' + fmtTime(g.expires_at), 'green'));
      const card = h('div', { class: 'agent-card' },
        h('div', { class: 'agent-top' },
          h('div', null, h('div', { class: 'agent-name' }, a.name),
            h('div', { class: 'agent-sub' }, (a.description || '').slice(0, 140))),
          h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
            chip(a.trust === 'local_demo' ? '本地演示 Agent' : '外部 Agent', a.trust === 'local_demo' ? 'purple' : 'amber'),
            chip(a.status, a.status === 'ACTIVE' ? 'green' : 'red'),
            a.signed ? chip('Card 已签名', 'green') : chip('Card 未签名', 'gray'))),
        a.change_note ? h('div', { class: 'warnings', style: 'margin:8px 0 0' }, h('p', null, a.change_note)) : null,
        h('div', { class: 'agent-grid' },
          h('div', null, h('span', null, 'Endpoint'), h('code', null, a.endpoint_url)),
          h('div', null, h('span', null, '接口'), a.protocol_binding + ' · A2A v' + a.protocol_version),
          h('div', null, h('span', null, 'Card 哈希'), h('code', null, shortHash(a.card_hash, 24))),
          h('div', null, h('span', null, '运营方'), (a.provider && (a.provider.organization || a.provider.url)) || '—'),
          h('div', null, h('span', null, '版本'), a.version || '—'),
          h('div', null, h('span', null, '能力'), 'streaming=' + !!(a.capabilities || {}).streaming + ' · push=' + !!(a.capabilities || {}).pushNotifications)),
        h('div', { class: 'agent-skills' }, skills, grants),
        h('div', { class: 'muted', style: 'margin-top:6px' }, 'Card: ' + a.card_url));
      agentsBox.appendChild(card);
    });
  }
  // grants
  const grantsBox = $('#grant-list'); if (grantsBox) {
    clear(grantsBox);
    if (!state.grants.length) grantsBox.appendChild(h('div', { class: 'empty' }, '暂无授权。批准外部委派后会生成 Agent + Skill 粒度的 Grant。'));
    state.grants.forEach(g => {
      grantsBox.appendChild(h('div', { class: 'list-item' },
        h('div', { class: 'list-item-top' },
          h('div', null, h('b', null, g.agent_name || g.agent_id), ' · ' + g.skill_id),
          h('div', { style: 'display:flex;gap:6px;align-items:center' },
            chip(g.active ? '有效' : (g.revoked_at ? '已撤销' : '已过期'), g.active ? 'green' : 'gray'),
            g.active ? h('button', { class: 'btn tiny danger', type: 'button', onclick: () => revokeGrant(g.id) }, '撤销') : null)),
        h('div', { class: 'list-item-sub' }, '数据级别 ' + g.data_class_max + ' · 到期 ' + fmtTime(g.expires_at) + ' · ' + g.id)));
    });
  }
  // jobs
  const jobsBox = $('#job-list'); if (jobsBox) {
    clear(jobsBox);
    if (!state.jobs.length) jobsBox.appendChild(h('div', { class: 'empty' }, '暂无外部任务。立项并批准一次 public-research 委派后，这里会出现 ExternalJob。'));
    state.jobs.forEach(j => {
      jobsBox.appendChild(h('div', { class: 'list-item' },
        h('div', { class: 'list-item-top' },
          h('div', null, h('b', null, j.agent_name || j.agent_id), ' · ' + j.skill_id),
          stateChip(JOB_STATE, j.state)),
        h('div', { class: 'list-item-sub' }, 'remoteState ' + (j.remote_state || '—') + ' · remoteTask ' + shortHash(j.remote_task_id, 12) + ' · payload ' + (j.payload_sha256_short || '—')),
        h('div', { class: 'list-item-sub' }, (j.progress_message || '—') + ' · 更新 ' + fmtTime(j.updated_at))));
    });
  }
  // audits
  const table = $('#audit-table'); if (table) {
    clear(table);
    table.appendChild(h('thead', null, h('tr', null,
      ['时间', '决定', 'Agent / Skill', '载荷哈希', '字节', '脱敏命中', '原因', '链哈希'].map(x => h('th', null, x)))));
    const tbody = h('tbody');
    if (!state.audits.length) tbody.appendChild(h('tr', null, h('td', { colspan: '8', class: 'empty' }, '暂无出站审计记录')));
    state.audits.forEach(a => {
      const decCls = a.decision === 'allow' ? 'green' : (a.decision === 'deny' ? 'red' : 'amber');
      tbody.appendChild(h('tr', null,
        h('td', null, fmtTime(a.ts)),
        h('td', null, chip(a.decision, decCls)),
        h('td', null, (a.agent_id || '—') + ' / ' + (a.skill_id || '—')),
        h('td', null, h('code', null, a.payload_sha256_short || '—')),
        h('td', null, String(a.byte_size || 0)),
        h('td', null, (a.redaction_hits || []).join('、') || '—'),
        h('td', { class: 'wrap' }, a.reason || '—'),
        h('td', null, h('code', null, a.entry_hash_short || '—'))));
    });
    table.appendChild(tbody);
  }
}

async function registerAgent(ev) {
  if (ev) ev.preventDefault();
  const input = $('#agent-card-url');
  const url = input.value.trim();
  if (!url) { toast('请填写 Agent Card URL', ''); return; }
  try {
    const data = await api('POST', '/api/chief/agents', { card_url: url });
    input.value = '';
    toast('已登记外部智能体：' + data.agent.name + '（' + data.agent.card_hash.slice(0, 18) + '…）', 'ok');
    await refreshA2A();
    scheduleRefresh('status');
  } catch (err) { toast('登记失败：' + err.message, 'err'); }
}

async function revokeGrant(grantId) {
  try {
    await api('POST', '/api/chief/grants/' + encodeURIComponent(grantId) + '/revoke', {});
    toast('授权已撤销；下次同 Agent+Skill 委派会重新要求审批。', '');
    await refreshA2A();
  } catch (err) { toast('撤销失败：' + err.message, 'err'); }
}

/* --------------------------------------------------------------- knowledge */
function renderMemoryList() {
  const box = $('#memory-list'); if (!box) return;
  clear(box);
  if (!state.memories.length) { box.appendChild(h('div', { class: 'empty' }, '暂无长期记忆。')); return; }
  state.memories.forEach(m => {
    const type = MEMORY_TYPE[m.type] || [m.type, 'gray'];
    box.appendChild(h('div', { class: 'memory-item' },
      h('div', { class: 'memory-top' },
        chip(type[0], type[1]),
        h('code', null, m.key || ('#' + m.id)),
        (m.tags || []).map(t => chip(t, 'gray'))),
      h('div', { class: 'memory-content' }, m.content),
      h('div', { class: 'memory-foot' },
        '重要度 ' + Number(m.importance || 0).toFixed(2) + ' · 置信度 ' + Number(m.confidence || 0).toFixed(2) + ' · 来源 ' + (m.source || '—') + ' · 更新 ' + fmtTime(m.updated_at))));
  });
}

function renderMemorySearch() {
  const box = $('#memory-search-result'); if (!box) return;
  clear(box);
  if (!state.memorySearch) return;
  const res = state.memorySearch;
  box.appendChild(h('div', { class: 'memory-top' },
    h('b', null, '检索结果：' + (res.count || 0) + ' 条'),
    chip('Embedding ' + (res.embedding?.model || '—') + ' · ' + (res.embedding?.dimension || 0) + ' 维', 'blue')));
  if (!(res.hits || []).length) box.appendChild(h('div', { class: 'muted' }, '没有命中达到阈值的记忆。'));
  (res.hits || []).forEach(hit => {
    box.appendChild(h('div', { class: 'memory-item', style: 'margin-top:6px' },
      h('div', { class: 'memory-top' }, chip((MEMORY_TYPE[hit.type] || [hit.type, 'gray'])[0], (MEMORY_TYPE[hit.type] || ['', 'gray'])[1]), h('b', null, hit.key || ('#' + hit.id)), chip('score ' + Number(hit.score || 0).toFixed(3), 'green'), chip('cos ' + Number(hit.cosine || 0).toFixed(3), 'gray')),
      h('div', { class: 'memory-content' }, hit.content)));
  });
  if (res.context) box.appendChild(h('details', { style: 'margin-top:8px' }, h('summary', { style: 'cursor:pointer;color:var(--blue);font-size:12px' }, '查看注入上下文的形态'), h('pre', null, res.context)));
}

async function refreshMemory() {
  const [mem, ms] = await Promise.all([
    api('GET', '/api/chief/memories?limit=100'),
    api('GET', '/api/chief/memory/status'),
  ]);
  state.memories = mem.memories || [];
  state.memoryStatus = ms;
  if (state.status) {
    state.status.embedding = ms.embedding || state.status.embedding;
    state.status.vector_store = ms.vector_store || state.status.vector_store;
    state.status.memory_counts = ms.counts || state.status.memory_counts;
    state.status.warnings = ms.warnings || [];
    renderStatus();
  }
  renderMemoryList();
}

async function searchMemory(ev) {
  if (ev) ev.preventDefault();
  const q = $('#memory-search-input').value.trim();
  if (!q) { toast('请输入检索问题', ''); return; }
  try {
    const body = { query: q, top_k: 4 };
    const type = $('#memory-type-filter').value;
    if (type) body.type = type;
    state.memorySearch = await api('POST', '/api/chief/memory/search', body);
    renderMemorySearch();
  } catch (err) { toast('检索失败：' + err.message, 'err'); }
}

async function consolidateMemory() {
  const btn = $('#btn-consolidate');
  if (btn.disabled) return;
  btn.disabled = true; btn.textContent = '整理中…';
  try {
    const data = await api('POST', '/api/chief/memory/consolidate', {});
    const s = data.summary || {};
    toast('离线整理完成：新增 ' + (s.create || 0) + ' · 更新 ' + (s.update || 0) + ' · 强化 ' + (s.reinforce || 0) + ' · 跳过 ' + (s.noop || 0), 'ok');
    await refreshMemory();
  } catch (err) { toast('整理失败：' + err.message, 'err'); }
  finally { btn.disabled = false; btn.textContent = '离线整理记忆'; }
}

async function probeEmbedding() {
  const btn = $('#btn-probe');
  if (btn.disabled) return;
  btn.disabled = true; btn.textContent = '检查中…';
  try {
    state.probe = await api('POST', '/api/chief/system/probe', {});
    renderEmbeddingStatus();
    if (!state.probe.ok) toast('Embedding 连接检查失败：' + (state.probe.embedding.error || ''), 'err');
  } catch (err) { toast('检查失败：' + err.message, 'err'); }
  finally { btn.disabled = false; btn.textContent = '检查 Embedding 连接'; }
}

/* ----------------------------------------------------------- persona editor */
function setPersonaResult(text, ok) {
  const pre = $('#persona-validate-result'); if (!pre) return;
  pre.textContent = text;
  pre.className = 'persona-result ' + (ok === true ? 'ok' : (ok === false ? 'bad' : ''));
}

function setPersonaEditing(personaId, hintText) {
  state.personaEditingId = personaId || null;
  const hint = $('#persona-edit-hint');
  if (hint) hint.textContent = hintText || '尚未编辑';
  const cancel = $('#btn-persona-cancel-edit');
  if (cancel) cancel.classList.toggle('hidden', !personaId);
}

async function loadPersonaTemplate() {
  try {
    const activeId = state.status?.persona?.active_id || 'linyan';
    const data = await api('GET', '/api/chief/personas/' + encodeURIComponent(activeId));
    const tpl = JSON.parse(JSON.stringify(data.spec));
    tpl.id = activeId + '-custom';
    tpl.name = data.persona.name + '副本';
    tpl.metadata = { ...(tpl.metadata || {}), author: 'custom', description: '基于示例模板创建的自定义人格' };
    $('#persona-json').value = JSON.stringify(tpl, null, 2);
    setPersonaEditing(null, '已载入示例模板（id 已改为 ' + tpl.id + '，可继续修改后保存）');
    setPersonaResult('模板已载入。点击“校验协议”检查，再点击“保存自定义人格”。', null);
  } catch (err) { toast('载入模板失败：' + err.message, 'err'); }
}

async function loadPersonaSchema() {
  try {
    const data = await api('GET', '/api/chief/personas/schema');
    state.personaSchema = data;
    setPersonaResult('协议：' + data.protocol + '\n\n' + JSON.stringify(data.schema, null, 2), null);
  } catch (err) { toast('读取 Schema 失败：' + err.message, 'err'); }
}

async function loadPersonaForEdit(personaId) {
  try {
    const data = await api('GET', '/api/chief/personas/' + encodeURIComponent(personaId));
    $('#persona-json').value = JSON.stringify(data.spec, null, 2);
    const custom = !!data.persona.custom;
    setPersonaEditing(custom ? personaId : null, custom ? '正在编辑自定义人格：' + personaId : '内置人格为只读示例：修改 id / name 后可另存为自定义人格');
    setPersonaResult(custom ? '已载入自定义人格 ' + personaId + '，可修改后保存。' : '已载入内置人格 ' + personaId + '（只读）；修改 id（例如 ' + personaId + '-v2）后可保存为新自定义人格。', null);
    $('#persona-json').scrollIntoView({ block: 'center', behavior: 'smooth' });
  } catch (err) { toast('读取人格定义失败：' + err.message, 'err'); }
}

async function validatePersonaEditor() {
  let spec;
  try { spec = JSON.parse($('#persona-json').value); }
  catch (err) { setPersonaResult('JSON 解析失败：' + err.message, false); return { valid: false, errors: [err.message] }; }
  try {
    const res = await api('POST', '/api/chief/personas/validate', { spec });
    if (res.valid) setPersonaResult('✓ 协议校验通过：' + res.normalized.id + ' / ' + res.normalized.name + '\n可保存为自定义人格。', true);
    else setPersonaResult('✗ 校验失败（' + res.errors.length + ' 项）：\n- ' + res.errors.join('\n- '), false);
    return res;
  } catch (err) {
    setPersonaResult('校验请求失败：' + err.message, false);
    return { valid: false, errors: [err.message] };
  }
}

async function savePersonaEditor() {
  let spec;
  try { spec = JSON.parse($('#persona-json').value); }
  catch (err) { setPersonaResult('JSON 解析失败：' + err.message, false); toast('JSON 解析失败', 'err'); return; }
  const btn = $('#btn-persona-save'); btn.disabled = true;
  try {
    let saved;
    if (state.personaEditingId) saved = await api('PUT', '/api/chief/personas/' + encodeURIComponent(state.personaEditingId), { spec });
    else saved = await api('POST', '/api/chief/personas', { spec });
    state.personaEditingId = saved.persona.id;
    setPersonaEditing(saved.persona.id, '已保存自定义人格：' + saved.persona.id);
    setPersonaResult('✓ 已保存：' + saved.persona.name + '（' + saved.persona.id + '）\n文件：' + (state.personaCustomDir || 'data/personas') + '/' + saved.persona.id + '.persona.json', true);
    toast('已保存自定义人格：' + saved.persona.name, 'ok');
    await refreshStatus();
    await refreshPersonas();
    renderDuplex();
  } catch (err) {
    const errors = (err.data && err.data.error && err.data.error.errors) || [err.message];
    setPersonaResult('✗ 保存失败：\n- ' + errors.join('\n- '), false);
    toast('保存人格失败：' + err.message, 'err');
  } finally { btn.disabled = false; }
}

async function deleteCustomPersona(personaId) {
  try {
    const data = await api('DELETE', '/api/chief/personas/' + encodeURIComponent(personaId), {});
    toast('已删除自定义人格 ' + personaId + '（当前人格：' + data.active_persona_id + '）', '');
    if (state.personaEditingId === personaId) { setPersonaEditing(null, '尚未编辑'); $('#persona-json').value = ''; }
    await refreshStatus();
    await refreshPersonas();
    await loadMainMessages().catch(() => {});
    renderDuplex();
  } catch (err) { toast('删除失败：' + err.message, 'err'); }
}

function importPersonaFile(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    $('#persona-json').value = String(reader.result || '');
    setPersonaEditing(null, '已从文件载入：' + file.name + '（保存前请确认 id 不冲突）');
    validatePersonaEditor();
  };
  reader.onerror = () => toast('读取文件失败', 'err');
  reader.readAsText(file, 'utf-8');
}

/* ---------------------------------------------------------------- duplex */
function syncDuplexPersonaOptions() {
  const sel = $('#duplex-persona'); if (!sel) return;
  const prev = sel.value;
  clear(sel);
  state.personas.forEach(p => sel.appendChild(h('option', { value: p.id }, p.name + ' · ' + p.archetype + (p.custom ? ' · 自定义' : ''))));
  const active = state.status?.persona?.active_id;
  if (prev && state.personas.some(p => p.id === prev)) sel.value = prev;
  else if (active && state.personas.some(p => p.id === active)) sel.value = active;
}

function syncDuplexModeFields() {
  const modeEl = $('#duplex-mode'); if (!modeEl) return;
  const mode = modeEl.value;
  const video = $('#duplex-input-video');
  const dur = $('#duplex-duration');
  if (mode === 'audio') {
    if (video) { video.checked = false; video.disabled = true; }
    if (dur) { dur.max = '600'; if (Number(dur.value) > 600) dur.value = 600; }
  } else {
    if (video) { video.disabled = false; video.checked = true; }
    if (dur) { dur.max = '300'; if (Number(dur.value) > 300) dur.value = 300; }
  }
  const caps = state.duplexCapabilities || state.status?.realtime || {};
  const hint = $('#duplex-cap-hint');
  if (hint) hint.textContent = 'transport=' + (caps.transport || '—') + ' · audio≤' + (caps.configured_max_seconds?.audio || 600) + 's / video≤' + (caps.configured_max_seconds?.video || 300) + 's'
    + (caps.transport === 'mock_duplex' ? ' · Mock 模拟双工' : '');
}

function resetDuplexFeedCounters() {
  state.duplexFeed.audioSent = 0;
  state.duplexFeed.videoSent = 0;
  renderDuplexFeedStats();
}

function renderDuplexFeedStats() {
  const el = $('#duplex-feed-stats'); if (!el) return;
  el.textContent = '本次连接已发送：音频 ' + state.duplexFeed.audioSent + ' 次 / 视频 ' + state.duplexFeed.videoSent + ' 帧'
    + (state.duplexFeed.audio ? ' · 音频模拟流运行中' : '') + (state.duplexFeed.video ? ' · 视频模拟流运行中' : '');
  const aBtn = $('#duplex-feed-audio-btn'), vBtn = $('#duplex-feed-video-btn');
  if (aBtn) aBtn.textContent = state.duplexFeed.audio ? '停止模拟音频流' : '开始模拟音频流';
  if (vBtn) vBtn.textContent = state.duplexFeed.video ? '停止模拟视频流' : '开始模拟视频流';
}

function stopDuplexFeeds() {
  state.duplexFeed.audio = false; state.duplexFeed.video = false;
  clearInterval(state.duplexFeed.audioTimer); clearInterval(state.duplexFeed.videoTimer);
  state.duplexFeed.audioTimer = null; state.duplexFeed.videoTimer = null;
  renderDuplexFeedStats();
}

function renderDuplex() {
  if (!state.duplexCapabilities && state.status?.realtime) state.duplexCapabilities = state.status.realtime;
  syncDuplexPersonaOptions();
  syncDuplexModeFields();
  const list = $('#duplex-session-list'); if (list) {
    clear(list);
    if (!state.duplexSessions.length) list.appendChild(h('div', { class: 'empty' }, '还没有实时双工会话。'));
    state.duplexSessions.slice(0, 12).forEach(s => {
      list.appendChild(h('div', { class: 'duplex-session-item' + (state.duplexCurrent && state.duplexCurrent.id === s.id ? ' active' : ''), onclick: () => selectDuplexSession(s.id) },
        h('div', null, h('b', null, s.id), ' · ' + s.mode + ' · ' + (s.transport || '') + (s.mock ? '（mock）' : '')),
        chip(s.status, s.status === 'active' ? 'green' : (s.status === 'error' ? 'red' : 'gray'))));
    });
  }
  renderDuplexCurrent();
}

function renderDuplexCurrent() {
  const snap = state.duplexCurrent;
  const sub = $('#duplex-session-sub'), meta = $('#duplex-meta'), controls = $('#duplex-live-controls');
  const closeBtn = $('#duplex-close-btn'), transcriptEl = $('#duplex-transcript'), eventsEl = $('#duplex-events');
  if (!sub || !meta) return;
  if (!snap) {
    sub.textContent = '尚未创建会话';
    clear(meta); if (controls) controls.classList.add('hidden');
    if (closeBtn) closeBtn.classList.add('hidden');
    if (transcriptEl) transcriptEl.textContent = '会话创建后，模型的文字增量会实时显示在这里。';
    if (eventsEl) clear(eventsEl);
    renderDuplexCaptureState();
    return;
  }
  const active = snap.status === 'active';
  const reconnecting = snap.status === 'reconnecting';
  const usable = active || reconnecting;
  sub.textContent = snap.id + ' · ' + snap.mode + ' · ' + snap.status + (reconnecting ? ' · 上游重连中…' : '')
    + (snap.mock ? ' · Mock 模拟双工（非真实模型输出）' : ' · MiniCPM-o-4.5-Realtime');
  if (closeBtn) closeBtn.classList.toggle('hidden', !usable);
  if (controls) controls.classList.toggle('hidden', !usable);
  const liveAudio = $('#duplex-live-audio'), liveVideo = $('#duplex-live-video'), liveForce = $('#duplex-live-force'), liveSlice = $('#duplex-live-slice');
  if (liveAudio) { liveAudio.checked = !!(snap.inputs && snap.inputs.audio); liveAudio.disabled = snap.mode === 'video'; liveAudio.title = snap.mode === 'video' ? 'video 通道必须持续发送音频（官方全双工协议要求）' : ''; }
  if (liveVideo) { liveVideo.checked = !!(snap.inputs && snap.inputs.video); liveVideo.disabled = snap.mode === 'audio'; }
  if (liveForce) liveForce.checked = !!(snap.inputs && snap.inputs.force_listen);
  if (liveSlice && document.activeElement !== liveSlice) liveSlice.value = (snap.config && snap.config.max_slice_nums) || 1;
  const feedVideoBtn = $('#duplex-feed-video-btn'), feedAudioBtn = $('#duplex-feed-audio-btn'), oneBtn = $('#duplex-send-one-btn');
  if (feedAudioBtn) feedAudioBtn.disabled = !active || !(snap.inputs && snap.inputs.audio);
  if (feedVideoBtn) feedVideoBtn.disabled = !active || snap.mode !== 'video' || !(snap.inputs && snap.inputs.video);
  if (oneBtn) oneBtn.disabled = !active;
  renderDuplexCaptureState();

  clear(meta);
  const st = snap.stats || {};
  meta.appendChild(chip('状态 ' + snap.status, active ? 'green' : (reconnecting ? 'amber' : (snap.status === 'error' ? 'red' : 'gray'))));
  if (reconnecting) meta.appendChild(chip('自动重连 ' + (snap.reconnect_attempts || 0), 'amber'));
  if (snap.rotation_count) meta.appendChild(chip('已自动续接 ' + snap.rotation_count + ' 次', 'gray'));
  meta.appendChild(chip('模式 ' + snap.mode, 'blue'));
  meta.appendChild(chip('人格 ' + (snap.config && snap.config.persona_name || snap.persona_id || '—'), 'purple'));
  meta.appendChild(chip('transport ' + (snap.transport || '—'), 'gray'));
  if (snap.remote_session_id) meta.appendChild(chip('remote ' + snap.remote_session_id, 'gray'));
  meta.appendChild(chip('音频入 ' + (st.audio_chunks_in || 0) + ' 块 / ' + (st.audio_bytes_in || 0) + 'B', 'blue'));
  meta.appendChild(chip('视频入 ' + (st.video_frames_in || 0) + ' 帧', 'blue'));
  meta.appendChild(chip('appends ' + (st.appends_sent || 0), 'gray'));
  meta.appendChild(chip('丢弃 音频' + (st.audio_chunks_dropped || 0) + ' / 视频' + (st.video_frames_dropped || 0), (st.audio_chunks_dropped || st.video_frames_dropped) ? 'amber' : 'gray'));
  meta.appendChild(chip('text ' + (st.output_text_chars || 0) + ' 字', 'green'));
  meta.appendChild(chip('audio 出 ' + (st.output_audio_chunks || 0) + ' 块 / ' + (st.output_audio_bytes || 0) + 'B', 'green'));
  if (snap.error) meta.appendChild(chip('错误：' + snap.error, 'red'));
  else if (snap.close_detail && !usable) meta.appendChild(chip('关闭详情：' + String(snap.close_detail).slice(0, 120), 'gray'));
  if (snap.close_reason) meta.appendChild(chip('关闭原因 ' + snap.close_reason, 'gray'));

  if (transcriptEl) {
    const text = state.duplexTranscript || '';
    transcriptEl.textContent = text || '（暂无文本输出：发送流式输入后，模型会以 output.text / output.audio / output.listen 返回）';
    transcriptEl.scrollTop = transcriptEl.scrollHeight;
  }
  if (eventsEl) {
    clear(eventsEl);
    const events = state.duplexEvents.slice(-80);
    if (!events.length) eventsEl.appendChild(h('div', { class: 'muted' }, '暂无事件'));
    events.forEach(ev => {
      const d = ev.data || {};
      let brief = '';
      if (ev.type === 'output.text') brief = JSON.stringify(d.text || '').slice(0, 90);
      else if (ev.type === 'output.audio') brief = 'bytes=' + d.bytes + ' sr=' + d.sample_rate;
      else if (ev.type === 'input.sent') brief = 'audio=' + d.audio_bytes + 'B video=' + d.video_frames + '帧 force=' + d.force_listen;
      else if (ev.type === 'session.created') brief = 'remote=' + (d.remote_session_id || '') + ' mock=' + d.mock;
      else if (ev.type === 'closed' || ev.type === 'error') brief = d.reason || d.error || '';
      else brief = JSON.stringify(d).slice(0, 90);
      eventsEl.appendChild(h('div', { class: 'ev-line' }, h('span', { class: 'ev-type' }, '#' + ev.seq + ' ' + ev.type), '  ' + brief));
    });
    eventsEl.scrollTop = eventsEl.scrollHeight;
  }
  renderDuplexFeedStats();
}

async function refreshDuplexSessions() {
  const data = await api('GET', '/api/chief/realtime/sessions');
  state.duplexCapabilities = data.capabilities || state.duplexCapabilities;
  state.duplexSessions = data.sessions || [];
  renderDuplex();
}

async function refreshDuplex() {
  await refreshDuplexSessions();
  if (state.duplexCurrent) {
    try {
      const data = await api('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(state.duplexCurrent.id));
      state.duplexCurrent = data.session;
      if (!state.duplexTranscript && data.session.transcript) state.duplexTranscript = data.session.transcript;
      renderDuplexCurrent();
    } catch (_) { /* ignore */ }
  }
}

function subscribeDuplex(sessionId, after = 0) {
  if (state.duplexSource) { try { state.duplexSource.close(); } catch (_) { /* ignore */ } state.duplexSource = null; }
  try {
    const es = new EventSource('/api/chief/realtime/sessions/' + encodeURIComponent(sessionId) + '/stream?after=' + after);
    state.duplexSource = es;
    es.onmessage = (ev) => {
      try {
        const event = JSON.parse(ev.data);
        if (state.duplexCurrent && state.duplexCurrent.id === sessionId) handleDuplexEvent(event);
      } catch (_) { /* ignore malformed */ }
    };
    es.onerror = () => { /* EventSource auto-reconnects; server closes stream after closed event */ };
  } catch (_) { /* SSE unavailable; user can refresh session */ }
}

async function closeOtherLiveDuplexSessions(keepId) {
  try {
    const data = await api('GET', '/api/chief/realtime/sessions');
    const live = (data.sessions || []).filter(s => (s.status === 'active' || s.status === 'reconnecting') && s.id !== keepId);
    for (const s of live) {
      try { await api('POST', '/api/chief/realtime/sessions/' + encodeURIComponent(s.id) + '/close', { reason: 'switch_session' }); }
      catch (_) { /* ignore */ }
    }
  } catch (_) { /* ignore */ }
}

async function selectDuplexSession(sessionId) {
  try {
    const [sData, eData] = await Promise.all([
      api('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(sessionId)),
      api('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(sessionId) + '/events?after=0&limit=500'),
    ]);
    stopDuplexFeeds();
    stopAllDuplexCaptures();
    await closeOtherLiveDuplexSessions(sessionId);
    state.duplexCurrent = sData.session;
    state.duplexEvents = eData.events || [];
    state.duplexTranscript = sData.session.transcript || '';
    renderDuplex();
    if (sData.session.status === 'active') subscribeDuplex(sessionId, eData.latest_seq || 0);
    else if (state.duplexSource) { try { state.duplexSource.close(); } catch (_) { /* ignore */ } state.duplexSource = null; }
  } catch (err) { toast('读取双工会话失败：' + err.message, 'err'); }
}

async function createDuplexSession(ev, overrides = null) {
  if (ev) ev.preventDefault();
  const btn = $('#duplex-create-btn'); if (btn && btn.disabled) return null;
  const modeEl = $('#duplex-mode');
  const mode = (overrides && overrides.mode) || modeEl.value;
  if (overrides && overrides.mode && modeEl.value !== mode) { modeEl.value = mode; syncDuplexModeFields(); }
  const personaId = $('#duplex-persona').value || undefined;
  const duration = Number($('#duplex-duration').value || 600);
  const autoContinue = $('#duplex-auto-continue') ? $('#duplex-auto-continue').checked : true;
  const audioOn = overrides && overrides.inputs ? !!overrides.inputs.audio : $('#duplex-input-audio').checked;
  const videoOn = mode === 'video'
    ? (overrides && overrides.inputs ? !!overrides.inputs.video : $('#duplex-input-video').checked)
    : false;
  if (videoOn && !audioOn) { toast('video 通道必须同时开启音频输入（MiniCPM-o 全双工视频协议要求每次 input.append 都带音频）', 'err'); return null; }
  const outAudio = $('#duplex-out-audio').checked;
  const body = {
    mode, persona_id: personaId,
    inputs: { audio: audioOn, video: videoOn },
    outputs: { audio: outAudio },
    config: { generate_audio: outAudio, tts_enabled: outAudio, max_slice_nums: Number($('#duplex-slice').value || 1) },
    duration_seconds: duration,
    auto_continue: autoContinue,
  };
  const extra = $('#duplex-extra-prompt').value.trim();
  if (extra) body.system_prompt = extra;
  if (btn) { btn.disabled = true; btn.textContent = '创建中…'; }
  try {
    // Single-console convention: release any half-open upstream duplex session before creating a new one.
    await closeOtherLiveDuplexSessions();
    const data = await api('POST', '/api/chief/realtime/sessions', body);
    stopDuplexFeeds();
    stopAllDuplexCaptures();
    state.duplexCurrent = data.session;
    state.duplexCapabilities = data.capabilities || state.duplexCapabilities;
    state.duplexEvents = [];
    state.duplexTranscript = '';
    resetDuplexFeedCounters();
    renderDuplex();
    subscribeDuplex(data.session.id, 0);
    toast('已创建 ' + data.session.mode + ' 双工会话：' + data.session.id + (data.session.mock ? '（Mock 模拟）' : ''), 'ok');
    refreshDuplexSessions().catch(() => {});
    return data;
  } catch (err) { toast('创建双工会话失败：' + err.message, 'err'); return null; }
  finally { if (btn) { btn.disabled = false; btn.textContent = '手动创建双工会话'; } }
}

async function ensureDuplexSessionForSensor(kind) {
  const cur = state.duplexCurrent;
  const live = !!cur && (cur.status === 'active' || cur.status === 'reconnecting');
  if (live) {
    if (kind !== 'audio' && cur.mode !== 'video') {
      throw new Error('当前是 audio 通道（由先打开的麦克风决定）。通道不能中途切换：请关闭当前会话，再先打开摄像头/屏幕建立 video 通道');
    }
    return cur;
  }
  const mode = kind === 'audio' ? 'audio' : 'video';
  const data = await createDuplexSession(null, {
    mode,
    inputs: mode === 'video' ? { audio: true, video: true } : { audio: true, video: false },
  });
  if (!data || !data.session) throw new Error('自动创建双工会话失败');
  return data.session;
}

function handleDuplexEvent(event) {
  const cur = state.duplexCurrent; if (!cur) return;
  state.duplexEvents.push(event);
  if (state.duplexEvents.length > 300) state.duplexEvents = state.duplexEvents.slice(-300);
  if (event.type === 'session.created') {
    if (cur.status !== 'reconnecting') cur.status = 'active';
    cur.remote_session_id = event.data.remote_session_id || cur.remote_session_id;
  } else if (event.type === 'reconnecting') {
    cur.status = 'reconnecting';
    cur.error = '';
    cur.close_detail = event.data.reason || '';
    if (event.data.rotating) toast('到达单段时长，正在自动续接上游会话…', '');
    else toast('上游连接中断，正在自动重建（第 ' + (event.data.attempt || 1) + '/' + (event.data.max_attempts || 1) + ' 次）…', '');
  } else if (event.type === 'session.recreated') {
    cur.status = 'active';
    cur.remote_session_id = event.data.remote_session_id || cur.remote_session_id;
    cur.error = ''; cur.close_detail = '';
    if (event.data.rotated) cur.rotation_count = (cur.rotation_count || 0) + 1;
    toast(event.data.rotated ? '已自动续接新的上游会话，对话继续' : '上游双工连接已自动重建，会话继续', 'ok');
  } else if (event.type === 'output.text') {
    state.duplexTranscript += (event.data.text || '');
  } else if (event.type === 'output.audio') {
    if ($('#duplex-play-audio')?.checked) playDuplexAudio(event.data.audio);
  } else if (event.type === 'inputs.updated') {
    cur.inputs = { ...(cur.inputs || {}), ...(event.data.inputs || {}) };
  } else if (event.type === 'error') {
    cur.status = 'error'; cur.error = event.data.error || '';
    stopAllDuplexCaptures();
    toast('双工错误：' + (event.data.error || '未知错误'), 'err');
  } else if (event.type === 'closed') {
    cur.status = event.data.status || 'closed';
    cur.close_reason = event.data.reason || '';
    cur.error = event.data.error || '';
    stopDuplexFeeds();
    stopAllDuplexCaptures();
    if (state.duplexSource) { try { state.duplexSource.close(); } catch (_) { /* ignore */ } state.duplexSource = null; }
    refreshDuplexSessions().catch(() => {});
  }
  if (event.type === 'input.sent' || event.type === 'output.listen' || event.type === 'output.text' || event.type === 'output.audio') {
    refreshDuplexSnapshotSoon();
  }
  renderDuplexCurrent();
}

let _duplexSnapTimer = null;
function refreshDuplexSnapshotSoon() {
  clearTimeout(_duplexSnapTimer);
  _duplexSnapTimer = setTimeout(async () => {
    if (!state.duplexCurrent) return;
    try {
      const data = await api('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(state.duplexCurrent.id));
      if (state.duplexCurrent && state.duplexCurrent.id === data.session.id) {
        state.duplexCurrent = { ...data.session, transcript: state.duplexTranscript || data.session.transcript };
        const liveStatus = data.session.status === 'active' || data.session.status === 'reconnecting';
        if (!liveStatus && state.duplexCapture && (state.duplexCapture.mic || state.duplexCapture.camera || state.duplexCapture.screen)) {
          stopDuplexFeeds(); stopAllDuplexCaptures();
        }
        renderDuplexCurrent();
      }
    } catch (_) { /* ignore */ }
  }, 180);
}

async function updateDuplexInputs(patch) {
  if (!state.duplexCurrent) return;
  try {
    const data = await api('PATCH', '/api/chief/realtime/sessions/' + encodeURIComponent(state.duplexCurrent.id) + '/inputs', patch);
    state.duplexCurrent = { ...state.duplexCurrent, ...data.session, transcript: state.duplexTranscript };
    renderDuplexCurrent();
  } catch (err) {
    toast('更新输入开关失败：' + err.message, 'err');
    renderDuplexCurrent();
  }
}

async function postDuplexAppend(body) {
  const cur = state.duplexCurrent;
  if (!cur) throw new Error('没有活动会话');
  const data = await api('POST', '/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/input/append', body);
  if (data.session) state.duplexCurrent = { ...state.duplexCurrent, ...data.session, transcript: state.duplexTranscript };
  return data;
}

function pcmBase64(sampleCount = 1600) {
  const samples = new Float32Array(sampleCount);
  for (let i = 0; i < sampleCount; i += 1) samples[i] = 0.02 * Math.sin(2 * Math.PI * 440 * i / 16000);
  const bytes = new Uint8Array(samples.buffer);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  return btoa(binary);
}

function syntheticJpegBase64() {
  const canvas = document.createElement('canvas');
  canvas.width = 160; canvas.height = 120;
  const ctx = canvas.getContext('2d');
  const g = ctx.createLinearGradient(0, 0, 160, 120);
  const hue = (Date.now() / 20) % 360;
  g.addColorStop(0, 'hsl(' + hue + ',60%,55%)');
  g.addColorStop(1, 'hsl(' + ((hue + 80) % 360) + ',60%,35%)');
  ctx.fillStyle = g; ctx.fillRect(0, 0, 160, 120);
  ctx.fillStyle = 'rgba(255,255,255,.9)';
  ctx.font = '12px sans-serif';
  ctx.fillText('幕僚模拟视频帧', 12, 30);
  ctx.fillText(new Date().toLocaleTimeString('zh-CN', { hour12: false }), 12, 52);
  const url = canvas.toDataURL('image/jpeg', 0.6);
  return url.slice(url.indexOf(',') + 1);
}

/* ---------------------------------------------- real device capture (main duplex tab) */
function renderDuplexCaptureState() {
  const cap = state.duplexCapture; if (!cap) return;
  const snap = state.duplexCurrent;
  const micBtn = $('#duplex-mic-btn'), camBtn = $('#duplex-cam-btn'), scrBtn = $('#duplex-screen-btn');
  if (micBtn) { micBtn.textContent = cap.mic ? '停止麦克风' : '打开麦克风（audio 通道）'; micBtn.disabled = false; micBtn.className = 'btn small' + (cap.mic ? ' primary' : ''); }
  if (camBtn) { camBtn.textContent = cap.camera ? '停止摄像头' : '打开摄像头（video 通道）'; camBtn.disabled = false; camBtn.className = 'btn small' + (cap.camera ? ' primary' : ''); }
  if (scrBtn) { scrBtn.textContent = cap.screen ? '停止屏幕共享' : '共享屏幕（video 通道）'; scrBtn.disabled = false; scrBtn.className = 'btn small' + (cap.screen ? ' primary' : ''); }
  const preview = $('#duplex-capture-preview');
  if (preview) preview.classList.toggle('hidden', !(cap.mic || cap.camera || cap.screen));
  const el = $('#duplex-capture-state'); if (!el) return;
  const parts = [];
  if (cap.mic) parts.push('麦克风 ' + (cap.mic.inRate || '?') + 'Hz→16k · ' + cap.mic.chunks + ' 块/' + fmtShortBytes(cap.mic.bytes) + ' · rms=' + (cap.mic.rms || 0).toFixed(3));
  if (cap.camera) parts.push('摄像头 ' + cap.camera.frames + ' 帧/' + fmtShortBytes(cap.camera.bytes) + (cap.camera.skipped ? '（跳过 ' + cap.camera.skipped + '）' : ''));
  if (cap.screen) parts.push('屏幕共享 ' + cap.screen.frames + ' 帧/' + fmtShortBytes(cap.screen.bytes) + (cap.screen.skipped ? '（跳过 ' + cap.screen.skipped + '）' : ''));
  const channelHint = snap
    ? ('通道：' + snap.mode + (snap.mode === 'audio' ? '（由先打开的麦克风决定）' : '（由先打开的摄像头/屏幕决定，始终含音频）'))
    : '尚未建立会话：点击上方按钮，先打开的传感器会决定通道（需要 localhost/HTTPS 与浏览器授权）';
  el.textContent = (parts.length ? parts.join('  |  ') : channelHint) + (parts.length ? '  |  ' + channelHint : '')
    + (cap.lastError ? '  |  错误：' + cap.lastError : '');
}

async function ensureDuplexInputEnabled(kind) {
  const cur = state.duplexCurrent;
  if (!cur || (cur.status !== 'active' && cur.status !== 'reconnecting')) throw new Error('没有进行中的双工会话');
  if (!(cur.inputs && cur.inputs[kind])) {
    await updateDuplexInputs({ [kind]: true });
  }
}

function stopDuplexMic() {
  const mic = state.duplexCapture.mic; if (!mic) return;
  state.duplexCapture.mic = null;
  try { if (mic.proc) mic.proc.disconnect(); } catch (_) { /* ignore */ }
  try { if (mic.source) mic.source.disconnect(); } catch (_) { /* ignore */ }
  try { mic.stream.getTracks().forEach(t => t.stop()); } catch (_) { /* ignore */ }
  try { mic.ctx.close().catch(() => {}); } catch (_) { /* ignore */ }
  renderDuplexCaptureState();
}

function flushDuplexMicQueue(mic) {
  if (!mic || mic.inFlight || state.duplexCapture.mic !== mic || !mic.queue.length) return;
  const b64 = mic.queue.shift();
  mic.inFlight = true;
  postDuplexAppend({ audio: b64, sample_rate: 16000, channels: 1, dtype: 'float32' })
    .then((res) => { if (res.audio_accepted) { mic.chunks += 1; mic.bytes += b64Bytes(b64); } renderDuplexCaptureState(); })
    .catch((err) => {
      state.duplexCapture.lastError = err.message;
      stopDuplexMic(); toast('麦克风流发送失败：' + err.message, 'err');
    })
    .finally(() => { mic.inFlight = false; if (state.duplexCapture.mic === mic) flushDuplexMicQueue(mic); });
}

async function toggleDuplexMic() {
  if (state.duplexCapture.mic) { stopDuplexMic(); return; }
  try {
    await ensureDuplexSessionForSensor('audio');
    await ensureDuplexInputEnabled('audio');
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error('当前浏览器不支持 getUserMedia（需要 localhost/HTTPS 与授权）');
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx(); await ctx.resume().catch(() => {});
    const source = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(2048, 1, 1);
    const mic = { stream, ctx, source, proc, inRate: ctx.sampleRate, chunkSamples: 1600, carry: new Float32Array(0), pos: 0, pendingOut: [], queue: [], inFlight: false, chunks: 0, bytes: 0, rms: 0, peak: 0 };
    proc.onaudioprocess = (ev) => {
      if (state.duplexCapture.mic !== mic) return;
      const block = ev.inputBuffer.getChannelData(0);
      let sum = 0, peak = 0;
      for (let i = 0; i < block.length; i += 1) { const v = block[i]; sum += v * v; const a = Math.abs(v); if (a > peak) peak = a; }
      mic.rms = Math.sqrt(sum / Math.max(1, block.length)); mic.peak = peak;
      const merged = new Float32Array(mic.carry.length + block.length);
      merged.set(mic.carry); merged.set(block, mic.carry.length);
      const ratio = mic.inRate / 16000; let pos = mic.pos;
      while (pos + 1 < merged.length) {
        const i = Math.floor(pos); const frac = pos - i;
        mic.pendingOut.push(merged[i] * (1 - frac) + merged[i + 1] * frac);
        pos += ratio;
        if (mic.pendingOut.length >= mic.chunkSamples) {
          mic.queue.push(f32ToB64(new Float32Array(mic.pendingOut.splice(0, mic.chunkSamples))));
          if (mic.queue.length > 12) mic.queue.shift();
        }
      }
      const consumed = Math.min(Math.floor(pos), merged.length);
      mic.carry = merged.slice(consumed); mic.pos = pos - consumed;
      flushDuplexMicQueue(mic);
    };
    source.connect(proc); proc.connect(ctx.destination);
    state.duplexCapture.mic = mic; state.duplexCapture.lastError = '';
    renderDuplexCaptureState();
    toast('麦克风采集已开启：' + Math.round(ctx.sampleRate) + 'Hz → 16kHz 单声道 PCM', 'ok');
  } catch (err) {
    state.duplexCapture.lastError = err.message; renderDuplexCaptureState();
    toast('打开麦克风失败：' + err.message, 'err');
  }
}

function stopDuplexVideoCapture(kind) {
  const cap = state.duplexCapture[kind]; if (!cap) return;
  clearInterval(cap.timer); state.duplexCapture[kind] = null;
  try { cap.stream.getTracks().forEach(t => t.stop()); } catch (_) { /* ignore */ }
  const video = $('#duplex-capture-video');
  if (video && video.srcObject === cap.stream) video.srcObject = null;
  renderDuplexCaptureState();
}

function pumpDuplexFrame(cap) {
  if (state.duplexCapture[cap.kind] !== cap) return;
  const cur = state.duplexCurrent; if (!cur || cur.status !== 'active' || cur.mode !== 'video') return;
  if (!(cur.inputs && cur.inputs.video && cur.inputs.audio)) { cap.skipped += 1; return; }
  if (cap.inFlight) { cap.skipped += 1; return; }
  const video = $('#duplex-capture-video');
  if (!video || !video.videoWidth || !video.videoHeight) return;
  const width = Math.round(Math.min(1280, Math.max(64, Number($('#duplex-capture-width')?.value || 320))));
  const height = Math.max(2, Math.round(width * video.videoHeight / video.videoWidth / 2) * 2);
  cap.canvas.width = width; cap.canvas.height = height;
  cap.canvas.getContext('2d').drawImage(video, 0, 0, width, height);
  const dataUrl = cap.canvas.toDataURL('image/jpeg', 0.6);
  const b64 = dataUrl.slice(dataUrl.indexOf(',') + 1);
  const img = $('#duplex-capture-frame'); if (img) img.src = dataUrl;
  cap.inFlight = true;
  postDuplexAppend({ video_frames: [b64] })
    .then((res) => { if (res.video_accepted) { cap.frames += 1; cap.bytes += b64Bytes(b64); } renderDuplexCaptureState(); })
    .catch((err) => { state.duplexCapture.lastError = err.message; renderDuplexCaptureState(); })
    .finally(() => { cap.inFlight = false; });
}

async function toggleDuplexVideoCapture(kind) {
  if (state.duplexCapture[kind]) { stopDuplexVideoCapture(kind); return; }
  try {
    const cur = await ensureDuplexSessionForSensor(kind);
    if (cur.mode !== 'video') throw new Error('摄像头/屏幕采集仅适用于 video 通道');
    await ensureDuplexInputEnabled('audio');
    await ensureDuplexInputEnabled('video');
    if (!navigator.mediaDevices) throw new Error('当前浏览器不支持 mediaDevices（需要 localhost/HTTPS）');
    const other = kind === 'camera' ? 'screen' : 'camera';
    if (state.duplexCapture[other]) stopDuplexVideoCapture(other);
    let stream;
    if (kind === 'camera') {
      stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 360 } }, audio: false });
    } else {
      if (!navigator.mediaDevices.getDisplayMedia) throw new Error('当前浏览器不支持 getDisplayMedia');
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    }
    const video = $('#duplex-capture-video');
    video.srcObject = stream;
    await video.play().catch(() => {});
    const interval = Math.round(Math.min(5000, Math.max(200, Number($('#duplex-capture-interval')?.value || 1000))));
    const cap = { kind, stream, canvas: document.createElement('canvas'), inFlight: false, frames: 0, bytes: 0, skipped: 0, timer: null };
    cap.timer = setInterval(() => pumpDuplexFrame(cap), interval);
    state.duplexCapture[kind] = cap; state.duplexCapture.lastError = '';
    renderDuplexCaptureState();
    toast((kind === 'camera' ? '摄像头' : '屏幕共享') + '采集已开启：每 ' + interval + 'ms（约 1 fps，后端每 1s 音频窗口只带最新 1 帧）', 'ok');
    // video 通道要求每次 append 都带音频：先开摄像头时自动把麦克风也打开（失败则由后端用静音窗口携带画面）
    if (!state.duplexCapture.mic) await toggleDuplexMic();
  } catch (err) {
    state.duplexCapture.lastError = err.message; renderDuplexCaptureState();
    toast((kind === 'camera' ? '打开摄像头' : '共享屏幕') + '失败：' + err.message, 'err');
  }
}

function stopAllDuplexCaptures() {
  stopDuplexMic();
  stopDuplexVideoCapture('camera');
  stopDuplexVideoCapture('screen');
  state.duplexCapture.lastError = '';
  const video = $('#duplex-capture-video'); if (video) video.srcObject = null;
  const img = $('#duplex-capture-frame'); if (img) img.removeAttribute('src');
  renderDuplexCaptureState();
}

function toggleDuplexFeed(kind) {
  const cur = state.duplexCurrent;
  if (!cur || cur.status !== 'active') { toast('请先创建或选择一个进行中的双工会话', ''); return; }
  const inputs = cur.inputs || {};
  if (kind === 'audio' && !inputs.audio) { toast('音频输入开关当前为关闭状态，请先打开', ''); return; }
  if (kind === 'video' && (cur.mode !== 'video' || !inputs.video)) { toast('视频输入仅在 video 模式且视频输入开关打开时可用', ''); return; }
  const on = !state.duplexFeed[kind];
  state.duplexFeed[kind] = on;
  if (on) {
    const timer = setInterval(async () => {
      if (!state.duplexCurrent || state.duplexCurrent.status !== 'active') { stopDuplexFeeds(); return; }
      try {
        if (kind === 'audio') {
          // one ~1s window per append: Omni-Flow duplex advances one step per input.append
          const res = await postDuplexAppend({ audio: pcmBase64(16000) });
          if (res.audio_accepted) state.duplexFeed.audioSent += 1;
        } else {
          const res = await postDuplexAppend({ video_frames: [syntheticJpegBase64()] });
          if (res.video_accepted) state.duplexFeed.videoSent += 1;
        }
        renderDuplexFeedStats();
      } catch (err) {
        stopDuplexFeeds(); toast('流式输入失败：' + err.message, 'err');
      }
    }, 1000);
    state.duplexFeed[kind === 'audio' ? 'audioTimer' : 'videoTimer'] = timer;
  } else {
    const key = kind === 'audio' ? 'audioTimer' : 'videoTimer';
    clearInterval(state.duplexFeed[key]); state.duplexFeed[key] = null;
  }
  renderDuplexFeedStats();
}

async function sendOneDuplexInput() {
  const cur = state.duplexCurrent;
  if (!cur || cur.status !== 'active') { toast('没有进行中的会话', ''); return; }
  const inputs = cur.inputs || {};
  const body = {};
  if (inputs.audio) body.audio = pcmBase64(16000);
  if (cur.mode === 'video' && inputs.video) body.video_frames = [syntheticJpegBase64()];
  if (!body.audio && !body.video_frames) { toast('当前没有开启任何输入（audio / video）', ''); return; }
  try {
    const res = await postDuplexAppend(body);
    if (res.audio_accepted) state.duplexFeed.audioSent += 1;
    if (res.video_accepted) state.duplexFeed.videoSent += 1;
    if (!res.accepted) toast('输入被丢弃：对应输入开关处于关闭状态', '');
    renderDuplexFeedStats(); renderDuplexCurrent();
  } catch (err) { toast('追加输入失败：' + err.message, 'err'); }
}

async function closeDuplexSession() {
  if (!state.duplexCurrent) return;
  try {
    const data = await api('POST', '/api/chief/realtime/sessions/' + encodeURIComponent(state.duplexCurrent.id) + '/close', { reason: 'user_stop' });
    stopDuplexFeeds();
    stopAllDuplexCaptures();
    state.duplexCurrent = { ...state.duplexCurrent, ...data.session, transcript: state.duplexTranscript || data.session.transcript };
    if (state.duplexSource) { try { state.duplexSource.close(); } catch (_) { /* ignore */ } state.duplexSource = null; }
    toast('双工会话已关闭', '');
    renderDuplexCurrent(); refreshDuplexSessions().catch(() => {});
  } catch (err) { toast('关闭失败：' + err.message, 'err'); }
}

let _duplexAudioCtx = null, _duplexAudioNextTime = 0;
function playDuplexAudio(b64) {
  if (!b64) return;
  try {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    if (!_duplexAudioCtx) _duplexAudioCtx = new Ctx();
    const ctx = _duplexAudioCtx;
    if (ctx.state === 'suspended') ctx.resume().catch(() => {});
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    const samples = new Float32Array(bytes.buffer, 0, Math.floor(bytes.byteLength / 4));
    if (!samples.length) return;
    const buffer = ctx.createBuffer(1, samples.length, 24000);
    buffer.getChannelData(0).set(samples);
    const source = ctx.createBufferSource();
    source.buffer = buffer; source.connect(ctx.destination);
    const now = ctx.currentTime;
    if (_duplexAudioNextTime < now + 0.02) _duplexAudioNextTime = now + 0.02;
    source.start(_duplexAudioNextTime);
    _duplexAudioNextTime += buffer.duration;
  } catch (_) { /* playback must never break console */ }
}

/* ------------------------------------------------------------------- sync */
let _refreshTimer = null;
const _pendingRefresh = new Set();
function scheduleRefresh(kind) {
  if (!state.status) return;
  _pendingRefresh.add(kind);
  clearTimeout(_refreshTimer);
  _refreshTimer = setTimeout(async () => {
    const kinds = new Set(_pendingRefresh); _pendingRefresh.clear();
    if (kinds.has('tasks')) { try { await refreshTasks(); } catch (_) { /* ignore */ } }
    if (kinds.has('a2a')) { try { await refreshA2A(); } catch (_) { /* ignore */ } }
    if (kinds.has('personas')) { try { await refreshPersonas(); } catch (_) { /* ignore */ } }
    if (kinds.has('memory')) { try { await refreshMemory(); } catch (_) { /* ignore */ } }
    if (kinds.has('duplex')) { try { await refreshDuplexSessions(); } catch (_) { /* ignore */ } }
    if (kinds.has('status')) { try { await refreshStatus(); } catch (_) { /* ignore */ } }
  }, 220);
}

async function refreshStatus() {
  state.status = await api('GET', '/api/chief/system/status');
  renderStatus();
}

function handleEvent(e) {
  if (!e || !e.type) return;
  const t = e.type;
  if (t.startsWith('task.') || t.startsWith('step.') || t.startsWith('approval.')) {
    scheduleRefresh('tasks');
    if (t === 'approval.created' || t === 'task.completed' || t === 'task.failed' || t === 'task.canceled' || t === 'task.created') {
      scheduleRefresh('status');
    }
    if (t === 'task.completed' || t === 'task.failed' || t === 'task.canceled') {
      loadMainMessages().catch(() => {});
    }
  } else if (t.startsWith('job.') || t.startsWith('agent.') || t.startsWith('grant.') || t.startsWith('artifact.')) {
    scheduleRefresh('a2a');
  } else if (t.startsWith('persona.') || t.startsWith('trial.')) {
    scheduleRefresh('personas');
    if (t.startsWith('persona.') || t.startsWith('trial.adopted')) { scheduleRefresh('status'); loadMainMessages().catch(() => {}); }
  } else if (t.startsWith('memory.')) {
    scheduleRefresh('memory');
  } else if (t.startsWith('duplex.')) {
    scheduleRefresh('duplex');
    if (t === 'duplex.closed' || t === 'duplex.error') {
      refreshDuplexSnapshotSoon();
      stopDuplexFeeds();
    }
  }
}

function connectSSE() {
  const pill = $('#pill-sse');
  const notifyDebugSse = (open) => {
    if (window.ChiefDebug && typeof window.ChiefDebug.onSseState === 'function') {
      try { window.ChiefDebug.onSseState(open); } catch (_) { /* ignore */ }
    }
  };
  const notifyDebugEvent = (event) => {
    if (window.ChiefDebug && typeof window.ChiefDebug.onGlobalEvent === 'function') {
      try { window.ChiefDebug.onGlobalEvent(event); } catch (_) { /* ignore */ }
    }
  };
  try {
    const es = new EventSource('/api/chief/stream');
    es.onopen = () => { state.sse = 'open'; pill.textContent = 'SSE 已连接'; pill.className = 'pill live ok'; notifyDebugSse(true); };
    es.onerror = () => { state.sse = 'reconnecting'; pill.textContent = 'SSE 重连中…'; pill.className = 'pill live warn'; notifyDebugSse(false); };
    es.onmessage = (ev) => {
      try {
        const event = JSON.parse(ev.data);
        handleEvent(event);
        notifyDebugEvent(event);
      } catch (_) { /* ignore malformed events */ }
    };
  } catch (_) {
    state.sse = 'closed'; pill.textContent = 'SSE 不可用（轮询）'; pill.className = 'pill live warn'; notifyDebugSse(false);
  }
}

function renderAll() {
  renderStatus();
  renderChat();
  renderTaskList();
  renderPersonaView();
  renderTrialList();
  renderTrialConsole();
  renderA2A();
  renderMemoryList();
  renderDuplex();
  if (state.personaCustomDir) {
    const hint = $('#persona-dir-hint');
    if (hint && !hint.textContent) hint.textContent = '自定义人格目录：' + state.personaCustomDir;
  }
}

async function loadBootstrap() {
  const data = await api('GET', '/api/chief/bootstrap');
  state.status = data.status;
  state.personas = data.personas || [];
  state.trials = data.trials || [];
  state.mainSession = data.main_session || null;
  state.mainMessages = data.messages || [];
  state.tasks = data.tasks || [];
  state.approvals = data.approvals || [];
  state.agents = data.agents || [];
  state.grants = data.grants || [];
  state.jobs = data.jobs || [];
  state.audits = data.audits || [];
  state.artifacts = data.artifacts || [];
  state.memories = data.memories || [];
  state.duplexCapabilities = data.realtime || state.duplexCapabilities;
  state.duplexSessions = data.realtime_sessions || [];
  state.personaCustomDir = data.persona_custom_dir || state.personaCustomDir;
  state.personaProtocol = data.persona_protocol || 'chief.persona/v1';
  renderAll();
  if (state.selectedTaskId) await selectTask(state.selectedTaskId, { silent: true });
}

function bindEvents() {
  $$('#nav button').forEach(b => b.addEventListener('click', () => switchTab(b.dataset.tab)));
  $('#btn-refresh').addEventListener('click', async () => {
    try { await loadBootstrap(); await refreshA2A(); await refreshMemory(); toast('已刷新', ''); }
    catch (err) { toast('刷新失败：' + err.message, 'err'); }
  });
  $('#chat-form').addEventListener('submit', sendMainChat);
  $('#chat-input').addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); $('#chat-form').requestSubmit(); }
  });
  $('#chat-samples').addEventListener('click', (ev) => {
    const btn = ev.target.closest('button[data-sample]'); if (!btn) return;
    $('#chat-input').value = btn.dataset.sample;
    $('#chat-form').requestSubmit();
  });
  $('#btn-chat-reload').addEventListener('click', () => loadMainMessages().catch(err => toast('刷新会话失败：' + err.message, 'err')));
  $('#btn-tasks-reload').addEventListener('click', () => refreshTasks().catch(err => toast('刷新任务失败：' + err.message, 'err')));
  $('#btn-trials-reload').addEventListener('click', () => refreshPersonas().catch(err => toast('刷新试聘失败：' + err.message, 'err')));
  $('#btn-jobs-reload').addEventListener('click', () => refreshA2A().catch(err => toast('刷新 A2A 失败：' + err.message, 'err')));
  $('#btn-audit-reload').addEventListener('click', () => refreshA2A().catch(err => toast('刷新审计失败：' + err.message, 'err')));
  $('#btn-memory-reload').addEventListener('click', () => refreshMemory().catch(err => toast('刷新记忆失败：' + err.message, 'err')));
  $('#agent-form').addEventListener('submit', registerAgent);
  $('#memory-search-form').addEventListener('submit', searchMemory);
  $('#btn-consolidate').addEventListener('click', consolidateMemory);
  $('#btn-probe').addEventListener('click', probeEmbedding);

  // duplex realtime
  $('#duplex-mode').addEventListener('change', syncDuplexModeFields);
  $('#duplex-form').addEventListener('submit', createDuplexSession);
  $('#duplex-live-audio').addEventListener('change', (ev) => {
    const cur = state.duplexCurrent;
    if (!ev.target.checked && cur && cur.mode === 'video') {
      stopDuplexVideoCapture('camera'); stopDuplexVideoCapture('screen');
      updateDuplexInputs({ video: false, audio: false });
      return;
    }
    updateDuplexInputs({ audio: ev.target.checked });
    if (!ev.target.checked) stopDuplexMic();
  });
  $('#duplex-live-video').addEventListener('change', (ev) => {
    if (ev.target.checked && state.duplexCurrent && !(state.duplexCurrent.inputs && state.duplexCurrent.inputs.audio)) {
      toast('视频输入依赖音频输入：请先开启音频输入', 'err');
      ev.target.checked = false;
      return;
    }
    updateDuplexInputs({ video: ev.target.checked });
    if (!ev.target.checked) { stopDuplexVideoCapture('camera'); stopDuplexVideoCapture('screen'); }
  });
  $('#duplex-live-force').addEventListener('change', (ev) => updateDuplexInputs({ force_listen: ev.target.checked }));
  $('#duplex-live-slice').addEventListener('change', (ev) => updateDuplexInputs({ max_slice_nums: Number(ev.target.value || 1) }));
  $('#duplex-feed-audio-btn').addEventListener('click', () => toggleDuplexFeed('audio'));
  $('#duplex-feed-video-btn').addEventListener('click', () => toggleDuplexFeed('video'));
  $('#duplex-send-one-btn').addEventListener('click', sendOneDuplexInput);
  $('#duplex-mic-btn').addEventListener('click', toggleDuplexMic);
  $('#duplex-cam-btn').addEventListener('click', () => toggleDuplexVideoCapture('camera'));
  $('#duplex-screen-btn').addEventListener('click', () => toggleDuplexVideoCapture('screen'));
  $('#duplex-close-btn').addEventListener('click', closeDuplexSession);

  // persona protocol editor
  $('#btn-persona-template').addEventListener('click', loadPersonaTemplate);
  $('#btn-persona-schema').addEventListener('click', loadPersonaSchema);
  $('#btn-persona-validate').addEventListener('click', validatePersonaEditor);
  $('#btn-persona-save').addEventListener('click', savePersonaEditor);
  $('#btn-persona-cancel-edit').addEventListener('click', () => { setPersonaEditing(null, '尚未编辑'); $('#persona-json').value = ''; setPersonaResult('已退出编辑。', null); });
  $('#persona-file-input').addEventListener('change', (ev) => { importPersonaFile(ev.target.files && ev.target.files[0]); ev.target.value = ''; });
}

document.addEventListener('DOMContentLoaded', async () => {
  bindEvents();
  connectSSE();
  try {
    await loadBootstrap();
    refreshA2A().catch(() => {});
    refreshMemory().catch(() => {});
  } catch (err) {
    toast('加载幕僚控制台失败：' + err.message, 'err');
  }
  const wantsDebug = /\/chief\/debug\/?$/.test(location.pathname) || location.hash === '#debug';
  if (wantsDebug) switchTab('debug');
  const wantsProactive = /\/chief\/proactive\/?$/.test(location.pathname) || location.hash === '#proactive';
  if (wantsProactive) switchTab('proactive');
  window.addEventListener('hashchange', () => {
    if (location.hash === '#debug') switchTab('debug');
    if (location.hash === '#proactive') switchTab('proactive');
  });
  window.addEventListener('beforeunload', () => {
    const cur = state.duplexCurrent;
    if (cur && (cur.status === 'active' || cur.status === 'reconnecting')) {
      try {
        fetch('/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/close', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ reason: 'page_unload' }), keepalive: true,
        }).catch(() => {});
      } catch (_) { /* ignore */ }
    }
    stopDuplexFeeds(); stopAllDuplexCaptures();
  });
  // Fallback polling when SSE is unavailable/reconnecting.
  setInterval(async () => {
    if (state.sse !== 'open' && state.status) {
      try { await refreshTasks(); await refreshA2A(); } catch (_) { /* ignore */ }
    }
  }, 6000);
  // keep the active duplex panel's counters fresh while it is open
  setInterval(async () => {
    if (state.activeTab === 'duplex' && state.duplexCurrent && state.duplexCurrent.status === 'active') {
      try {
        const data = await api('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(state.duplexCurrent.id));
        if (!state.duplexCurrent || state.duplexCurrent.id !== data.session.id) return;
        const wasLive = state.duplexCurrent.status === 'active' || state.duplexCurrent.status === 'reconnecting';
        state.duplexCurrent = { ...data.session, transcript: state.duplexTranscript || data.session.transcript };
        const stillLive = data.session.status === 'active' || data.session.status === 'reconnecting';
        if (wasLive && !stillLive) {
          stopDuplexFeeds(); stopAllDuplexCaptures();
          if (state.duplexSource) { try { state.duplexSource.close(); } catch (_) { /* ignore */ } state.duplexSource = null; }
        }
        renderDuplexCurrent();
      } catch (_) { /* ignore */ }
    }
  }, 2000);
});


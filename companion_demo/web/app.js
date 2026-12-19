'use strict';

/* ------------------------------------------------------------------ helpers */
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (ch) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]));
const clampText = (value, max = 60) => {
  const text = String(value ?? '').replace(/\s+/g, ' ').trim();
  return text.length > max ? text.slice(0, max - 1) + '…' : text;
};
const fmtTime = (iso) => {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(11, 19) || '—';
  return d.toLocaleTimeString('zh-CN', {hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit'});
};
const fmtDateTime = (iso) => {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return `${d.getMonth() + 1}/${d.getDate()} ${fmtTime(iso)}`;
};
const fmtMs = (ms) => {
  if (ms === null || ms === undefined) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`;
};
const pct = (value) => `${Math.round(Number(value || 0) * 100)}%`;
const truncate = clampText;

const SOURCE_LABELS = {camera: '摄像头', screen: '屏幕', audio: '麦克风', system: '系统', chat: '对话'};
const TYPE_LABELS = {semantic: '语义', episodic: '情景', procedural: '程序'};
const OUTCOME_LABELS = {speak: '已开口', listen: '选择倾听', suppressed: '被闸门抑制', cancelled: '被打断', error: '调用失败'};
const STATUS_LABELS = {streaming: '进行中', complete: '已完成', cancelled: '已打断', error: '错误', parse_error: '解析失败'};
const ACTION_LABELS = {create: '新增', update: '更新', reinforce: '强化', delete: '删除', seed: '种子', noop: '跳过', reindex: '重建索引', archive: '归档', migration: '迁移'};
const VIEW_META = {
  overview: ['DEV CONSOLE · OBSERVABLE AGENT', '把一次智能体回合，拆开来看'],
  perception: ['DEV CONSOLE · PERCEPTION LAB', '给“眼睛和耳朵”注入一条信号'],
  memory: ['DEV CONSOLE · MEMORY CENTER', '记住了什么，以及此刻在想什么'],
  traces: ['DEV CONSOLE · MODEL CALL TRACE', '每一次调用，都有据可查'],
  protocol: ['DEV CONSOLE · PROTOCOL DEBUGGER', '模型说了什么，由解析器逐片读懂'],
};

const PRESETS = {
  proactive: '<trigger type="proactive" intent="focus_support" confidence="0.86" urgency="0.42" reason="同一页反复切换 3 次"/><speak tone="warm">这一页是不是有点难组织？要不要我帮你重新理一理逻辑？</speak>',
  listen: '<listen reason="用户正在专注工作，暂不打扰"/>',
  reply: '<trigger type="reply" intent="chat_reply" confidence="1.00" urgency="0.60" reason="回应用户发言"/><speak tone="warm">记得呀。昨天那份方案还剩最后两页，我们接着收尾？</speak>',
  fallback: '这一页先别急着全改。把现状、对比和结论排成三步，读者一眼就能跟上。',
  double: '<trigger type="proactive" intent="focus_support" confidence="0.86" urgency="0.42" reason="同一页反复切换"/><trigger type="proactive" intent="focus_support" confidence="0.80" urgency="0.30" reason="补充触发"/><speak tone="warm">这一页你已经调整几次了，要不要我陪你一起理一下？</speak>',
};

const state = {
  bootstrap: null,
  view: 'overview',
  session: null,
  model: {},
  agent: {},
  settings: {quiet_mode: false, cooldown_seconds: 35, min_confidence: 0.55},
  wm: {},
  stats: {memories: {semantic: 0, episodic: 0, procedural: 0, total: 0}, calls: {realtime: 0, offline: 0, errors: 0, total: 0}, turns: {total: 0, fired: 0, suppressed: 0, listen: 0, cancelled: 0}},
  memories: [],
  memoryOps: [],
  memoryInfo: null,
  downstreamRunning: false,
  traces: [],
  events: [],
  turns: [],
  subscribers: 0,
  lastOffline: null,
  // memory view
  memFilter: 'all',
  memQuery: '',
  memResults: null,
  memSearchToken: 0,
  memSearchTimer: null,
  // trace view
  traceFilter: 'all',
  selectedTraceId: null,
  selectedTrace: null,
  selectedTraceTab: 'overview',
  // protocol view
  protoResult: null,
  protoTimers: [],
  // chat
  bubbleTurns: new Map(),
  activeStreamTurn: null,
  // story
  storyRunning: false,
  storyAbort: false,
  // sse
  sse: null,
  sseHadDisconnect: false,
  bootstrapInFlight: null,
  refreshQueued: false,
  healthTimer: null,
  confirmCallback: null,
};

async function api(method, url, body) {
  const options = {method, headers: {}};
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(url, options);
  } catch (error) {
    throw new Error('无法连接本地服务，请确认 demo 仍在运行');
  }
  let data = null;
  const text = await response.text();
  if (text) {
    try { data = JSON.parse(text); } catch (_) { data = null; }
  }
  if (!response.ok) {
    const message = data && data.error && data.error.message ? data.error.message : `请求失败（HTTP ${response.status}）`;
    throw new Error(message);
  }
  return data || {};
}

let toastTimer = null;
function toast(message, type = 'info') {
  const node = $('#toast');
  if (!node) return;
  node.textContent = message;
  node.classList.toggle('error', type === 'error');
  node.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.classList.remove('show'), type === 'error' ? 4200 : 2800);
}

function setConnection(stateName, text) {
  const pill = $('#connectionPill');
  pill.dataset.state = stateName;
  $('#connectionText').textContent = text;
  const live = $('#livePill');
  live.dataset.state = stateName === 'offline' ? 'offline' : 'online';
  $('#liveText').textContent = stateName === 'online' ? '事件流实时连接' : stateName === 'connecting' ? '正在连接事件流' : '连接中断，自动重连中';
}

function askConfirm(title, text, confirmLabel, callback) {
  const dialog = $('#confirmDialog');
  $('#confirmTitle').textContent = title;
  $('#confirmText').textContent = text;
  $('#confirmOk').textContent = confirmLabel || '确认';
  state.confirmCallback = callback;
  dialog.showModal();
}

function busySignalButtons(busy) {
  $$('.signal-btn').forEach((button) => { button.disabled = busy; });
  const voiceBtn = $('#voiceForm button');
  if (voiceBtn) voiceBtn.disabled = busy;
}

/* ------------------------------------------------------------ state loading */
async function loadBootstrap(rebuildChat = true) {
  if (state.bootstrapInFlight) {
    try { await state.bootstrapInFlight; } catch (_) { /* the new request below retries */ }
  }
  const request = api('GET', '/api/bootstrap');
  state.bootstrapInFlight = request;
  try {
    const data = await request;
    if (state.bootstrapInFlight === request) state.bootstrapInFlight = null;
    applyBootstrap(data, rebuildChat);
    return data;
  } catch (error) {
    if (state.bootstrapInFlight === request) state.bootstrapInFlight = null;
    throw error;
  }
}

function applyBootstrap(data, rebuildChat = false) {
  state.bootstrap = data;
  state.session = data.session;
  state.model = (data.config && data.config.model) || {};
  state.agent = (data.config && data.config.agent) || {};
  state.settings = data.settings || state.settings;
  state.wm = data.working_memory || {};
  state.stats = data.stats || state.stats;
  state.memories = data.memories || [];
  state.memoryOps = data.memory_ops || [];
  state.memoryInfo = data.memory_status || null;
  state.traces = data.traces || [];
  state.events = data.events || [];
  state.turns = data.turns || [];
  if (data.subscribers !== undefined) state.subscribers = data.subscribers;
  state.memResults = null;
  if (state.selectedTraceId && !state.traces.some((t) => t.id === state.selectedTraceId)) {
    state.selectedTraceId = null;
    state.selectedTrace = null;
  }
  if (rebuildChat) {
    rebuildChatLog();
  }
  renderAll();
  if (state.memQuery) runMemorySearch(false);
  const quiet = $('#quietToggle');
  if (quiet) quiet.checked = Boolean(state.settings.quiet_mode);
}

function renderAll() {
  renderSidebar();
  renderStats();
  renderPipelineBase();
  renderOverviewWM();
  renderLatestEvents();
  renderLatestTrace();
  renderTimeline();
  renderMemoryStats();
  renderMemoryBackend();
  renderMemoryList();
  renderWMDetail();
  renderMemoryOps();
  renderOfflineResult();
  renderTraces();
  renderTraceDetail();
  renderGateRules();
}

function scheduleCoreRefresh() {
  if (state.refreshQueued) return;
  state.refreshQueued = true;
  setTimeout(async () => {
    state.refreshQueued = false;
    try {
      const data = await api('GET', '/api/bootstrap');
      applyBootstrap(data, false);
      if (state.view === 'memory' && state.memQuery) runMemorySearch(false);
    } catch (_) { /* transient refresh failure is harmless; SSE keeps state */ }
  }, 120);
}

/* ---------------------------------------------------------------- sidebars */
function renderSidebar() {
  const modelName = state.model.display_name || `${state.model.realtime && state.model.realtime.model ? state.model.realtime.model : '本地模型'}`;
  $('#sideModel').textContent = modelName;
  $('#sideModel').title = modelName;
  const sid = state.session && state.session.id ? state.session.id.slice(-6) : '—';
  $('#sideSession').textContent = `#${sid}`;
  $('#sideSubscribers').textContent = String(state.subscribers);
}

function renderStats() {
  const calls = state.stats.calls || {};
  const memories = state.stats.memories || {};
  const turns = state.stats.turns || {};
  $('#statRealtime').textContent = String(calls.realtime || 0);
  $('#statOffline').textContent = String(calls.offline || 0);
  $('#statMemories').textContent = String(memories.total || 0);
  const fired = turns.fired || 0;
  const suppressed = turns.suppressed || 0;
  $('#statTriggers').textContent = `${fired} / ${fired + suppressed}`;
  const modeText = state.model.is_mock ? '本地模拟器' : `本地端点 · ${(state.model.realtime && state.model.realtime.model) || '模型'}`;
  $('#statRealtimeSub').textContent = calls.realtime ? `${modeText} · 已流式完成 ${calls.realtime} 次` : `${modeText} · 等待第一条感知信号`;
  const off = state.lastOffline;
  $('#statOfflineSub').textContent = off && off.status === 'complete'
    ? `最近整理：新增 ${(off.summary && off.summary.create) || 0} · 更新 ${(off.summary && off.summary.update) || 0} · 强化 ${(off.summary && off.summary.reinforce) || 0}`
    : (calls.offline ? `已调用 ${calls.offline} 次离线整理` : '会话结束后整理长期记忆');
  $('#statMemoriesSub').textContent = `语义 ${memories.semantic || 0} · 情景 ${memories.episodic || 0} · 程序 ${memories.procedural || 0}`;
  $('#statTriggersSub').textContent = `放行 ${fired} · 抑制 ${suppressed} · 倾听 ${turns.listen || 0} · 打断 ${turns.cancelled || 0}`;
  renderSidebar();
}

function renderPipelineBase() {
  const events = state.events || [];
  const latest = events.length ? events[events.length - 1] : null;
  $('#pipePerceiveText').textContent = latest ? clampText(latest.label, 15) : '等待信号';
  $('#pipeModelText').textContent = state.model.is_mock ? 'CPM-o 4.5 本地模拟器' : `本地端点 · ${(state.model.realtime && state.model.realtime.model) || '模型'}`;
  $('#pipeMemoryText').textContent = `${(state.stats.memories && state.stats.memories.total) || 0} 条长期记忆`;
  const lastTurn = (state.turns || []).slice(-1)[0];
  $('#pipeSpeakText').textContent = lastTurn ? clampText(lastTurn.text, 15) : '对话气泡 + 调用轨迹';
}

/* ------------------------------------------------------------- overview WM */
function presenceLabel(value) {
  return {present: '在桌前', away: '已离开', unknown: '未知'}[value] || value || '未知';
}

function renderOverviewWM() {
  const wm = state.wm || {};
  const focus = wm.focus || {};
  const target = $('#wmMini');
  if (!target) return;
  const loops = Array.isArray(wm.open_loops) ? wm.open_loops : [];
  const recentTurns = Array.isArray(wm.recent_turns) ? wm.recent_turns : [];
  const lastTurn = recentTurns.length ? recentTurns[recentTurns.length - 1] : null;
  target.innerHTML = `
    <div class="wm-line"><span class="wm-key">当前场景</span><span class="wm-val"><strong>${esc(wm.scene || '等待第一条感知信号')}</strong></span></div>
    <div class="wm-line"><span class="wm-key">在场状态</span><span class="wm-val"><span class="mini-pill ${wm.presence === 'present' ? 'accent' : ''}">${esc(presenceLabel(wm.presence))}</span>${focus.app ? ` · ${esc(focus.app)}` : ''}</span></div>
    <div class="wm-line"><span class="wm-key">当前任务</span><span class="wm-val">${esc(focus.task || '未识别具体任务')}</span></div>
    <div class="wm-line"><span class="wm-key">活跃目标</span><span class="wm-val">${esc(wm.active_goal || '尚未建立')}</span></div>
    <div class="wm-line"><span class="wm-key">悬而未决</span><span class="wm-val">${loops.length ? `<div class="pill-row">${loops.map((item) => `<span class="mini-pill">${esc(item)}</span>`).join('')}</div>` : '<span class="wm-empty">暂无</span>'}</span></div>
    ${lastTurn ? `<div class="wm-line"><span class="wm-key">最近一句</span><span class="wm-val">${esc(clampText(lastTurn.text, 50))}</span></div>` : ''}`;
}

/* -------------------------------------------------------------- latest bits */
function outcomeTag(outcome) {
  if (!outcome) return '<span class="mini-event-tag">处理中</span>';
  const label = OUTCOME_LABELS[outcome] || outcome;
  return `<span class="mini-event-tag outcome-${esc(outcome)}">${esc(label)}</span>`;
}

function renderLatestEvents() {
  const target = $('#latestEvents');
  if (!target) return;
  const events = (state.events || []).slice(-6).reverse();
  if (!events.length) {
    target.innerHTML = '<div class="timeline-empty">还没有感知信号。去“感官实验室”注入第一条，或播放引导案例。</div>';
    return;
  }
  target.innerHTML = events.map((event) => `
    <div class="mini-event">
      <span class="mini-event-time">${esc(fmtTime(event.ts))}</span>
      <span class="mini-event-text" title="${esc(event.label)}">${esc(SOURCE_LABELS[event.source] || event.source)} · ${esc(event.label)}</span>
      ${outcomeTag(event.outcome && event.outcome.outcome)}
    </div>`).join('');
}

function renderLatestTrace() {
  const target = $('#latestTrace');
  if (!target) return;
  const trace = (state.traces || [])[0];
  if (!trace) {
    target.innerHTML = '<div class="timeline-empty">还没有模型调用。发一条消息或注入一条感知信号后，这里会出现完整调用摘要。</div>';
    return;
  }
  const meta = trace.meta || {};
  const raw = trace.response && trace.response.raw ? trace.response.raw : '';
  const kindText = trace.kind === 'offline' ? '离线整理' : '实时流';
  target.innerHTML = `
    <div class="lt-top">
      <span class="tr-kind ${trace.kind === 'offline' ? 'offline' : ''}">${kindText}</span>
      <span class="tr-mode">${trace.mode === 'mock' ? 'MOCK' : 'LOCAL'}</span>
      <span class="tr-status ${esc(trace.status)}">${esc(STATUS_LABELS[trace.status] || trace.status)}</span>
      <span class="lt-id">${esc(trace.id)}</span>
    </div>
    <div class="lt-label">${esc(meta.label || '模型调用')}</div>
    <div class="lt-metrics">
      <span class="mini-pill">首字 ${esc(fmtMs(trace.ttft_ms))}</span>
      <span class="mini-pill">总耗时 ${esc(fmtMs(trace.latency_ms))}</span>
      <span class="mini-pill">${esc((meta.chunk_count ?? 0))} 个分片</span>
      <span class="mini-pill">${esc(trace.model || '')}</span>
    </div>
    <pre class="lt-raw">${esc(raw || trace.error || '（等待响应或本轮无文本）')}</pre>`;
}

/* ---------------------------------------------------------------- timeline */
function outcomeDescription(outcome) {
  if (!outcome) return {text: '已接收，等待模型判断…', detail: ''};
  const kind = outcome.outcome;
  if (kind === 'speak') return {text: OUTCOME_LABELS.speak, detail: outcome.speech || ''};
  if (kind === 'listen') return {text: '选择倾听，不打扰', detail: outcome.listen_reason || '模型判断当前无需主动开口'};
  if (kind === 'suppressed') return {text: '被防打扰闸门抑制', detail: outcome.gate_reason || '未通过当前闸门规则'};
  if (kind === 'cancelled') return {text: '本轮输出被打断', detail: '已取消，不写入助手轮次'};
  if (kind === 'error') return {text: '本轮模型调用失败', detail: '详情见“模型调用”中的错误轨迹'};
  return {text: OUTCOME_LABELS[kind] || kind, detail: ''};
}

function renderTimeline() {
  const target = $('#eventTimeline');
  if (!target) return;
  const events = (state.events || []).slice(-60).reverse();
  $('#eventCountBadge').textContent = `${state.events.length} 条`;
  if (!events.length) {
    target.innerHTML = '<div class="timeline-empty">暂无信号。可以从左侧手动注入，或一键播放上面的案例。</div>';
    return;
  }
  target.innerHTML = events.map((event) => {
    const desc = outcomeDescription(event.outcome);
    const oc = event.outcome ? event.outcome.outcome : '';
    return `
      <div class="timeline-item" data-outcome="${esc(oc)}" data-event-id="${esc(event.id)}">
        <span class="timeline-dot"></span>
        <div class="tl-head">
          <span class="tl-time">${esc(fmtTime(event.ts))}</span>
          <span class="tl-source">${esc(SOURCE_LABELS[event.source] || event.source)}</span>
          <span class="tl-source">${esc(event.kind)}</span>
        </div>
        <div class="tl-label">${esc(event.label)}</div>
        <div class="tl-outcome ${esc(oc)}">${esc(desc.text)}${event.outcome && event.outcome.intent ? ` · <code>${esc(event.outcome.intent)}</code>` : ''}</div>
        ${desc.detail ? `<div class="tl-speech">${esc(desc.detail)}</div>` : ''}
      </div>`;
  }).join('');
}

function updateEventOutcome(eventId, payload) {
  const event = state.events.find((item) => item.id === eventId);
  if (event) {
    event.outcome = {
      outcome: payload.outcome,
      trace_id: payload.trace_id,
      intent: payload.intent || (payload.trigger && payload.trigger.intent) || null,
      speech: payload.speech || '',
      listen_reason: payload.listen_reason || (payload.listen_reasons && payload.listen_reasons[0]) || '',
      gate_reason: payload.gate_reason || '',
    };
  }
}

/* ------------------------------------------------------------- memory view */
function renderMemoryStats() {
  const memories = state.stats.memories || {};
  $('#memCountSemantic').textContent = String(memories.semantic || 0);
  $('#memCountEpisodic').textContent = String(memories.episodic || 0);
  $('#memCountProcedural').textContent = String(memories.procedural || 0);
}

function renderMemoryBackend() {
  const info = state.memoryInfo;
  if (!info) return;
  const emb = info.embedding || {};
  const vec = info.vector_store || {};
  const ext = info.extraction || {};
  const warnings = info.warnings || [];
  const embProvider = emb.provider === 'hash' ? '本地哈希向量 · 零下载兜底' : 'OpenAI 兼容 Embedding 端点';
  $('#mbEmbedding').textContent = embProvider;
  $('#mbEmbeddingSub').textContent = `${emb.model || '—'} · ${emb.dimension || '—'} 维 · 空间签名 ${emb.signature || '—'}`;
  $('#mbVector').textContent = `${Number(vec.indexed_vectors || 0)} / ${Number(vec.active_memories || 0)} 条已索引`;
  const lastReindex = vec.last_reindex;
  const reindexText = lastReindex ? ` · 上次重建 ${Number(lastReindex.reindexed || 0)} 条 / ${fmtMs(lastReindex.elapsed_ms)}` : '';
  $('#mbVectorSub').textContent = `${vec.provider || 'sqlite_local'} · ${vec.similarity || 'cosine'} · 签名一致 ${vec.space_ready ? '是' : '否'}${reindexText}`;
  $('#mbExtraction').textContent = ext.provider === 'reuse_offline'
    ? '复用离线主模型通道'
    : `独立轻量文本模型${ext.mode === 'local' ? ' · 本地端点' : ''}`;
  $('#mbExtractionSub').textContent = `${ext.model || '—'} · ${ext.adapter || '—'} · ${ext.mode === 'mock' ? '当前为 mock 规则' : (ext.endpoint || '')}`;
  const warningBox = $('#mbWarnings');
  warningBox.hidden = warnings.length === 0;
  warningBox.innerHTML = warnings.map((item) => `<div>• ${esc(item)}</div>`).join('');
}

function renderMemoryList() {
  const target = $('#memoryList');
  if (!target) return;
  let items = state.memResults !== null
    ? state.memResults
    : state.memories.filter((memory) => state.memFilter === 'all' || memory.type === state.memFilter);
  if (state.memResults === null && state.memFilter !== 'all') {
    items = items.slice();
  }
  $('#memoryCountLabel').textContent = `${items.length} 条${state.memQuery ? ' · 检索结果' : ''}`;
  if (!items.length) {
    target.innerHTML = `<div class="memory-empty">${state.memQuery ? '没有检索到相关记忆，换个关键词试试。' : '这个分类下还没有记忆。可以手动新增，或先聊几句再运行离线整理。'}</div>`;
    return;
  }
  target.innerHTML = items.map((memory) => {
    const scoreValue = memory.search_score !== undefined ? memory.search_score : memory.score;
    const score = scoreValue !== undefined
      ? `<span class="mem-score" title="混合相关度 = 语义 × 权重 + 重要度 × 置信度 × 权重 + 新鲜度 × 权重">相关度 ${Number(scoreValue).toFixed(2)}${memory.cosine !== undefined ? ` · 余弦 ${Number(memory.cosine).toFixed(2)}` : ''}</span>`
      : '';
    const tags = (memory.tags || []).map((tag) => `<span class="mem-tag">${esc(tag)}</span>`).join('');
    return `
      <article class="memory-item" data-memory-id="${esc(memory.id)}">
        <div class="mem-top">
          <span class="type-badge type-${esc(memory.type)}">${esc(memory.type_label || TYPE_LABELS[memory.type] || memory.type)}</span>
          ${score}
          <span class="mem-source" title="${esc(memory.source)}">来源：${esc(memory.source)}</span>
          <span class="mem-actions">
            <button type="button" class="mem-action" data-mem-action="edit" data-id="${esc(memory.id)}">编辑</button>
            <button type="button" class="mem-action danger" data-mem-action="delete" data-id="${esc(memory.id)}">删除</button>
          </span>
        </div>
        <p class="mem-content">${esc(memory.content)}</p>
        <div class="mem-bottom">
          <span class="mem-key">${esc(memory.key)}</span>
          ${tags}
          <span class="mem-meter" title="重要度">重要 <i style="--v:${Math.round(Number(memory.importance || 0) * 100)}%"></i>${Math.round(Number(memory.importance || 0) * 100)}%</span>
          <span class="mem-meter" title="置信度">置信 <i style="--v:${Math.round(Number(memory.confidence || 0) * 100)}%"></i>${Math.round(Number(memory.confidence || 0) * 100)}%</span>
          <span class="mem-meta">召回 ${Number(memory.access_count || 0)} 次 · 更新于 ${esc(fmtDateTime(memory.updated_at))}</span>
        </div>
      </article>`;
  }).join('');
}

function renderWMDetail() {
  const target = $('#wmDetail');
  if (!target) return;
  const wm = state.wm || {};
  const focus = wm.focus || {};
  const events = Array.isArray(wm.recent_events) ? wm.recent_events : [];
  const turns = Array.isArray(wm.recent_turns) ? wm.recent_turns : [];
  const loops = Array.isArray(wm.open_loops) ? wm.open_loops : [];
  const activeTriggers = wm.active_triggers && typeof wm.active_triggers === 'object' ? Object.entries(wm.active_triggers) : [];
  const cooldown = Number(state.settings.cooldown_seconds || 0);
  $('#wmUpdatedAt').textContent = wm.updated_at ? `更新于 ${fmtTime(wm.updated_at)}` : '—';
  target.innerHTML = `
    <div class="wm-block">
      <div class="wm-block-title"><span>情境与目标</span></div>
      <div class="wm-block-body">
        <dl class="wm-kv">
          <dt>场景</dt><dd>${esc(wm.scene || '等待第一条感知信号')}</dd>
          <dt>在场</dt><dd>${esc(presenceLabel(wm.presence))}</dd>
          <dt>焦点</dt><dd>${esc(focus.app || '未识别')}${focus.task ? ` · ${esc(focus.task)}` : ''}</dd>
          <dt>近 3 分钟</dt><dd>切页 ${Number(focus.page_switches || 0)} 次${focus.since ? ` · 自 ${esc(fmtTime(focus.since))} 起` : ''}</dd>
          <dt>活跃目标</dt><dd>${esc(wm.active_goal || '尚未建立')}</dd>
          <dt>待办线索</dt><dd>${loops.length ? `<div class="pill-row">${loops.map((item) => `<span class="mini-pill">${esc(item)}</span>`).join('')}</div>` : '暂无'}</dd>
        </dl>
      </div>
    </div>
    <div class="wm-block">
      <div class="wm-block-title"><span>最近感知（${events.length}）</span><span class="hint">最多保留 ${esc((state.agent && state.agent.max_working_events) || 30)} 条</span></div>
      <div class="wm-block-body">
        ${events.length ? events.slice(-6).reverse().map((item) => `<div class="wm-turn"><b>${esc(fmtTime(item.ts))}</b><span>${esc(SOURCE_LABELS[item.source] || item.source)} · ${esc(item.label)}</span></div>`).join('') : '<span class="wm-empty">暂无感知事件</span>'}
      </div>
    </div>
    <div class="wm-block">
      <div class="wm-block-title"><span>最近对话（${turns.length}）</span><span class="hint">滚动保留最近 ${esc((state.agent && state.agent.max_working_turns) || 16)} 轮</span></div>
      <div class="wm-block-body">
        ${turns.length ? turns.slice(-6).reverse().map((item) => `<div class="wm-turn"><b>${item.role === 'user' ? '用户' : '智能体'}</b><span>${esc(clampText(item.text, 90))}</span></div>`).join('') : '<span class="wm-empty">暂无对话</span>'}
      </div>
    </div>
    <div class="wm-block">
      <div class="wm-block-title"><span>触发冷却记录</span><span class="hint">同类 intent 冷却 ${esc(cooldown)} 秒</span></div>
      <div class="wm-block-body">
        ${activeTriggers.length ? activeTriggers.map(([intent, stamp]) => `<div class="wm-trigger-row"><code>${esc(intent)}</code><span>上次放行 ${esc(fmtTime(new Date(Number(stamp) * 1000).toISOString()))}</span></div>`).join('') : '<span class="wm-empty">还没有放行过主动触发</span>'}
      </div>
    </div>
    ${wm.last_offline ? `<div class="wm-block"><div class="wm-block-title"><span>上次离线整理</span><span class="hint">${esc(fmtDateTime(wm.last_offline.ts))}</span></div><div class="wm-block-body">共解析 ${esc(wm.last_offline.operation_count ?? 0)} 条记忆操作；详见下方“最近记忆变更”。</div></div>` : ''}`;
}

function renderMemoryOps() {
  const target = $('#memoryOpsList');
  if (!target) return;
  const ops = state.memoryOps || [];
  if (!ops.length) {
    target.innerHTML = '<div class="timeline-empty">还没有记忆变更。</div>';
    return;
  }
  target.innerHTML = ops.map((op) => {
    const action = op.action || 'update';
    const label = ACTION_LABELS[action] || action;
    const data = op.after || op.before || {};
    const text = data.content || op.memory_key || '（无内容）';
    const cls = ['create', 'update', 'reinforce', 'delete'].includes(action) ? action : (action === 'seed' ? 'seed' : '');
    return `<div class="op-row">
      <span class="op-badge ${cls}">${esc(label)}</span>
      <span class="op-text" title="${esc(op.reason || '')}">${esc(clampText(text, 64))}${op.reason ? ` <small>· ${esc(clampText(op.reason, 28))}</small>` : ''}</span>
      <span class="op-time">${esc(fmtTime(op.ts))}</span>
    </div>`;
  }).join('');
}

function renderOfflineResult() {
  const target = $('#offlineResult');
  if (!target) return;
  const result = state.lastOffline;
  if (!result) {
    target.hidden = true;
    target.innerHTML = '';
    return;
  }
  target.hidden = false;
  if (result.status === 'complete') {
    const s = result.summary || {};
    target.classList.remove('error');
    target.innerHTML = `<strong>离线记忆整理完成 · ${esc(fmtMs(result.latency_ms))}</strong>解析 ${result.operations.length} 条操作：新增 ${s.create || 0} · 更新 ${s.update || 0} · 强化 ${s.reinforce || 0}${s.delete ? ` · 遗忘 ${s.delete}` : ''} · 跳过 ${s.noop || 0}${s.error ? ` · 失败 ${s.error}` : ''}`;
  } else {
    target.classList.add('error');
    target.innerHTML = `<strong>离线记忆整理未完成（${esc(STATUS_LABELS[result.status] || result.status)}）</strong>${esc(result.error || '本轮没有写入任何记忆')}`;
  }
}

/* ------------------------------------------------------------------- traces */
function upsertTraceSummary(trace) {
  if (!trace || !trace.id) return;
  const summary = {
    id: trace.id, ts: trace.ts, kind: trace.kind, mode: trace.mode, adapter: trace.adapter,
    model: trace.model, endpoint: trace.endpoint, status: trace.status,
    latency_ms: trace.latency_ms, ttft_ms: trace.ttft_ms, error: trace.error, meta: trace.meta || {},
  };
  const index = state.traces.findIndex((item) => item.id === trace.id);
  if (index >= 0) state.traces[index] = summary;
  else state.traces.unshift(summary);
  if (state.traces.length > 120) state.traces.length = 120;
}

function renderTraces() {
  const target = $('#traceList');
  if (!target) return;
  const list = state.traceFilter === 'all'
    ? state.traces
    : state.traces.filter((trace) => trace.kind === state.traceFilter);
  $('#traceCountLabel').textContent = `${list.length} 条`;
  if (!list.length) {
    target.innerHTML = '<div class="timeline-empty">还没有调用轨迹。</div>';
    return;
  }
  target.innerHTML = list.map((trace) => {
    const meta = trace.meta || {};
    const kindText = trace.kind === 'offline' ? '离线整理' : '实时流';
    const statusText = STATUS_LABELS[trace.status] || trace.status;
    const outcome = meta.outcome || meta.intent || '';
    const label = meta.label || (trace.kind === 'offline' ? '离线记忆整理' : '实时感知调用');
    return `<button type="button" class="trace-row ${state.selectedTraceId === trace.id ? 'active' : ''}" data-trace-id="${esc(trace.id)}">
      <div class="tr-top">
        <span class="tr-kind ${trace.kind === 'offline' ? 'offline' : ''}">${kindText}</span>
        <span class="tr-mode">${trace.mode === 'mock' ? 'MOCK' : 'LOCAL'}</span>
        <span class="tr-status ${esc(trace.status)}">${esc(statusText)}</span>
      </div>
      <div class="tr-label">${esc(clampText(label, 54))}</div>
      <div class="tr-sub">
        <span>${esc(fmtTime(trace.ts))}</span>
        <span>${esc(fmtMs(trace.latency_ms))}</span>
        <span>${esc(fmtMs(trace.ttft_ms))}</span>
        ${outcome ? `<span>${esc(outcome)}</span>` : ''}
      </div>
    </button>`;
  }).join('');
}

function extractOperations(raw) {
  let text = String(raw || '').trim();
  if (!text) return [];
  if (text.startsWith('```')) {
    text = text.replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '');
  }
  const candidates = [];
  try { candidates.push(JSON.parse(text)); } catch (_) { /* try embedded object */ }
  if (!candidates.length) {
    const start = text.indexOf('{'), end = text.lastIndexOf('}');
    if (start >= 0 && end > start) {
      try { candidates.push(JSON.parse(text.slice(start, end + 1))); } catch (_) { /* ignore */ }
    }
  }
  const parsed = candidates[0];
  if (!parsed) return [];
  const ops = Array.isArray(parsed) ? parsed : parsed.operations;
  return Array.isArray(ops) ? ops.filter((item) => item && typeof item === 'object') : [];
}

function protocolEventDescription(event) {
  const kind = event.kind || '';
  if (kind === 'trigger') {
    const t = event.trigger || {};
    return {
      title: `trigger · ${t.intent || 'unspecified'}`,
      html: `<code>type=${esc(t.type)} · confidence=${esc(Number(t.confidence || 0).toFixed(2))} · urgency=${esc(Number(t.urgency || 0).toFixed(2))}</code><br>${esc(t.reason || '（无原因说明）')}`,
    };
  }
  if (kind === 'listen') return {title: 'listen · 保持倾听', html: esc(event.reason || '（无原因说明）')};
  if (kind === 'speak_start') return {title: 'speak_start · 开始说话', html: `tone = <code>${esc(event.tone || 'warm')}</code>`};
  if (kind === 'speech_delta') return {title: 'speech_delta · 语言分片', html: `“${esc(event.text || '')}”`};
  if (kind === 'speak_end') return {title: 'speak_end · 说话结束', html: '一个 <code>&lt;speak&gt;</code> 片段闭合'};
  return {title: kind, html: esc(JSON.stringify(event))};
}

function formatMessageContent(content) {
  if (typeof content === 'string') return content;
  if (Array.isArray(content)) {
    return content.map((part) => {
      if (!part || typeof part !== 'object') return String(part);
      if (part.type === 'text') return String(part.text || '');
      if (part.type === 'image_url') return '[图片输入 image_url]';
      return JSON.stringify(part);
    }).join('\n');
  }
  return JSON.stringify(content);
}

function traceDetailHtml(trace) {
  const meta = trace.meta || {};
  const request = trace.request || {};
  const response = trace.response || {};
  const events = Array.isArray(response.events) ? response.events : [];
  const operations = trace.kind === 'offline' ? extractOperations(response.raw) : [];
  const tab = state.selectedTraceTab || 'overview';
  const label = meta.label || '模型调用';
  const statusText = STATUS_LABELS[trace.status] || trace.status;
  const kindText = trace.kind === 'offline' ? '离线记忆整理' : '实时感知 / 对话';
  const eventCountText = trace.kind === 'offline' ? `${operations.length} 条操作` : `${events.length} 个`;
  const messages = Array.isArray(request.messages) ? request.messages : [];
  const detailRequest = {
    label: request.label,
    event: request.event,
    event_id: request.event_id,
    prompt_meta: request.prompt_meta,
    retrieved_memories: request.retrieved_memories,
    working_memory: request.working_memory,
    dialogue: request.dialogue,
    memory_backend: request.memory_backend,
    extraction_backend: request.extraction_backend,
  };
  const memories = Array.isArray(request.retrieved_memories) ? request.retrieved_memories : [];
  const decisions = Array.isArray(meta.decisions) ? meta.decisions : [];
  const trigger = meta.trigger || null;

  let overview = '';
  if (trace.error) overview += `<div class="detail-section"><div class="offline-result error"><strong>${esc(statusText)}</strong>${esc(trace.error)}</div></div>`;
  overview += `<div class="detail-section"><h4>模型与适配器</h4><p><strong>${esc(trace.model || '—')}</strong> · ${trace.mode === 'mock' ? '本地模拟器（未加载真实权重）' : '本地模型端点'}<br><code>${esc(trace.adapter || '')}</code> · <code>${esc(trace.endpoint || '')}</code></p></div>`;
  if (request.memory_backend) {
    const mb = request.memory_backend;
    overview += `<div class="detail-section"><h4>记忆向量后端</h4><p>${esc(mb.provider || '—')} · ${esc(mb.model || '—')} · ${esc(mb.dimension || '?')} 维${mb.is_fallback ? '（零下载哈希兜底）' : '（OpenAI 兼容端点）'}<br><code>${esc(mb.signature || '')}</code></p></div>`;
  }
  if (request.extraction_backend || meta.extraction_provider) {
    const eb = request.extraction_backend || {};
    overview += `<div class="detail-section"><h4>离线记忆提取通道</h4><p>provider：<strong>${esc(meta.extraction_provider || eb.provider || '—')}</strong>${eb.model ? ` · ${esc(eb.model)}` : ''}${eb.uses_main_cpm ? ' · 复用主模型离线通道' : ' · 独立轻量文本模型配置'}<br><code>${esc(eb.endpoint || '')}</code></p></div>`;
  }
  overview += `<div class="detail-section"><h4>本轮结果</h4><p>${trace.kind === 'offline'
    ? (trace.status === 'complete' ? `离线抽取 ${operations.length} 条记忆操作。<br>${esc(JSON.stringify(meta.summary || {}))}` : '未得到可写入的记忆整理结果。')
    : `outcome：<strong>${esc(meta.outcome || '—')}</strong>${meta.intent ? ` · intent：<strong>${esc(meta.intent)}</strong>` : ''}`}</p></div>`;
  if (trigger) {
    overview += `<div class="detail-section"><h4>触发标记</h4><p><span class="mini-pill accent">${esc(trigger.intent)}</span> <span class="mini-pill">type=${esc(trigger.type)}</span> <span class="mini-pill">置信度 ${esc(pct(trigger.confidence))}</span> <span class="mini-pill">紧急度 ${esc(pct(trigger.urgency))}</span><br>${esc(trigger.reason || '')}</p></div>`;
  }
  if (decisions.length) {
    overview += `<div class="detail-section"><h4>防打扰闸门决策</h4><div class="trace-event-list">${decisions.map((decision, index) => `
      <div class="trace-event"><span class="ev-no">${String(index + 1).padStart(2, '0')}</span><div><strong>${decision.allowed ? '放行' : '抑制'} · ${esc(decision.trigger && decision.trigger.intent || '')}</strong><small>${esc(decision.reason || '')}${decision.allowed ? '' : ` · 剩余冷却 ${esc(decision.remaining || 0)}s`}</small></div></div>`).join('')}</div></div>`;
  }
  if (trace.kind === 'realtime') {
    overview += `<div class="detail-section"><h4>注入的长期记忆（${memories.length}）</h4>${memories.length ? `<div class="trace-event-list">${memories.map((m) => `<div class="trace-event"><span class="ev-no">M${esc(m.id)}</span><div><strong>${esc(TYPE_LABELS[m.type] || m.type)} · ${esc(m.key || '—')} · 相关度 ${esc(Number(m.score || 0).toFixed(2))}${m.cosine !== undefined ? ` · 余弦 ${esc(Number(m.cosine || 0).toFixed(2))}` : ''}</strong><small>${esc(m.content)}</small></div></div>`).join('')}</div>` : '<p>本轮没有检索到高于阈值的记忆，或嵌入服务不可用。</p>'}</div>`;
    overview += `<div class="detail-section"><h4>最终语言输出</h4>${meta.speech ? `<p>${esc(meta.speech)}</p>` : '<p>本轮没有语言输出（倾听、被抑制、被打断或失败）。</p>'}</div>`;
  } else {
    overview += `<div class="detail-section"><h4>记忆操作</h4>${operations.length ? `<div class="trace-event-list">${operations.map((op, index) => `<div class="trace-event"><span class="ev-no">${String(index + 1).padStart(2, '0')}</span><div><strong>${esc(op.action || 'upsert')} · ${esc(TYPE_LABELS[op.type] || op.type || '')} · ${esc(op.key || '')}</strong><small>${esc(op.content || '')}</small></div></div>`).join('')}</div>` : '<p>本轮没有抽取到需要长期保存的记忆。</p>'}</div>`;
  }

  const requestHtml = `
    <div class="detail-section"><h4>模型输入消息（${messages.length}）</h4>
      ${messages.map((message) => `<div class="trace-event" style="margin-bottom:8px"><span class="ev-no">${message.role === 'system' ? 'SYS' : message.role === 'user' ? 'USR' : 'AST'}</span><div><strong>${esc(message.role)}</strong><small><pre class="code-block light" style="margin-top:6px">${esc(formatMessageContent(message.content))}</pre></small></div></div>`).join('')}
    </div>
    <div class="detail-section"><h4>结构化上下文（不含重复消息正文）</h4><pre class="code-block light">${esc(JSON.stringify(detailRequest, null, 2))}</pre></div>`;

  const responseHtml = response.raw
    ? `<div class="detail-section"><h4>模型原始输出（保留全部协议标签）</h4><pre class="code-block">${esc(response.raw)}</pre></div>`
    : '<div class="protocol-empty">没有收到任何响应分片。</div>';

  let eventsHtml = '';
  if (trace.kind === 'offline') {
    eventsHtml = operations.length
      ? operations.map((op, index) => `<div class="trace-event" style="margin-bottom:7px"><span class="ev-no">${String(index + 1).padStart(2, '0')}</span><div><strong>${esc(op.action || 'upsert')} · ${esc(op.type || '')} · ${esc(op.key || '')}</strong><small>${esc(op.content || '')}<br>importance=${esc(op.importance)} · confidence=${esc(op.confidence)} · ${esc(op.reason || '')}</small></div></div>`).join('')
      : '<div class="protocol-empty">没有可解析的记忆操作。若模型输出不是合法 JSON，本轨迹状态会标记为 parse_error。</div>';
  } else {
    eventsHtml = events.length
      ? `<div class="trace-event-list">${events.map((event, index) => {
          const desc = protocolEventDescription(event);
          return `<div class="trace-event"><span class="ev-no">${String(index + 1).padStart(2, '0')}</span><div><strong>${esc(desc.title)}</strong><small>${desc.html}</small></div></div>`;
        }).join('')}</div>`
      : '<div class="protocol-empty">模型可能未产生任何协议事件。</div>';
  }

  const tabs = [
    ['overview', '概览'],
    ['request', `请求上下文 (${messages.length})`],
    ['response', '原始响应'],
    ['events', trace.kind === 'offline' ? `记忆操作 (${operations.length})` : `解析事件 (${events.length})`],
  ];

  return `
    <div class="trace-head">
      <div>
        <h2>${esc(label)}</h2>
        <div class="trace-head-id">${esc(trace.id)} · ${kindText}</div>
      </div>
      <div class="lt-top">
        <span class="tr-mode" style="padding:5px 10px;font-size:11px">${esc(trace.mode === 'mock' ? '本地模拟器' : '本地模型端点')}</span>
        <span class="tr-status ${esc(trace.status)}">${esc(statusText)}</span>
        <button type="button" class="btn btn-ghost btn-small" data-trace-copy="1">复制 JSON</button>
      </div>
    </div>
    <div class="trace-metrics">
      <div class="trace-metric"><span>总耗时</span><strong>${esc(fmtMs(trace.latency_ms))}</strong></div>
      <div class="trace-metric"><span>首字延迟 TTFT</span><strong>${esc(fmtMs(trace.ttft_ms))}</strong></div>
      <div class="trace-metric"><span>流式分片</span><strong>${esc(meta.chunk_count ?? '—')}</strong></div>
      <div class="trace-metric"><span>${trace.kind === 'offline' ? '记忆操作' : '解析事件'}</span><strong>${esc(eventCountText)}</strong></div>
    </div>
    <div class="trace-tabs">
      ${tabs.map(([key, text]) => `<button type="button" class="trace-tab ${tab === key ? 'active' : ''}" data-trace-tab="${key}">${esc(text)}</button>`).join('')}
    </div>
    <div class="trace-panel ${tab === 'overview' ? 'active' : ''}" data-trace-panel="overview">${overview}</div>
    <div class="trace-panel ${tab === 'request' ? 'active' : ''}" data-trace-panel="request">${requestHtml}</div>
    <div class="trace-panel ${tab === 'response' ? 'active' : ''}" data-trace-panel="response">${responseHtml}</div>
    <div class="trace-panel ${tab === 'events' ? 'active' : ''}" data-trace-panel="events">${eventsHtml}</div>`;
}

function renderTraceDetail() {
  const target = $('#traceDetail');
  if (!target) return;
  if (!state.selectedTraceId) {
    target.innerHTML = `<div class="empty-state"><div class="empty-orb"></div><h3>选择一次模型调用</h3><p>这里会展示完整提示词、长期记忆注入、流式响应、增量解析事件、首字延迟与总耗时。</p></div>`;
    return;
  }
  if (!state.selectedTrace || state.selectedTrace.id !== state.selectedTraceId) {
    target.innerHTML = `<div class="empty-state"><div class="empty-orb"></div><h3>正在读取调用详情…</h3></div>`;
    return;
  }
  target.innerHTML = traceDetailHtml(state.selectedTrace);
}

async function selectTrace(id, preserveTab = false) {
  if (!id) return;
  state.selectedTraceId = id;
  if (!preserveTab) state.selectedTraceTab = 'overview';
  state.selectedTrace = null;
  renderTraces();
  renderTraceDetail();
  try {
    const data = await api('GET', `/api/traces/${encodeURIComponent(id)}`);
    if (state.selectedTraceId !== id) return;
    state.selectedTrace = data.trace;
    renderTraceDetail();
  } catch (error) {
    if (state.selectedTraceId === id) {
      $('#traceDetail').innerHTML = `<div class="empty-state"><h3>读取失败</h3><p>${esc(error.message)}</p></div>`;
    }
  }
}

function renderGateRules() {
  const target = $('#gateRules');
  if (!target) return;
  const s = state.settings || {};
  target.innerHTML = `
    <div class="gate-rule"><i></i><span><strong>直接发言始终放行</strong>：用户消息、语音转写或 <code>type="reply"</code> 不受主动提醒冷却限制。</span></div>
    <div class="gate-rule hot"><i></i><span><strong>置信度阈值</strong>：主动 trigger 的 <code>confidence &lt; ${esc(pct(s.min_confidence))}</code> 时抑制。</span></div>
    <div class="gate-rule hot"><i></i><span><strong>同类意图冷却</strong>：同一 <code>intent</code> 在 <code>${esc(s.cooldown_seconds)} 秒</code> 内只放行一次（紧急度 ≥ 90% 可越过）。</span></div>
    <div class="gate-rule quiet"><i></i><span><strong>安静模式</strong>：当前${s.quiet_mode ? '<span class="mini-pill accent">已开启</span>，紧急度 &lt; 90% 的主动提醒全部抑制' : '<span class="mini-pill">未开启</span>，放行后仍写入触发冷却'}。</span></div>
    <div class="gate-rule"><i></i><span><strong>语言输出跟随决策</strong>：触发被抑制时，后面同一轮的 <code>speech_delta</code> 不会进入对话流与下游事件。</span></div>`;
}

/* --------------------------------------------------------------------- chat */
function scrollChat() {
  const log = $('#chatLog');
  if (!log) return;
  requestAnimationFrame(() => { log.scrollTop = log.scrollHeight; });
}

function removeChatEmpty() {
  const empty = $('#chatLog .chat-empty');
  if (empty) empty.remove();
}

function rebuildChatLog() {
  const log = $('#chatLog');
  if (!log) return;
  log.innerHTML = '';
  state.bubbleTurns.clear();
  state.activeStreamTurn = null;
  const turns = state.turns || [];
  if (!turns.length) {
    log.innerHTML = `<div class="chat-empty"><strong>把一场对话，从头演练一遍</strong><p>去“感官实验室”点“从头播放案例”，或者直接在下方发送一条消息。每一句主动开口之前，都会先经过模型触发与防打扰闸门。</p></div>`;
  } else {
    turns.forEach((turn) => {
      if (turn.role === 'user') {
        appendUserBubble(turn.text, turn.kind === 'voice' ? 'voice' : 'dialogue');
      } else {
        appendAssistantBubble(turn.id, turn.text, turn.kind || 'proactive', (turn.meta && turn.meta.trigger) || null, true, (turn.meta && turn.meta.tone) || '');
      }
    });
  }
  updateInterruptButton();
  scrollChat();
}

function updateInterruptButton() {
  const button = $('#btnInterrupt');
  if (!button) return;
  const active = Boolean(state.activeStreamTurn);
  button.hidden = !active;
  if (active) {
    button.disabled = false;
    button.textContent = '■ 打断当前输出';
  }
}

function appendTraceNote(html, className = '') {
  const log = $('#chatLog');
  if (!log) return;
  removeChatEmpty();
  const note = document.createElement('div');
  note.className = 'trace-note ' + className;
  note.innerHTML = html;
  log.appendChild(note);
  scrollChat();
}

function appendUserBubble(text, kind = 'dialogue') {
  const log = $('#chatLog');
  if (!log) return;
  removeChatEmpty();
  const wrapper = document.createElement('div');
  wrapper.className = 'msg msg-user';
  wrapper.innerHTML = `<div class="msg-meta">你${kind === 'voice' ? ' · 语音转写' : ''}</div><div class="msg-bubble"></div>`;
  wrapper.querySelector('.msg-bubble').textContent = text;
  log.appendChild(wrapper);
  scrollChat();
}

function setBubbleTags(turnId, kind, trigger, tone) {
  const bubble = state.bubbleTurns.get(turnId);
  if (!bubble) return;
  const tags = bubble.tags;
  tags.innerHTML = '';
  const kindTag = document.createElement('span');
  kindTag.className = 'msg-tag ' + (kind === 'reply' ? 'reply' : 'trigger');
  kindTag.textContent = kind === 'reply' ? '直接回应' : '主动开口';
  tags.appendChild(kindTag);
  if (trigger) {
    const triggerTag = document.createElement('span');
    triggerTag.className = 'msg-tag trigger';
    triggerTag.textContent = `${trigger.intent || 'trigger'} · 置信度 ${pct(trigger.confidence)}`;
    tags.appendChild(triggerTag);
  }
  if (tone) {
    const toneTag = document.createElement('span');
    toneTag.className = 'msg-tag';
    toneTag.textContent = tone;
    tags.appendChild(toneTag);
  }
  if (state.settings && state.model) {
    // lightweight provenance for transparency
    const modeTag = document.createElement('span');
    modeTag.className = 'msg-tag';
    modeTag.textContent = state.model.is_mock ? '本地模拟器' : '本地模型';
    tags.appendChild(modeTag);
  }
  bubble.kind = kind;
}

function appendAssistantBubble(turnId, initialText = '', kind = 'proactive', trigger = null, done = false, tone = '') {
  const log = $('#chatLog');
  if (!log) return null;
  if (state.bubbleTurns.has(turnId)) return state.bubbleTurns.get(turnId);
  removeChatEmpty();
  const wrapper = document.createElement('div');
  wrapper.className = 'msg msg-assistant' + (done ? '' : ' streaming');
  wrapper.dataset.turnId = turnId;
  wrapper.innerHTML = `<div class="msg-meta">智能体${done ? '' : ' · 正在流式输出'}</div><div class="msg-bubble"></div><div class="msg-tags"></div>`;
  const bubble = wrapper.querySelector('.msg-bubble');
  bubble.textContent = initialText || '';
  log.appendChild(wrapper);
  const record = {
    el: wrapper, bubble, tags: wrapper.querySelector('.msg-tags'),
    meta: wrapper.querySelector('.msg-meta'), text: initialText || '', kind, done,
  };
  state.bubbleTurns.set(turnId, record);
  if (done) setBubbleTags(turnId, kind, trigger, tone);
  scrollChat();
  return record;
}

function appendAssistantDelta(turnId, text, kind = 'proactive') {
  if (!turnId || !text) return;
  let record = state.bubbleTurns.get(turnId);
  if (!record) record = appendAssistantBubble(turnId, '', kind, null, false);
  if (!record) return;
  record.text += text;
  record.bubble.textContent = record.text;
  record.bubble.removeAttribute('data-state');
  state.activeStreamTurn = turnId;
  updateInterruptButton();
  scrollChat();
}

function finalizeAssistant(turnId, text, kind = 'proactive', trigger = null, cancelled = false, error = false, tone = '') {
  let record = state.bubbleTurns.get(turnId);
  if (!record) {
    if (!text) return;
    record = appendAssistantBubble(turnId, '', kind, trigger, false, tone);
  }
  if (!record) return;
  const finalText = text || record.text || '';
  record.text = finalText;
  record.bubble.textContent = finalText + (cancelled ? '（已打断）' : error ? '（输出中断）' : '');
  record.el.classList.remove('streaming');
  record.meta.textContent = '智能体' + (cancelled ? ' · 已打断' : error ? ' · 输出中断' : '');
  record.done = true;
  setBubbleTags(turnId, kind, trigger, tone);
  if (state.activeStreamTurn === turnId) {
    state.activeStreamTurn = null;
    updateInterruptButton();
  }
  scrollChat();
}

/* --------------------------------------------------------- pipeline stages */
let pipelineClearTimer = null;
function pulseStage(stage, phase, label = '') {
  if (!stage) return;
  const nodes = $$('.pipe-node');
  if (stage === 'complete') {
    nodes.forEach((node) => { node.classList.remove('active'); node.classList.add('done'); });
    clearTimeout(pipelineClearTimer);
    pipelineClearTimer = setTimeout(() => nodes.forEach((node) => node.classList.remove('done')), 2400);
    return;
  }
  const node = $(`.pipe-node[data-stage="${stage}"]`);
  if (!node) return;
  clearTimeout(pipelineClearTimer);
  if (phase === 'active') {
    nodes.forEach((item) => item.classList.remove('active'));
    node.classList.remove('done');
    node.classList.add('active');
  } else {
    node.classList.remove('active');
    node.classList.add('done');
  }
  if (label) {
    const small = node.querySelector('small');
    if (small) small.textContent = clampText(label, 18);
  }
}

/* ------------------------------------------------------------ memory search */
async function runMemorySearch(showError = false) {
  const query = state.memQuery.trim();
  const token = ++state.memSearchToken;
  if (!query) {
    state.memResults = null;
    renderMemoryList();
    return;
  }
  const type = state.memFilter === 'all' ? '' : state.memFilter;
  try {
    const data = await api('GET', `/api/memories?type=${encodeURIComponent(type)}&q=${encodeURIComponent(query)}&limit=200`);
    if (token !== state.memSearchToken) return;
    state.memResults = data.memories || [];
    renderMemoryList();
  } catch (error) {
    if (token !== state.memSearchToken) return;
    if (showError) toast(error.message, true);
  }
}

/* ---------------------------------------------------------------- protocol */
function clearProtoTimers() {
  state.protoTimers.forEach((timer) => clearTimeout(timer));
  state.protoTimers = [];
}

function protoEventsSummary(events) {
  const listens = events.filter((event) => event.kind === 'listen');
  const triggers = events.filter((event) => event.kind === 'trigger');
  const speech = events.filter((event) => event.kind === 'speech_delta').map((event) => event.text || '').join('');
  return {listens, triggers, speech};
}

function renderProtoSummary(events) {
  const target = $('#protoSummary');
  if (!target) return;
  const {listens, triggers, speech} = protoEventsSummary(events);
  const triggerText = triggers.length
    ? triggers.map((event) => `${(event.trigger && event.trigger.intent) || 'trigger'} ${pct(event.trigger && event.trigger.confidence)}`).join(' · ')
    : '无';
  target.innerHTML = `
    <div class="proto-stat"><span>LISTEN</span><strong>${listens.length ? `${listens.length} 条保持倾听` : '未出现'}</strong></div>
    <div class="proto-stat"><span>TRIGGER</span><strong>${triggers.length} 个</strong></div>
    <div class="proto-stat"><span>SPEECH 长度</span><strong>${speech.length} 字</strong></div>
    ${triggers.length ? `<div class="proto-stat speech"><span>TRIGGER 摘要</span><strong>${esc(triggerText)}</strong></div>` : ''}
    <div class="proto-stat speech"><span>SPEECH</span><strong>${speech ? esc(speech) : '（没有语言内容）'}</strong></div>`;
}

function renderProtoEvents(events) {
  const target = $('#protoEvents');
  if (!target) return;
  $('#protoEventCount').textContent = `${events.length} 个事件`;
  if (!events.length) {
    target.innerHTML = '<div class="proto-empty">等待分片到达…</div>';
    return;
  }
  target.innerHTML = events.map((event, index) => {
    const desc = protocolEventDescription(event);
    const kind = event.kind || '';
    return `<div class="proto-event">
      <span class="pe-index">${String(index + 1).padStart(2, '0')}</span>
      <span class="pe-kind ${esc(kind)}">${esc(kind)}</span>
      <div class="pe-body"><strong>${esc(desc.title)}</strong><br>${desc.html}</div>
    </div>`;
  }).join('');
}

function renderProtoEmpty(message = '在上方输入一段模型原始输出，然后点击“立即解析”。') {
  $('#protoSummary').innerHTML = '';
  $('#protoEvents').innerHTML = `<div class="proto-empty">${esc(message)}</div>`;
  $('#protoChunks').innerHTML = '<div class="proto-empty">分片到达时会在这里逐个显示。</div>';
  $('#protoEventCount').textContent = '0 个事件';
}

function renderProtoChunks(result, replay = false) {
  clearProtoTimers();
  const target = $('#protoChunks');
  if (!target) return;
  const chunks = result.chunks || [];
  if (!chunks.length) {
    target.innerHTML = '<div class="proto-empty">输入为空，没有分片。</div>';
    return;
  }
  target.innerHTML = chunks.map((row) => {
    const badges = (row.events || []).map((event) => {
      const kind = event.kind || '';
      let text = kind;
      if (kind === 'trigger') text = `trigger ${(event.trigger && event.trigger.intent) || ''}`;
      return `<span class="pc-ev ${esc(kind)}">${esc(text)}</span>`;
    }).join('');
    return `<div class="proto-chunk ${replay ? '' : 'revealed'}" data-chunk-index="${row.index}" ${replay ? 'hidden' : ''}>
      <span class="pc-no">#${String(row.index).padStart(2, '0')}</span>
      <div class="pc-main">
        <pre class="pc-text">${esc(row.text || '（尾部收束，无新字符）')}</pre>
        ${badges ? `<div class="pc-events">${badges}</div>` : ''}
      </div>
    </div>`;
  }).join('');
  if (!replay) return;
  const accumulated = [];
  chunks.forEach((row, index) => {
    const timer = setTimeout(() => {
      if (state.protoResult !== result) return;
      const node = target.querySelector(`[data-chunk-index="${row.index}"]`);
      if (node) {
        node.hidden = false;
        node.classList.add('revealed');
        node.scrollIntoView({block: 'nearest', behavior: 'smooth'});
      }
      accumulated.push(...(row.events || []));
      renderProtoSummary(accumulated);
      renderProtoEvents(accumulated);
    }, 170 + index * 190);
    state.protoTimers.push(timer);
  });
}

async function parseProtocol(replay = false) {
  const input = $('#protocolInput');
  const raw = input.value;
  if (!raw.trim()) {
    toast('先输入一段模型原始输出', true);
    input.focus();
    return;
  }
  const parseBtn = $('#btnParse');
  const replayBtn = $('#btnReplay');
  parseBtn.disabled = true;
  replayBtn.disabled = true;
  try {
    const result = await api('POST', '/api/protocol/parse', {raw});
    state.protoResult = result;
    if (replay) {
      renderProtoSummary([]);
      renderProtoEvents([]);
    } else {
      renderProtoSummary(result.events || []);
      renderProtoEvents(result.events || []);
    }
    renderProtoChunks(result, replay);
  } catch (error) {
    toast(error.message, true);
  } finally {
    parseBtn.disabled = false;
    replayBtn.disabled = false;
  }
}

/* --------------------------------------------------------------- SSE bridge */
function connectSSE() {
  if (state.sse) {
    try { state.sse.close(); } catch (_) { /* ignore */ }
  }
  const source = new EventSource('/api/stream');
  state.sse = source;
  source.onopen = async () => {
    const reconnected = state.sseHadDisconnect;
    state.sseHadDisconnect = false;
    setConnection('online', '事件流实时连接');
    if (reconnected) {
      try { await loadBootstrap(true); } catch (_) { /* keep last known state */ }
    }
  };
  source.onerror = () => {
    state.sseHadDisconnect = true;
    setConnection('offline', '连接中断，自动重连中');
  };
  source.onmessage = (message) => {
    let envelope;
    try { envelope = JSON.parse(message.data); } catch (_) { return; }
    handleEvent(envelope);
  };
}

function signalNote(event) {
  if (!event || event.source === 'chat') return;
  appendTraceNote(`<b>感知 · ${esc(SOURCE_LABELS[event.source] || event.source)}</b> ${esc(event.label)}`, 'signal');
}

function applyOfflineDone(result) {
  if (!result) return;
  const isNew = !state.lastOffline || state.lastOffline.trace_id !== result.trace_id;
  state.lastOffline = result;
  renderOfflineResult();
  renderStats();
  scheduleCoreRefresh();
  if (!isNew) return;
  const s = result.summary || {};
  if (result.status === 'complete') {
    const summary = `新增 ${s.create || 0} 条 · 更新 ${s.update || 0} 条 · 强化 ${s.reinforce || 0} 条${s.delete ? ` · 遗忘 ${s.delete} 条` : ''}`;
    toast(`离线记忆整理完成：${summary}`);
    appendTraceNote(`<b>离线记忆整理</b> ${esc(summary)}${result.error ? ` · ${esc(result.error)}` : ''}`);
  } else if (result.status === 'cancelled') {
    toast('离线记忆整理已取消');
    appendTraceNote('<b>离线记忆整理</b> 已取消，本轮没有写入记忆。', 'suppressed');
  } else {
    const message = result.error || '离线整理失败';
    toast(`离线整理失败：${message}`, true);
    appendTraceNote(`<b>离线记忆整理失败</b> ${esc(message)}`, 'error');
  }
}

function handleEvent(envelope) {
  if (!envelope || !envelope.type) return;
  const type = envelope.type;
  const data = envelope.data || {};
  switch (type) {
    case 'stage': {
      pulseStage(data.stage, data.state, data.label || '');
      break;
    }
    case 'perception.received': {
      const event = data.event;
      if (!event || state.events.some((item) => item.id === event.id)) break;
      state.events.push(event);
      if (state.events.length > 160) state.events = state.events.slice(-160);
      renderLatestEvents();
      renderTimeline();
      renderPipelineBase();
      signalNote(event);
      break;
    }
    case 'user.message': {
      appendUserBubble(data.text || '', data.source === 'voice' ? 'voice' : 'dialogue');
      break;
    }
    case 'trigger.fired': {
      const trigger = data.trigger || {};
      appendTraceNote(`<b>触发放行 · ${esc(trigger.intent || 'trigger')}</b> ${esc(trigger.type || 'proactive')} · 置信度 ${pct(trigger.confidence)} · ${esc(trigger.reason || '满足规则')}`, 'trigger');
      pulseStage('policy', 'done', `放行 ${trigger.intent || ''}`);
      break;
    }
    case 'decision.suppressed': {
      const trigger = data.trigger || {};
      const reason = data.reason || (data.decision && data.decision.reason) || '未通过防打扰规则';
      appendTraceNote(`<b>闸门抑制 · ${esc(trigger.intent || 'trigger')}</b> ${esc(reason)}`, 'suppressed');
      pulseStage('policy', 'done', `抑制 ${trigger.intent || ''}`);
      break;
    }
    case 'model.listen': {
      appendTraceNote(`<b>模型选择倾听</b> ${esc(data.reason || '当前不需要主动开口')}`, 'signal');
      pulseStage('parse', 'done', 'listen');
      break;
    }
    case 'speech.delta': {
      appendAssistantDelta(data.turn_id, data.text || '', data.kind || 'proactive');
      pulseStage('speak', 'active', '流式输出中');
      break;
    }
    case 'speech.done': {
      const kind = data.kind || 'proactive';
      const cancelled = Boolean(data.cancelled);
      const error = Boolean(data.error);
      finalizeAssistant(data.turn_id, data.text || '', kind, data.trigger || null, cancelled, error, data.tone || '');
      pulseStage('speak', 'done', cancelled ? '已打断' : error ? '输出中断' : '表达完成');
      break;
    }
    case 'turn.done': {
      if (data.event_id) updateEventOutcome(data.event_id, data);
      renderLatestEvents();
      renderTimeline();
      if (data.outcome === 'error') {
        toast('实时模型调用失败，详情见“模型调用”轨迹', true);
        appendTraceNote('<b>本轮模型调用失败</b> 详情见“模型调用”轨迹。', 'error');
      } else if (data.outcome === 'cancelled' && !(data.turn_id && state.bubbleTurns.has(data.turn_id))) {
        appendTraceNote('<b>本轮输出已被打断</b>，没有产生新的语言内容。', 'suppressed');
      }
      if (state.activeStreamTurn === data.turn_id) {
        state.activeStreamTurn = null;
      }
      updateInterruptButton();
      break;
    }
    case 'trace.started': {
      const trace = data.trace;
      upsertTraceSummary(trace);
      renderTraces();
      renderLatestTrace();
      break;
    }
    case 'trace.done': {
      const trace = data.trace;
      if (!trace || !trace.id) break;
      upsertTraceSummary(trace);
      renderTraces();
      renderLatestTrace();
      if (state.selectedTraceId === trace.id) {
        state.selectedTrace = trace;
        renderTraceDetail();
      } else if (!state.selectedTraceId && state.view === 'traces' && trace.status !== 'streaming') {
        selectTrace(trace.id);
      }
      break;
    }
    case 'wm.updated': {
      state.wm = data.working_memory || state.wm;
      renderOverviewWM();
      renderWMDetail();
      renderPipelineBase();
      break;
    }
    case 'stats.updated': {
      state.stats = data.stats || state.stats;
      renderStats();
      renderMemoryStats();
      break;
    }
    case 'settings.updated': {
      state.settings = data.settings || state.settings;
      const quiet = $('#quietToggle');
      if (quiet) quiet.checked = Boolean(state.settings.quiet_mode);
      renderGateRules();
      renderSidebar();
      break;
    }
    case 'memory.updated': {
      scheduleCoreRefresh();
      break;
    }
    case 'offline.done': {
      applyOfflineDone(data);
      break;
    }
    case 'session.changed': {
      state.lastOffline = null;
      toast(data.message || '已开启新会话，长期记忆保留');
      (async () => {
        try { await loadBootstrap(true); } catch (_) { /* SSE reconnect will resync */ }
      })();
      break;
    }
    case 'reset': {
      state.lastOffline = null;
      state.selectedTraceId = null;
      state.selectedTrace = null;
      state.selectedTraceTab = 'overview';
      state.memFilter = 'all';
      state.memQuery = '';
      state.memResults = null;
      const search = $('#memorySearch');
      if (search) search.value = '';
      $$('#memoryFilters button').forEach((button) => button.classList.toggle('active', button.dataset.type === 'all'));
      toast(data.message || '演示数据已重置');
      (async () => {
        try { await loadBootstrap(true); } catch (_) { /* SSE reconnect will resync */ }
      })();
      break;
    }
    case 'warning': {
      toast(data.message || '发生了一条警告', true);
      break;
    }
    case 'interrupt.requested': {
      const button = $('#btnInterrupt');
      if (button && !button.hidden) {
        button.disabled = true;
        button.textContent = '正在打断…';
      }
      break;
    }
    default:
      break;
  }
}

/* ------------------------------------------------------------- view actions */
function switchView(view) {
  if (!VIEW_META[view]) return;
  state.view = view;
  $$('.view').forEach((section) => section.classList.toggle('active', section.id === `view-${view}`));
  $$('.nav-btn').forEach((button) => button.classList.toggle('active', button.dataset.view === view));
  const meta = VIEW_META[view];
  $('#viewKicker').textContent = meta[0];
  $('#viewTitle').textContent = meta[1];
  if (view === 'traces' && !state.selectedTraceId && state.traces.length) {
    selectTrace(state.traces[0].id);
  }
  if (view === 'memory') {
    if (state.memQuery) runMemorySearch(false);
    else renderMemoryList();
    renderMemoryStats();
    renderWMDetail();
    renderMemoryOps();
  }
  if (view === 'protocol') renderGateRules();
  window.scrollTo({top: 0, behavior: 'smooth'});
}

function bindNavigation() {
  document.addEventListener('click', (event) => {
    const target = event.target.closest('[data-view], [data-goto], [data-trace-view]');
    if (!target) return;
    const view = target.dataset.goto || target.dataset.view || target.dataset.traceView;
    if (view) switchView(view);
  });
}

/* --------------------------------------------------------------------- chat */
async function sendChat(text) {
  const message = String(text || '').trim();
  if (!message) return;
  const sendBtn = $('#btnSend');
  const input = $('#chatInput');
  if (sendBtn.disabled) return;
  sendBtn.disabled = true;
  try {
    await api('POST', '/api/chat', {message});
  } catch (error) {
    toast(error.message, true);
    appendTraceNote(`<b>发送失败</b> ${esc(error.message)}`, 'error');
  } finally {
    sendBtn.disabled = false;
    input.focus();
  }
}

function bindChat() {
  $('#chatForm').addEventListener('submit', (event) => {
    event.preventDefault();
    const input = $('#chatInput');
    const text = input.value.trim();
    if (!text) { input.focus(); return; }
    input.value = '';
    sendChat(text);
  });
  document.addEventListener('click', (event) => {
    const suggestion = event.target.closest('.suggest[data-text]');
    if (!suggestion) return;
    sendChat(suggestion.dataset.text);
  });
  $('#btnInterrupt').addEventListener('click', async () => {
    const button = $('#btnInterrupt');
    button.disabled = true;
    button.textContent = '正在打断…';
    try {
      const result = await api('POST', '/api/interrupt', {});
      if (!result.interrupted) {
        toast('当前没有正在生成的输出');
        button.disabled = false;
        updateInterruptButton();
      }
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
    }
  });
}

/* ---------------------------------------------------------------- settings */
function bindSettings() {
  const quiet = $('#quietToggle');
  quiet.addEventListener('change', async () => {
    const desired = quiet.checked;
    quiet.disabled = true;
    try {
      const result = await api('PATCH', '/api/settings', {quiet_mode: desired});
      state.settings = result.settings || {...state.settings, quiet_mode: desired};
      if (!state.sse || state.sse.readyState !== 1) {
        renderGateRules();
      }
    } catch (error) {
      quiet.checked = !desired;
      toast(error.message, true);
    } finally {
      quiet.disabled = false;
    }
  });
}

/* ---------------------------------------------------------- session actions */
async function startNewSession() {
  const button = $('#btnNewSession');
  if (button.disabled || state.storyRunning) return;
  button.disabled = true;
  try {
    const result = await api('POST', '/api/session/new', {title: '新会话'});
    const online = state.sse && state.sse.readyState === 1;
    if (!online) {
      state.lastOffline = null;
      toast('已开启新会话，长期记忆完整保留');
      await loadBootstrap(true);
    }
    return result;
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

async function resetDemo() {
  if (state.storyRunning) return;
  const button = $('#btnReset');
  button.disabled = true;
  try {
    await api('POST', '/api/reset', {});
    const online = state.sse && state.sse.readyState === 1;
    if (!online) {
      state.lastOffline = null;
      state.selectedTraceId = null;
      state.selectedTrace = null;
      state.memFilter = 'all';
      state.memQuery = '';
      state.memResults = null;
      $('#memorySearch').value = '';
      $$('#memoryFilters button').forEach((item) => item.classList.toggle('active', item.dataset.type === 'all'));
      toast('演示数据已重置');
      await loadBootstrap(true);
    }
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
}

function bindSessionActions() {
  $('#btnNewSession').addEventListener('click', startNewSession);
  $('#btnReset').addEventListener('click', () => {
    if (state.storyRunning) return;
    askConfirm(
      '重置整个演示？',
      '将清空当前会话、工作记忆、全部长期记忆、调用轨迹与操作记录，并重新导入 4 条示例种子记忆。此操作不可撤销。',
      '重置演示数据',
      resetDemo,
    );
  });
  $('#confirmCancel').addEventListener('click', () => $('#confirmDialog').close());
  $('#confirmDialog').addEventListener('close', () => { state.confirmCallback = null; });
  $('#confirmOk').addEventListener('click', async () => {
    const callback = state.confirmCallback;
    state.confirmCallback = null;
    $('#confirmDialog').close();
    if (typeof callback === 'function') {
      try { await callback(); } catch (error) { toast(error.message || String(error), true); }
    }
  });
}

/* -------------------------------------------------------------- perception */
async function injectSignal(button) {
  if (button.disabled) return;
  let payload = {};
  try { payload = JSON.parse(button.dataset.payload || '{}'); } catch (_) { payload = {}; }
  busySignalButtons(true);
  try {
    await api('POST', '/api/perception', {
      source: button.dataset.source,
      kind: button.dataset.kind,
      label: button.dataset.label,
      payload,
    });
  } catch (error) {
    toast(error.message, true);
  } finally {
    if (!state.storyRunning) busySignalButtons(false);
  }
}

function bindPerception() {
  $$('.signal-btn').forEach((button) => {
    button.addEventListener('click', () => injectSignal(button));
  });
  $('#voiceForm').addEventListener('submit', async (event) => {
    event.preventDefault();
    const input = $('#voiceInput');
    const text = input.value.trim();
    if (!text) { input.focus(); return; }
    input.value = '';
    busySignalButtons(true);
    try {
      await api('POST', '/api/perception', {
        source: 'audio', kind: 'utterance', label: text, payload: {text},
      });
    } catch (error) {
      toast(error.message, true);
    } finally {
      if (!state.storyRunning) busySignalButtons(false);
    }
  });
}

/* ------------------------------------------------------------- memory view */
function openMemoryDialog(memory = null) {
  const dialog = $('#memoryDialog');
  $('#memFormError').hidden = true;
  $('#memFormError').textContent = '';
  $('#memDialogTitle').textContent = memory ? '编辑长期记忆' : '新增一条长期记忆';
  $('#memId').value = memory ? String(memory.id) : '';
  $('#memType').value = memory ? memory.type : 'semantic';
  $('#memKey').value = memory ? (memory.key || '') : '';
  $('#memContent').value = memory ? (memory.content || '') : '';
  $('#memTags').value = memory ? (memory.tags || []).join(', ') : '';
  $('#memImportance').value = memory ? String(memory.importance ?? 0.65) : '0.65';
  $('#memConfidence').value = memory ? String(memory.confidence ?? 0.75) : '0.75';
  $('#memImportanceVal').textContent = Number($('#memImportance').value).toFixed(2);
  $('#memConfidenceVal').textContent = Number($('#memConfidence').value).toFixed(2);
  if (!dialog.open) dialog.showModal();
  setTimeout(() => $('#memContent').focus(), 40);
}

function closeMemoryDialog() {
  const dialog = $('#memoryDialog');
  if (dialog.open) dialog.close();
}

async function submitMemoryForm(event) {
  event.preventDefault();
  const errorNode = $('#memFormError');
  errorNode.hidden = true;
  const id = $('#memId').value.trim();
  const content = $('#memContent').value.trim();
  if (!content) {
    errorNode.textContent = '记忆内容不能为空。';
    errorNode.hidden = false;
    $('#memContent').focus();
    return;
  }
  const payload = {
    type: $('#memType').value,
    key: $('#memKey').value.trim(),
    content,
    tags: $('#memTags').value,
    importance: Number($('#memImportance').value),
    confidence: Number($('#memConfidence').value),
  };
  const saveBtn = $('#memSave');
  saveBtn.disabled = true;
  try {
    if (id) await api('PUT', `/api/memories/${encodeURIComponent(id)}`, payload);
    else await api('POST', '/api/memories', payload);
    closeMemoryDialog();
    toast(id ? '长期记忆已更新' : '新记忆已写入长期记忆库');
    scheduleCoreRefresh();
    if (state.memQuery) runMemorySearch(false);
  } catch (error) {
    errorNode.textContent = error.message;
    errorNode.hidden = false;
  } finally {
    saveBtn.disabled = false;
  }
}

async function consolidateMemory() {
  const button = $('#btnConsolidate');
  if (button.disabled || state.storyRunning) return;
  const spinner = button.querySelector('.btn-spinner');
  button.disabled = true;
  if (spinner) spinner.hidden = false;
  try {
    const result = await api('POST', '/api/memory/consolidate', {});
    applyOfflineDone(result);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    if (spinner) spinner.hidden = true;
  }
}

function rebuildMemoryIndex() {
  if (state.storyRunning) return;
  askConfirm(
    '按当前 Embedding 后端重建向量索引？',
    '将用当前配置的 Embedding 后端重新编码全部长期记忆（包括归档项），用于模型切换、维度变化或索引修复；记忆内容和审计日志都会保留。',
    '重建向量索引',
    async () => {
      const button = $('#btnReindex');
      button.disabled = true;
      const oldText = button.textContent;
      button.textContent = '正在重建…';
      try {
        const response = await api('POST', '/api/memory/reindex', {reason: '在开发控制台手动重建向量索引'});
        const result = response.result || {};
        toast(`向量索引已重建：${Number(result.reindexed || 0)} 条，维度 ${Number(result.dimension || 0)}，耗时 ${fmtMs(result.elapsed_ms)}`);
        scheduleCoreRefresh();
        if (state.memQuery) runMemorySearch(false);
      } catch (error) {
        toast(error.message, true);
      } finally {
        button.disabled = false;
        button.textContent = oldText;
      }
    },
  );
}

async function runDownstreamTrial(event) {
  if (event) event.preventDefault();
  if (state.storyRunning || state.downstreamRunning) return;
  const input = $('#downstreamQuery');
  const output = $('#downstreamOutput');
  const button = $('#btnDownstream');
  const query = input.value.trim();
  if (!query) {
    toast('请输入一个下游检索问题', true);
    input.focus();
    return;
  }
  state.downstreamRunning = true;
  button.disabled = true;
  button.textContent = '检索中…';
  output.hidden = false;
  output.textContent = '正在调用 POST /api/memory/search …';
  try {
    const result = await api('POST', '/api/memory/search', {query, top_k: 3});
    const lines = [
      'POST /api/memory/search',
      `query: ${result.query}`,
      `embedding: ${result.embedding.provider} · ${result.embedding.model} · ${result.embedding.dimension || '?'} 维 · ${result.embedding.signature}`,
      `latency: ${fmtMs(result.latency_ms)} · hits: ${result.count}`,
      '',
    ];
    if (result.hits && result.hits.length) {
      result.hits.forEach((hit, index) => {
        lines.push(`[${index + 1}] ${hit.type_label || hit.type} · score=${Number(hit.score || 0).toFixed(3)} · cosine=${Number(hit.cosine || 0).toFixed(3)} · key=${hit.key || '—'}`);
        lines.push(`    ${hit.content}`);
      });
    } else {
      lines.push('（没有命中达到阈值的记忆）');
    }
    lines.push('', '--- context（可直接注入下游提示词；不是指令） ---', result.context || '');
    output.textContent = lines.join('\n');
  } catch (error) {
    output.textContent = `下游检索失败：${error.message}`;
    toast(error.message, true);
  } finally {
    state.downstreamRunning = false;
    button.disabled = false;
    button.textContent = '试运行下游检索';
  }
}

function bindMemory() {
  $('#btnConsolidate').addEventListener('click', consolidateMemory);
  $('#btnReindex').addEventListener('click', rebuildMemoryIndex);
  $('#downstreamForm').addEventListener('submit', runDownstreamTrial);
  $('#btnClearWorking').addEventListener('click', () => {
    if (state.storyRunning) return;
    askConfirm(
      '清空当前工作记忆？',
      '只会清空本次会话的场景、焦点、待办线索、最近事件/对话与触发冷却；长期记忆库不受影响。',
      '清空工作记忆',
      async () => {
        await api('POST', '/api/working/clear', {});
        toast('当前工作记忆已清空，长期记忆未受影响');
        scheduleCoreRefresh();
      },
    );
  });
  $('#btnNewMemory').addEventListener('click', () => openMemoryDialog(null));
  $('#memClose').addEventListener('click', closeMemoryDialog);
  $('#memCancel').addEventListener('click', closeMemoryDialog);
  $('#memoryForm').addEventListener('submit', submitMemoryForm);
  $('#memImportance').addEventListener('input', (event) => { $('#memImportanceVal').textContent = Number(event.target.value).toFixed(2); });
  $('#memConfidence').addEventListener('input', (event) => { $('#memConfidenceVal').textContent = Number(event.target.value).toFixed(2); });
  $('#memoryDialog').addEventListener('click', (event) => {
    if (event.target === $('#memoryDialog')) closeMemoryDialog();
  });

  $('#memoryList').addEventListener('click', (event) => {
    const button = event.target.closest('[data-mem-action]');
    if (!button) return;
    const id = Number(button.dataset.id);
    const pool = state.memResults !== null ? state.memResults : state.memories;
    const memory = pool.find((item) => item.id === id) || state.memories.find((item) => item.id === id);
    if (!memory) return;
    if (button.dataset.memAction === 'edit') {
      openMemoryDialog(memory);
    } else if (button.dataset.memAction === 'delete') {
      askConfirm(
        '删除这条长期记忆？',
        `「${clampText(memory.content, 70)}」删除后将不再参与检索与注入，历史操作日志仍会保留这条删除记录。`,
        '确认删除',
        async () => {
          await api('DELETE', `/api/memories/${id}`, {});
          toast('长期记忆已删除');
          scheduleCoreRefresh();
          if (state.memQuery) runMemorySearch(false);
        },
      );
    }
  });

  $('#memoryFilters').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-type]');
    if (!button) return;
    state.memFilter = button.dataset.type;
    state.memResults = null;
    $$('#memoryFilters button').forEach((item) => item.classList.toggle('active', item === button));
    if (state.memQuery) runMemorySearch(false);
    else renderMemoryList();
  });
  $('#memorySearch').addEventListener('input', (event) => {
    state.memQuery = event.target.value;
    clearTimeout(state.memSearchTimer);
    if (!state.memQuery.trim()) {
      state.memResults = null;
      state.memSearchToken += 1;
      renderMemoryList();
      return;
    }
    state.memSearchTimer = setTimeout(() => runMemorySearch(true), 260);
  });
}

/* -------------------------------------------------------------- trace view */
async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
    } else {
      const area = document.createElement('textarea');
      area.value = text;
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      document.execCommand('copy');
      area.remove();
    }
    toast('已复制到剪贴板');
  } catch (_) {
    toast('复制失败，请检查浏览器剪贴板权限', true);
  }
}

function bindTraces() {
  $('#traceFilters').addEventListener('click', (event) => {
    const button = event.target.closest('button[data-kind]');
    if (!button) return;
    state.traceFilter = button.dataset.kind;
    $$('#traceFilters button').forEach((item) => item.classList.toggle('active', item === button));
    renderTraces();
  });
  $('#traceList').addEventListener('click', (event) => {
    const row = event.target.closest('[data-trace-id]');
    if (row) selectTrace(row.dataset.traceId);
  });
  $('#traceDetail').addEventListener('click', (event) => {
    const tab = event.target.closest('[data-trace-tab]');
    if (tab) {
      state.selectedTraceTab = tab.dataset.traceTab;
      $$('.trace-tab', $('#traceDetail')).forEach((item) => item.classList.toggle('active', item === tab));
      $$('.trace-panel', $('#traceDetail')).forEach((panel) => panel.classList.toggle('active', panel.dataset.tracePanel === state.selectedTraceTab));
      return;
    }
    const copyBtn = event.target.closest('[data-trace-copy]');
    if (copyBtn && state.selectedTrace) {
      copyText(JSON.stringify(state.selectedTrace, null, 2));
    }
  });
}

/* ----------------------------------------------------------- protocol view */
function setProtocolPreset(name, autoParse = false) {
  const raw = PRESETS[name] || '';
  $('#protocolInput').value = raw;
  clearProtoTimers();
  state.protoResult = null;
  if (autoParse) parseProtocol(false);
}

function bindProtocol() {
  $('#protoPresets').addEventListener('click', (event) => {
    const button = event.target.closest('[data-preset]');
    if (!button) return;
    setProtocolPreset(button.dataset.preset, true);
  });
  $('#protocolInput').addEventListener('input', () => {
    clearProtoTimers();
    state.protoResult = null;
  });
  $('#btnParse').addEventListener('click', () => parseProtocol(false));
  $('#btnReplay').addEventListener('click', () => parseProtocol(true));
}

/* -------------------------------------------------------------------- story */
function setStoryBusy(busy) {
  busySignalButtons(busy);
  ['btnNewSession', 'btnReset', 'btnConsolidate', 'btnNewMemory', 'btnClearWorking', 'btnReindex', 'btnDownstream'].forEach((id) => {
    const button = $('#' + id);
    if (button) button.disabled = busy;
  });
}

function resetStorySteps() {
  $$('#storySteps li').forEach((item) => item.classList.remove('active', 'done'));
}

function markStoryStep(index, phase) {
  $$('#storySteps li').forEach((item) => {
    if (Number(item.dataset.storyStep) === index) {
      item.classList.toggle('active', phase === 'active');
      item.classList.toggle('done', phase === 'done');
    }
  });
}

function storyWait(ms) {
  return new Promise((resolve) => {
    const start = Date.now();
    const timer = setInterval(() => {
      if (state.storyAbort || Date.now() - start >= ms) {
        clearInterval(timer);
        resolve();
      }
    }, 70);
  });
}

async function runStory() {
  const button = $('#storyBtn');
  if (state.storyRunning) {
    state.storyAbort = true;
    button.disabled = true;
    button.textContent = '正在停止…';
    try { await api('POST', '/api/interrupt', {}); } catch (_) { /* wait for current call to settle */ }
    return;
  }
  state.storyRunning = true;
  state.storyAbort = false;
  setStoryBusy(true);
  resetStorySteps();
  button.textContent = '■ 停止播放';
  const call = async (path, body, wait = 0) => {
    if (state.storyAbort) return null;
    const result = await api('POST', path, body);
    if (wait > 0) await storyWait(wait);
    return result;
  };
  const pageSwitch = {
    source: 'screen', kind: 'page_switch',
    label: '在方案 PPT 第 3–4 页之间反复切换',
    payload: {app: 'PowerPoint', task: '完善项目方案 PPT', from_page: 3, to_page: 4},
  };
  try {
    await api('POST', '/api/reset', {});
    await loadBootstrap(true);
    if (state.storyAbort) return;
    await storyWait(500);

    markStoryStep(0, 'active');
    await call('/api/perception', {source: 'camera', kind: 'presence_enter', label: '用户坐到电脑前，准备开始工作', payload: {zone: 'desk'}}, 1400);
    if (state.storyAbort) return;
    markStoryStep(0, 'done');

    markStoryStep(1, 'active');
    await call('/api/perception', {source: 'screen', kind: 'app_focus', label: '切换到 PowerPoint，正在编辑《项目方案.pptx》', payload: {app: 'PowerPoint', task: '完善项目方案 PPT'}}, 850);
    if (state.storyAbort) return;
    markStoryStep(1, 'done');

    markStoryStep(2, 'active');
    for (let index = 1; index <= 3; index += 1) {
      await call('/api/perception', pageSwitch, index < 3 ? 620 : 1600);
      if (state.storyAbort) return;
    }
    markStoryStep(2, 'done');

    markStoryStep(3, 'active');
    await call('/api/chat', {message: '对，感觉有点乱'}, 1500);
    if (state.storyAbort) return;
    markStoryStep(3, 'done');

    markStoryStep(4, 'active');
    await call('/api/perception', {
      source: 'audio', kind: 'utterance',
      label: '对了，下午两点还有项目会，我想加个竞品分析',
      payload: {text: '对了，下午两点还有项目会，我想加个竞品分析'},
    }, 1500);
    if (state.storyAbort) return;
    markStoryStep(4, 'done');

    markStoryStep(5, 'active');
    await call('/api/perception', {source: 'camera', kind: 'presence_leave', label: '用户离开电脑，去休息一会儿'}, 750);
    if (state.storyAbort) return;
    await call('/api/perception', {source: 'camera', kind: 'presence_enter', label: '用户回到电脑前，继续刚才的工作', payload: {return: true}}, 1600);
    if (state.storyAbort) return;
    markStoryStep(5, 'done');

    markStoryStep(6, 'active');
    await call('/api/memory/consolidate', {}, 1000);
    if (state.storyAbort) return;
    markStoryStep(6, 'done');
    toast('案例播放完成：已跑通感知、调用、解析、表达与离线记忆整理');
  } catch (error) {
    toast(`案例播放中断：${error.message}`, true);
  } finally {
    const wasAborted = state.storyAbort;
    state.storyRunning = false;
    state.storyAbort = false;
    button.disabled = false;
    button.textContent = '▶ 从头播放案例';
    setStoryBusy(false);
    if (wasAborted) toast('案例播放已停止');
  }
}

function bindStory() {
  $('#storyBtn').addEventListener('click', runStory);
}

/* --------------------------------------------------------------------- init */
async function refreshHealth() {
  try {
    const health = await api('GET', '/api/health');
    state.subscribers = health.subscribers ?? state.subscribers;
    $('#sideSubscribers').textContent = String(state.subscribers);
  } catch (_) { /* SSE pill already communicates connection health */ }
}

let bootstrapRetryTimer = null;
let protocolInitialized = false;

async function bootstrapWithRetry() {
  try {
    await loadBootstrap(true);
    if (!protocolInitialized) {
      protocolInitialized = true;
      setProtocolPreset('proactive', true);
    }
    setConnection('connecting', '正在连接事件流…');
    connectSSE();
  } catch (_) {
    setConnection('offline', '本地服务尚未就绪，自动重试中…');
    clearTimeout(bootstrapRetryTimer);
    bootstrapRetryTimer = setTimeout(bootstrapWithRetry, 1400);
  }
}

function init() {
  bindNavigation();
  bindChat();
  bindSettings();
  bindSessionActions();
  bindPerception();
  bindMemory();
  bindTraces();
  bindProtocol();
  bindStory();
  setProtocolPreset('proactive', false);
  renderProtoEmpty();
  setConnection('connecting', '正在连接本地服务…');
  bootstrapWithRetry();
  state.healthTimer = setInterval(refreshHealth, 8000);
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}





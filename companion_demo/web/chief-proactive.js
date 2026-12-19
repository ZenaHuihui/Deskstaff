/* 幕僚 · 主动业务 · 实时双工行为侦测（/chief#proactive；开发者内部使用）
 * 在真实的实时双工会话里采集麦克风 / 摄像头 / 屏幕并流式写入 Chief 双工；
 * 后端实时监听双工输入输出信号并在双工过程中调用模型判定行为、触发主动动作。
 */
'use strict';
(function () {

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
function clamp(v, lo, hi) { const n = Number(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : lo; }
function fmtT(ms) {
  ms = Number(ms) || 0;
  const sec = Math.floor(Math.abs(ms) / 1000);
  if (sec < 60) return 'T+' + sec + 's';
  const m = Math.floor(sec / 60), s = sec % 60;
  return 'T+' + m + 'm' + (s ? String(s).padStart(2, '0') + 's' : '');
}
function fmtClock(ts) {
  if (!ts) return '—';
  const d = new Date(ts);
  return isNaN(d.getTime()) ? String(ts) : d.toLocaleString('zh-CN', { hour12: false });
}
function b64Bytes(b64) {
  if (!b64) return 0;
  const s = String(b64); const pad = s.endsWith('==') ? 2 : (s.endsWith('=') ? 1 : 0);
  return Math.max(0, Math.floor(s.length * 3 / 4) - pad);
}
function float32ToB64(f32) {
  const buf = new ArrayBuffer(f32.length * 4); const view = new DataView(buf);
  for (let i = 0; i < f32.length; i += 1) view.setFloat32(i * 4, f32[i], true);
  const bytes = new Uint8Array(buf); let binary = ''; const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  return btoa(binary);
}
const SOURCE_LABELS = { audio: '麦克风', video: '视频画面', camera: '摄像头', screen: '屏幕', system: '系统', assistant: '秘书' };
const TRIGGER_LABELS = {
  manual_cue: '手动标记动作完成', barge_in: '用户插话（打断候选）', user_speech: '用户开口',
  still_watch: '画面静止观察点', still_threshold: '画面静止达阈值',
  proactive_speech: '双工模型主动开口', quiet_observed: '观察窗保持安静',
};
const IMAGE_LABELS = { video: '实时视频/屏幕帧', camera: '摄像头帧', screen: '屏幕帧', image: '画面' };
const ACTION_LABELS = {
  speak: '主动开口（speak）', listen: '保持安静（listen）', sleep: '休眠并沉淀记忆（sleep）',
  barge_in_reply: '停止输出并回应（barge_in_reply）', cloud_rewrite: '本地脱敏后云端改写（cloud_rewrite）',
};

function proToast(message, kind = '') {
  const el = $('#pro-toast'); if (!el) return;
  el.textContent = message; el.className = 'dbg-toast ' + (kind || '');
  clearTimeout(proToast._t);
  proToast._t = setTimeout(() => { el.className = 'dbg-toast hidden'; }, 4200);
}

async function proApi(method, path, body) {
  const opts = { method, headers: {} };
  if (body !== undefined && method !== 'GET') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  const text = await res.text();
  let data = text;
  try { data = text ? JSON.parse(text) : {}; } catch (_) { /* keep text */ }
  if (!res.ok) {
    const msg = (data && data.error && data.error.message) || (typeof data === 'string' ? data : '') || ('HTTP ' + res.status);
    const error = new Error(msg); error.status = res.status; error.data = data; throw error;
  }
  return data;
}

const state = {
  capabilities: null, scenarios: [], behaviors: [], personas: [], personaId: '', scenarioId: '',
  sessionId: '', session: null, watcher: null, liveActive: false, starting: false,
  mic: null, cameraStream: null, screenStream: null, screenTimer: 0, screenPreviewTimer: 0,
  frameTimer: 0, frameInFlight: false, pollTimer: 0,
  audioOutput: true, audioCtx: null, playAt: 0, audioCursor: 0, audioPolling: false,
  audioEventsSeen: 0, audioTimer: 0, lastResultRunId: '', lastSpokenUtterance: '',
  stats: { chunks: 0, audioBytes: 0, frames: 0, frameBytes: 0, lastFrameSource: '' },
  history: [], historyStats: null, historyOpen: '', inited: false, initPromise: null,
};

function currentScenario() { return state.scenarios.find(item => item.id === state.scenarioId) || null; }
function setPill(sel, text, cls) { const el = $(sel); if (!el) return; el.textContent = text; el.className = 'dbg-pill ' + (cls || ''); }
function setStatePill(text, cls) { setPill('#pro-pill-state', 'state=' + text, cls || ''); }
function setHint(text) { const el = $('#pro-live-hint'); if (el) el.textContent = text; }

function renderPills() {
  const cap = state.capabilities;
  if (cap && cap.model) {
    const m = cap.model;
    setPill('#pro-pill-model', 'model=' + (m.adapter || m.provider || '—') + ' · ' + (m.model || ''),
      m.provider === 'mock' ? 'warn' : 'ok');
  }
  if (state.sessionId) {
    const status = (state.session && state.session.status) || '—';
    setPill('#pro-pill-session', 'session=' + state.sessionId + ' · ' + status, state.liveActive ? 'ok' : '');
  } else {
    setPill('#pro-pill-session', 'session=none', '');
  }
}

function renderPersonaOptions() {
  const sel = $('#pro-persona'); if (!sel) return;
  const prev = sel.value || state.personaId;
  clear(sel);
  state.personas.forEach(p => sel.appendChild(h('option', { value: p.id },
    p.id + ' · ' + p.name + ' · ' + p.archetype + (p.active ? ' · 当前' : ''))));
  if (prev && state.personas.some(p => p.id === prev)) sel.value = prev;
  else if (state.personas.some(p => p.id === 'linyan')) sel.value = 'linyan';
  state.personaId = sel.value || '';
}

function renderScenarioSelect() {
  const sel = $('#pro-scenario-select'); if (!sel) return;
  const prev = sel.value || state.scenarioId;
  clear(sel);
  sel.appendChild(h('option', { value: '' }, '自由侦测（不判分：只看模型判定）'));
  state.scenarios.forEach(sc => sel.appendChild(h('option', { value: sc.id },
    sc.act_label + ' · ' + sc.title + '（' + sc.behavior_label + '）')));
  if (prev && state.scenarios.some(sc => sc.id === prev)) sel.value = prev;
  else if (state.scenarios.length) sel.value = state.scenarios[0].id;
  else sel.value = '';
  state.scenarioId = sel.value || '';
}

function renderBrief() {
  const box = $('#pro-brief'); if (!box) return;
  const sc = currentScenario(); clear(box);
  if (!sc) {
    box.appendChild(h('div', { class: 'dbg-muted' }, '自由侦测：不按剧本判分，模型只输出当前行为判定与建议动作。可在上方选择五幕之一，按剧本演绎并校验触发。'));
    return;
  }
  box.appendChild(h('div', { class: 'pro-line' },
    h('b', null, sc.act_label + ' · ' + sc.title), h('span', { class: 'dbg-pill' }, sc.behavior_label)));
  box.appendChild(h('div', null, '剧情：', sc.story));
  box.appendChild(h('div', { class: 'pro-quote' }, '剧本原句：', sc.script_line));
  box.appendChild(h('div', { class: 'pro-line' }, h('span', null, '体现能力：' + sc.ability)));
  const steps = (sc.frames || []).map((frame, idx) => (idx + 1) + '. ' + (frame.cue || frame.label || ''));
  if (steps.length) {
    box.appendChild(h('div', { class: 'pro-line' }, h('b', null, '演绎步骤（在镜头前 / 屏幕前照做，话术不必逐字一致）：')));
    const list = h('div', { class: 'pro-step-list' });
    steps.forEach(line => list.appendChild(h('div', null, line)));
    box.appendChild(list);
  }
  if (sc.memories && sc.memories.length) {
    box.appendChild(h('div', { class: 'pro-line' }, h('b', null, '剧本记忆背景：'),
      h('span', null, sc.memories.map(m => m.replace(/^\[[a-z]+\]\s*/, '')).join(' ｜ '))));
  }
  if (sc.constraints && sc.constraints.length) {
    box.appendChild(h('div', { class: 'pro-line' }, h('b', null, '策略约束：'), h('span', null, sc.constraints.join(' ｜ '))));
  }
}

function renderCue() {
  const cue = $('#pro-cue'); if (!cue) return;
  const sc = currentScenario();
  const w = state.watcher;
  if (!state.liveActive) {
    cue.className = 'pro-cue idle';
    cue.textContent = sc
      ? ('准备就绪：' + sc.act_label + ' · ' + sc.title + ' —— 点击「▶ 开启实时双工并侦测」，按演绎步骤在镜头前 / 屏幕前表现。')
      : '选择场景并开启实时双工后，按演绎步骤在镜头前 / 屏幕前表现。';
    return;
  }
  const sig = (w && w.signals) || {};
  const threshold = Math.round((w && w.still_threshold_seconds) || 420);
  const pending = w && w.pending_check;
  let msg;
  if (pending) {
    msg = '观察中：' + (pending.checkpoint_title || '') + ' · 期望 ' + pending.expect + ' · 剩余 ' + pending.remaining_seconds + 's（等待双工模型自身输出，不另调模型）';
  } else if (sig.barge_in_candidate) {
    msg = '检测到实时打断候选：你开口时双工模型正在输出 —— 用户交互优先，模型应停下并回应。';
  } else if (Number(sig.still_seconds || 0) >= threshold) {
    msg = '画面已静止 ' + Math.round(sig.still_seconds) + ' 秒（达到阈值 ' + threshold + 's）—— 双工模型应自行主动提醒（自动观察中）。';
  } else if (Number(sig.still_seconds || 0) > 0) {
    msg = '画面静止 ' + Math.round(sig.still_seconds) + ' 秒（阈值 ' + threshold + 's）：未达阈值时双工模型应保持安静。';
  } else if (sig.voiced) {
    msg = '实时双工中：正在采集你的人声（RMS ' + Number(sig.last_rms || 0).toFixed(3) + '）' + (sc ? '；用户直接说话优先于主动侦测。' : '。');
  } else if (sc && (sc.id === 'act2_barge_in_coffee' || sc.id === 'act4_deictic_redaction')) {
    msg = '实时双工进行中：直接对着麦克风说话 / 插话即可（用户优先交互）；模型会在同一双工里回应并自动记录观察结果。';
  } else {
    msg = '实时双工进行中：按演绎步骤在镜头前 / 屏幕前表现，做完后点「✅ 我已完成该动作（开始判定）」；双工模型会自己看画面、听声音并决定是否主动开口。';
  }
  cue.className = 'pro-cue';
  cue.textContent = msg;
}

function renderLiveStats() {
  const box = $('#pro-live-stats'); if (!box) return;
  clear(box);
  const w = state.watcher; const st = state.stats;
  box.appendChild(h('span', { class: 'kv blue' }, '会话', h('b', null, state.sessionId || '未开启')));
  box.appendChild(h('span', { class: 'kv' }, '麦克风',
    h('b', null, state.mic ? ('已开 · ' + st.chunks + ' 片 / ' + (st.audioBytes / 1024).toFixed(0) + 'KB') : '未开启')));
  box.appendChild(h('span', { class: 'kv' }, '摄像头', h('b', null, state.cameraStream ? '已开' : '未开')));
  box.appendChild(h('span', { class: 'kv' }, '屏幕共享', h('b', null, state.screenStream ? '已开（优先送屏幕帧）' : '未开')));
  box.appendChild(h('span', { class: 'kv' }, '视频帧',
    h('b', null, st.frames + ' 帧 / ' + (st.frameBytes / 1024).toFixed(0) + 'KB' +
      (st.lastFrameSource ? ' · 来源 ' + (IMAGE_LABELS[st.lastFrameSource] || st.lastFrameSource) : ''))));
  if (w) {
    box.appendChild(h('span', { class: 'kv ' + (w.enabled ? 'ok' : '') }, '实时侦测',
      h('b', null, w.enabled ? ('双工模型自身侦测 · 已观察判定 ' + w.eval_count + ' 次') : '已停止')));
  }
  box.appendChild(h('span', { class: 'kv ' + (state.audioOutput ? 'ok' : '') }, '双工语音输出',
    h('b', null, (state.audioOutput ? '播放中' : '已静音') + ' · 收到 ' + state.audioEventsSeen + ' 段')));
}

function renderLiveState() {
  const box = $('#pro-live-state'); if (!box) return;
  clear(box);
  const w = state.watcher;
  if (!w || !w.signals) { box.appendChild(h('span', { class: 'kv' }, '等待实时双工感知信号…')); return; }
  const sig = w.signals;
  box.appendChild(h('span', { class: 'kv blue' }, '运行', h('b', null, fmtT(w.elapsed_ms))));
  box.appendChild(h('span', { class: 'kv' }, '输入窗口',
    h('b', null, sig.windows + '（音频 ' + sig.audio_windows + ' / 人声 ' + sig.voiced_windows + '）')));
  box.appendChild(h('span', { class: 'kv ' + (sig.voiced ? 'ok' : '') }, '人声',
    h('b', null, String(sig.voiced) + ' · RMS ' + Number(sig.last_rms || 0).toFixed(4))));
  box.appendChild(h('span', { class: 'kv ' + (sig.barge_in_candidate ? 'err' : '') }, '打断候选',
    h('b', null, String(sig.barge_in_candidate) + '（累计 ' + sig.barge_in_candidates + '）')));
  box.appendChild(h('span', { class: 'kv ' + (sig.assistant_speaking ? 'warn' : '') }, '双工模型输出',
    h('b', null, String(sig.assistant_speaking) + ' · ' + sig.output_text_chunks + ' 段')));
  box.appendChild(h('span', { class: 'kv' }, '画面',
    h('b', null, sig.frames_seen + ' 帧 / 变化 ' + sig.frame_changes + ' 次')));
  const threshold = Math.round(w.still_threshold_seconds || 420);
  box.appendChild(h('span', { class: 'kv ' + (Number(sig.still_seconds || 0) >= threshold ? 'warn' : '') }, '静止',
    h('b', null, Number(sig.still_seconds || 0).toFixed(1) + ' s / 阈值 ' + threshold + 's')));
  if (w.pending_check) {
    box.appendChild(h('span', { class: 'kv warn' }, '等待观察',
      h('b', null, (w.pending_check.checkpoint_title || '') + ' · 期望 ' + w.pending_check.expect +
        ' · 剩余 ' + w.pending_check.remaining_seconds + 's')));
  }
  if (w.last_eval_error) box.appendChild(h('span', { class: 'kv err' }, '最近错误', h('b', null, w.last_eval_error)));
}

function renderLiveTimeline() {
  const box = $('#pro-live-timeline'); if (!box) return;
  clear(box);
  const w = state.watcher;
  const timeline = (w && w.timeline) || [];
  if (!timeline.length) {
    box.appendChild(h('div', { class: 'dbg-muted' }, state.liveActive
      ? '等待实时双工感知事件（人声起始、画面更新 / 静止、秘书输出…）'
      : '开启实时双工后，这里显示来自真实输入 / 输出流的感知事件时间线。'));
    return;
  }
  timeline.slice(-40).forEach(frame => {
    const src = String(frame.source || '');
    box.appendChild(h('div', { class: 'pro-frame seen' },
      h('div', { class: 'pro-frame-head' },
        h('span', { class: 'pro-t' }, fmtT(frame.t_ms)),
        h('span', null, frame.clock || '—'),
        h('span', { class: 'pro-src s-' + src }, SOURCE_LABELS[src] || src),
        h('span', null, frame.kind || '')),
      h('div', { class: 'pro-frame-label' }, frame.label || '')));
  });
  box.scrollTop = box.scrollHeight;
}

function renderChecks(checks, soft = false) {
  const wrap = h('div', { class: 'pro-checks' });
  (checks || []).forEach(c => {
    const exp = c.expected !== undefined && c.expected !== null && c.expected !== '' ? String(c.expected) : '';
    const act = c.actual !== undefined && c.actual !== null && c.actual !== '' ? String(c.actual) : '';
    wrap.appendChild(h('div', { class: 'pro-check' + (soft ? ' soft' : '') },
      h('span', { class: c.ok ? 'ok' : 'no' }, soft ? (c.ok ? '·' : '△') : (c.ok ? '✓' : '✗')),
      h('span', null, c.label || c.name || ''),
      exp || act ? h('span', { class: 'pro-check-exp' }, '预期 ' + exp + ' · 实际 ' + act) : null,
      c.detail ? h('span', { class: 'pro-check-detail' }, '· ' + c.detail) : null));
  });
  return wrap;
}

function verdictOf(res) {
  if (res.passed === true) return ['pass', 'PASS'];
  if (res.passed === false) return ['fail', 'FAIL'];
  return ['busy', '自由判定'];
}

function renderResultCard(res) {
  const p = res.parsed || {};
  const m = res.model || {};
  const [vcls, vtext] = verdictOf(res);
  const sources = (res.image_sources || []).map(s => IMAGE_LABELS[s] || s).join(' + ');
  const card = h('div', { class: 'pro-result ' + (res.passed === true ? 'pass' : (res.passed === false ? 'fail' : '')) },
    h('div', { class: 'pro-result-head' },
      h('span', { class: 'pro-verdict ' + vcls }, vtext),
      (res.time_label || '') + ' · ' + (res.checkpoint_title || '实时侦测'),
      res.passed === null || res.passed === undefined ? null : h('span', { class: 'dbg-muted' }, 'score=' + res.score),
      res.observer ? h('span', { class: 'pro-cp-tag' }, '双工模型自身输出') : null,
      h('span', { class: 'pro-cp-tag' }, '触发：' + (TRIGGER_LABELS[res.trigger] || res.trigger || '—'))),
    h('div', { class: 'pro-result-meta' },
      res.run_id + ' · ' + (m.adapter || '—') + '/' + (m.model || '—') + ' · 人格 ' + res.persona_id +
      ' · ' + (res.transport || '—') + ' · 语音 ' + ((m.voice === 'duplex_output.audio') ? '双工 output.audio（同一音色）' : '—')),
    renderChecks(res.checks));
  if (res.advisories && res.advisories.length) {
    card.appendChild(h('div', { class: 'pro-advisory' },
      h('div', { class: 'pro-advisory-title' }, '参考项（话术 / 证据 / 脱敏 / 记忆要点，不计入 PASS/FAIL）'),
      renderChecks(res.advisories, true)));
  }
  if (p.utterance) {
    card.appendChild(h('div', { class: 'pro-utterance' },
      '双工模型本次话语（output.text；语音已由同一双工 output.audio 以自己的音色实时播放）：' + p.utterance));
  } else if (res.parsed) {
    card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '话语：'), '（空，双工模型保持安静 / 未开口）'));
  }
  if (res.parsed) {
    card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '模型判定：'),
      'detected=' + p.detected + ' · proactive=' + p.proactive + ' · behavior=' + p.behavior +
      ' · action=' + p.action + ' · confidence=' + p.confidence));
    if (p.evidence && p.evidence.length) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '感知证据：'), p.evidence.join(' ｜ ')));
    if (p.resolved_reference) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '指代消解：'), p.resolved_reference));
    if (p.plan_steps && p.plan_steps.length) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '执行步骤：'), p.plan_steps.join(' ｜ ')));
    if (p.memory_updates && p.memory_updates.length) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '记忆回写：'), p.memory_updates.join(' ｜ ')));
    if (p.reason) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '理由：'), p.reason));
  }
  if (res.parse_error) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '解析错误：'), res.parse_error));
  if (res.raw_output) card.appendChild(h('details', null, h('summary', null, '原始模型输出'), h('pre', null, res.raw_output)));
  if (res.transcript) card.appendChild(h('div', { class: 'pro-kvline' }, h('b', null, '随请求转写：'), res.transcript));
  return card;
}

function renderSummary() {
  const box = $('#pro-summary'); if (!box) return;
  clear(box);
  const w = state.watcher;
  const results = (w && w.results) || [];
  const judged = results.filter(r => r.passed === true || r.passed === false);
  const passed = judged.filter(r => r.passed === true).length;
  const lats = results.map(r => Number(r.latency_ms) || 0);
  const avg = lats.length ? (lats.reduce((a, b) => a + b, 0) / lats.length).toFixed(1) : '—';
  const sc = currentScenario();
  box.appendChild(h('span', { class: 'kv blue' }, '侦测场景', h('b', null, sc ? (sc.act_label + ' · ' + sc.title) : '自由侦测（不判分）')));
  box.appendChild(h('span', { class: 'kv ' + (judged.length && passed === judged.length ? 'ok' : '') }, '实时判定',
    h('b', null, results.length + ' 次 · 通过 ' + passed + ' / 判定 ' + judged.length)));
  box.appendChild(h('span', { class: 'kv' }, '平均延迟', h('b', null, avg + ' ms')));
  if (state.capabilities && state.capabilities.model) {
    box.appendChild(h('span', { class: 'kv' }, '被测模型', h('b', null,
      (state.capabilities.model.adapter || '—') + ' · ' + (state.capabilities.model.model || '—'))));
  }
}

function renderResults() {
  const box = $('#pro-results'); if (!box) return;
  clear(box);
  renderSummary();
  const w = state.watcher;
  const results = (w && w.results) || [];
  if (!results.length) {
    box.appendChild(h('div', { class: 'dbg-muted' }, '暂无实时判定。开启实时双工后，模型会在实时打断候选、画面静止观察点 / 阈值、自动间隔或点击「立即侦测当前画面」时判定当前行为。'));
    return;
  }
  [...results].reverse().forEach(res => box.appendChild(renderResultCard(res)));
}

function renderHistory() {
  const list = $('#pro-history'); const hint = $('#pro-history-hint');
  if (!list) return;
  clear(list);
  const stats = state.historyStats || null;
  if (hint) hint.textContent = stats
    ? ('累计 ' + stats.total + ' 次检测 · 通过 ' + stats.passed + ' · 平均分 ' + (stats.avg_score ?? '—') + ' · 平均延迟 ' + (stats.avg_latency_ms ?? '—') + ' ms')
    : '';
  if (!state.history.length) { list.appendChild(h('div', { class: 'dbg-muted' }, '暂无检测记录')); return; }
  state.history.forEach(row => {
    list.appendChild(h('div', { class: 'pro-history-item', onclick: () => showHistoryDetail(row.run_id) },
      h('span', { class: 'pro-badge ' + (row.passed ? 'pass' : 'fail') }, row.passed ? 'PASS' : (row.live ? '实时·未判' : 'FAIL')),
      row.live ? h('span', { class: 'pro-cp-tag' }, '双工实时') : null,
      h('span', { class: 'pro-h-title' }, (row.scenario_title || row.scenario_id) + ' · ' + (row.checkpoint_title || row.checkpoint_id)),
      h('span', { class: 'dbg-muted' }, fmtClock(row.created_at)),
      h('span', { class: 'dbg-muted' }, 'score=' + row.score + ' · ' + row.latency_ms + ' ms · ' + ((row.model && row.model.adapter) || '—'))));
  });
}

async function showHistoryDetail(runId) {
  const pre = $('#pro-history-detail'); if (!pre) return;
  if (state.historyOpen === runId) { state.historyOpen = ''; pre.classList.add('hidden'); return; }
  try {
    const data = await proApi('GET', '/api/chief/proactive/runs/' + encodeURIComponent(runId));
    state.historyOpen = runId;
    const run = data.run || data;
    pre.textContent = JSON.stringify({
      run_id: run.run_id, live: !!run.live, trigger: run.trigger, session_id: run.session_id,
      scenario_id: run.scenario_id, checkpoint_id: run.checkpoint_id,
      passed: run.passed, score: run.score, model: run.model, latency_ms: run.latency_ms,
      live_state: run.live_state || undefined, parsed: run.parsed, checks: run.checks,
      advisories: run.advisories, raw_output: run.raw_output,
      prompt_user: run.prompt && run.prompt.user,
    }, null, 2);
    pre.classList.remove('hidden');
  } catch (err) { proToast('读取检测记录失败：' + err.message, 'err'); }
}

async function refreshHistory() {
  const data = await proApi('GET', '/api/chief/proactive/runs?limit=30');
  state.history = data.runs || [];
  state.historyStats = data.stats || null;
  renderHistory();
}

/* ------------------------------------------------------ audio output / TTS */
function renderAudioToggle() {
  const btn = $('#pro-audio-toggle'); if (!btn) return;
  btn.textContent = state.audioOutput ? '🔊 播放双工语音：开' : '🔇 播放双工语音：关';
  btn.className = state.audioOutput ? 'dbg-primary' : '';
}

function b64ToFloat32(b64) {
  const bin = atob(b64); const len = bin.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i += 1) bytes[i] = bin.charCodeAt(i);
  const view = new DataView(bytes.buffer);
  const count = Math.floor(len / 4);
  const out = new Float32Array(count);
  for (let i = 0; i < count; i += 1) out[i] = view.getFloat32(i * 4, true);
  return out;
}

function ensureAudioCtx() {
  if (!state.audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    try { state.audioCtx = new Ctx(); } catch (_) { return null; }
  }
  if (state.audioCtx.state === 'suspended') state.audioCtx.resume().catch(() => {});
  return state.audioCtx;
}

function playPcm24k(b64) {
  const ctx = ensureAudioCtx(); if (!ctx) return false;
  let samples;
  try { samples = b64ToFloat32(b64); } catch (_) { return false; }
  if (!samples.length) return false;
  try {
    const buffer = ctx.createBuffer(1, samples.length, 24000);
    buffer.getChannelData(0).set(samples);
    const node = ctx.createBufferSource();
    node.buffer = buffer; node.connect(ctx.destination);
    const now = ctx.currentTime;
    state.playAt = Math.max(now + 0.05, state.playAt || 0);
    node.start(state.playAt);
    state.playAt += buffer.duration;
    return true;
  } catch (_) { return false; }
}

function stopAudioOutput() {
  try { if (state.audioCtx) { state.audioCtx.close().catch(() => {}); state.audioCtx = null; } } catch (_) {}
  state.playAt = 0;
}

async function pollDuplexAudio() {
  if (!state.liveActive || !state.sessionId || state.audioPolling) return;
  state.audioPolling = true;
  try {
    const data = await proApi('GET',
      `/api/chief/realtime/sessions/${encodeURIComponent(state.sessionId)}/events?after=${state.audioCursor}&limit=200`);
    const events = data.events || [];
    let played = 0;
    events.forEach(ev => {
      if (ev.type === 'output.audio' && ev.data && ev.data.audio) {
        state.audioEventsSeen += 1;
        if (state.audioOutput && playPcm24k(ev.data.audio)) played += 1;
      }
    });
    const latest = events.reduce((max, ev) => Math.max(max, Number(ev.seq) || 0), state.audioCursor);
    state.audioCursor = Math.max(latest, Number(data.latest_seq) || 0);
    if (played) renderLiveStats();
  } catch (_) { /* polling will retry */ }
  finally { state.audioPolling = false; }
}

/* ----------------------------------------------------- live duplex capture */
function grabVideoFrame(video, width, quality) {
  if (!video || !video.videoWidth || !video.videoHeight) return '';
  const w = Math.min(width || 640, video.videoWidth);
  const h = Math.max(1, Math.round(w * video.videoHeight / video.videoWidth));
  const canvas = grabVideoFrame._canvas || (grabVideoFrame._canvas = document.createElement('canvas'));
  canvas.width = w; canvas.height = h;
  try { canvas.getContext('2d').drawImage(video, 0, 0, w, h); } catch (_) { return ''; }
  try { return canvas.toDataURL('image/jpeg', quality || 0.65); } catch (_) { return ''; }
}

async function sendLiveInput(body) {
  if (!state.sessionId || !state.liveActive) return null;
  return proApi('POST', `/api/chief/realtime/sessions/${encodeURIComponent(state.sessionId)}/input/append`, body);
}

async function startMic() {
  if (state.mic) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error('浏览器不支持 getUserMedia（需要 localhost 或 HTTPS）');
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
  });
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx(); await ctx.resume().catch(() => {});
  const source = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(2048, 1, 1);
  const mic = {
    stream, ctx, source, proc, inRate: ctx.sampleRate, chunkSamples: 1600,
    carry: new Float32Array(0), pos: 0, pendingOut: [], queue: [], inFlight: false,
  };
  proc.onaudioprocess = (ev) => {
    if (state.mic !== mic) return;
    const block = ev.inputBuffer.getChannelData(0);
    const merged = new Float32Array(mic.carry.length + block.length);
    merged.set(mic.carry); merged.set(block, mic.carry.length);
    const ratio = mic.inRate / 16000;
    let pos = mic.pos;
    while (pos + 1 < merged.length) {
      const i = Math.floor(pos); const frac = pos - i;
      mic.pendingOut.push(merged[i] * (1 - frac) + merged[i + 1] * frac);
      pos += ratio;
      if (mic.pendingOut.length >= mic.chunkSamples) {
        const chunk = new Float32Array(mic.pendingOut.splice(0, mic.chunkSamples));
        mic.queue.push(float32ToB64(chunk));
        if (mic.queue.length > 12) mic.queue.shift();
      }
    }
    const consumed = Math.min(Math.floor(pos), merged.length);
    mic.carry = merged.slice(consumed);
    mic.pos = pos - consumed;
    flushMicQueue(mic);
  };
  source.connect(proc); proc.connect(ctx.destination);
  state.mic = mic;
  renderLiveStats();
}

function flushMicQueue(mic) {
  if (!mic || mic.inFlight || state.mic !== mic) return;
  if (!mic.queue.length || !state.sessionId || !state.liveActive) return;
  const b64 = mic.queue.shift();
  mic.inFlight = true;
  sendLiveInput({ audio: b64, sample_rate: 16000, channels: 1, dtype: 'float32' })
    .then((res) => {
      if (res && res.audio_accepted) {
        state.stats.chunks += 1; state.stats.audioBytes += b64Bytes(b64);
        renderLiveStats();
      }
    })
    .catch(() => {})
    .finally(() => { mic.inFlight = false; if (state.mic === mic) flushMicQueue(mic); });
}

function stopMic() {
  const mic = state.mic; if (!mic) return;
  state.mic = null;
  try { mic.proc.disconnect(); } catch (_) {}
  try { mic.source.disconnect(); } catch (_) {}
  try { mic.stream.getTracks().forEach(t => t.stop()); } catch (_) {}
  try { mic.ctx.close().catch(() => {}); } catch (_) {}
  renderLiveStats();
}

async function startCamera() {
  if (state.cameraStream) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error('浏览器不支持摄像头采集（需要 localhost 或 HTTPS）');
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    video: { width: { ideal: 640 }, height: { ideal: 480 } }, audio: false,
  });
  state.cameraStream = stream;
  const video = $('#pro-live-camera');
  if (video) { video.srcObject = stream; video.classList.remove('hidden'); await video.play().catch(() => {}); }
  const track = stream.getVideoTracks()[0];
  if (track) track.addEventListener('ended', () => { stopCamera(); });
  updateCaptureButtons();
  renderLiveStats();
}

function stopCamera() {
  if (state.cameraStream) state.cameraStream.getTracks().forEach(t => t.stop());
  state.cameraStream = null;
  const video = $('#pro-live-camera');
  if (video) { video.srcObject = null; video.classList.add('hidden'); }
  updateCaptureButtons();
  renderLiveStats();
}

async function startScreen() {
  if (state.screenStream) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
    throw new Error('浏览器不支持屏幕共享（需要 localhost 或 HTTPS）');
  }
  const stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
  state.screenStream = stream;
  const video = $('#pro-live-screen-src');
  if (video) { video.srcObject = stream; video.classList.remove('hidden'); await video.play().catch(() => {}); }
  const tick = () => {
    const url = grabVideoFrame(video, 960, 0.65);
    const img = $('#pro-live-screen-img');
    if (url && img) { img.src = url; img.classList.remove('hidden'); }
  };
  tick();
  if (state.screenPreviewTimer) clearInterval(state.screenPreviewTimer);
  state.screenPreviewTimer = setInterval(tick, 1000);
  const track = stream.getVideoTracks()[0];
  if (track) track.addEventListener('ended', () => stopScreen());
  updateCaptureButtons();
  renderLiveStats();
  proToast('屏幕共享已开启：video 模式优先发送屏幕帧', 'ok');
}

function stopScreen() {
  if (state.screenPreviewTimer) { clearInterval(state.screenPreviewTimer); state.screenPreviewTimer = 0; }
  if (state.screenStream) state.screenStream.getTracks().forEach(t => t.stop());
  state.screenStream = null;
  const video = $('#pro-live-screen-src'); if (video) { video.srcObject = null; video.classList.add('hidden'); }
  const img = $('#pro-live-screen-img'); if (img) img.classList.add('hidden');
  updateCaptureButtons();
  renderLiveStats();
}

function pickVideoSource() {
  const mode = ($('#pro-live-mode') && $('#pro-live-mode').value) || 'video';
  if (mode !== 'video') return null;
  const screenVideo = $('#pro-live-screen-src');
  if (state.screenStream && screenVideo && screenVideo.videoWidth) return { video: screenVideo, source: 'screen', width: 960 };
  const cam = $('#pro-live-camera');
  if (state.cameraStream && cam && cam.videoWidth) return { video: cam, source: 'camera', width: 640 };
  return null;
}

async function pumpLiveFrame() {
  if (!state.liveActive || state.frameInFlight) return;
  const picked = pickVideoSource(); if (!picked) return;
  const dataUrl = grabVideoFrame(picked.video, picked.width, 0.65);
  if (!dataUrl) return;
  const b64 = dataUrl.slice(dataUrl.indexOf(',') + 1);
  state.frameInFlight = true;
  try {
    const res = await sendLiveInput({ video_frames: [b64] });
    if (res && res.video_accepted) {
      state.stats.frames += 1; state.stats.frameBytes += b64Bytes(b64); state.stats.lastFrameSource = picked.source;
      renderLiveStats();
    }
  } catch (err) {
    proToast('视频帧发送失败：' + (err.message || err), 'err');
  } finally {
    state.frameInFlight = false;
  }
}

function startFrameSender() {
  if (state.frameTimer) clearInterval(state.frameTimer);
  state.frameTimer = setInterval(pumpLiveFrame, 1000);
}

/* ---------------------------------------------------- live duplex lifecycle */
function setControls() {
  const startBtn = $('#pro-live-start'), stopBtn = $('#pro-live-stop'), evalBtn = $('#pro-live-eval');
  const modeSel = $('#pro-live-mode'), personaSel = $('#pro-persona'), scenarioSel = $('#pro-scenario-select');
  if (startBtn) startBtn.disabled = state.liveActive || state.starting;
  if (stopBtn) stopBtn.disabled = !state.liveActive;
  if (evalBtn) evalBtn.disabled = !state.liveActive || state.starting;
  if (modeSel) modeSel.disabled = state.liveActive || state.starting;
  if (personaSel) personaSel.disabled = state.liveActive || state.starting;
  /* the proactive system prompt is fixed when the duplex session is created */
  if (scenarioSel) scenarioSel.disabled = state.liveActive || state.starting;
}

function updateCaptureButtons() {
  const camBtn = $('#pro-live-cam'), screenBtn = $('#pro-live-screen-btn');
  if (camBtn) camBtn.textContent = state.cameraStream ? '关闭摄像头预览' : '打开摄像头预览';
  if (screenBtn) screenBtn.textContent = state.screenStream ? '停止屏幕共享' : '共享屏幕（video 模式优先发送屏幕帧）';
}

function watcherOptions() {
  return {
    scenario_id: ($('#pro-scenario-select') && $('#pro-scenario-select').value) || '',
    persona_id: state.personaId,
    auto: !!($('#pro-live-auto') && $('#pro-live-auto').checked),
    still_threshold_seconds: clamp(Number(($('#pro-live-still') && $('#pro-live-still').value) || 420), 1, 3600),
    wait_timeout_seconds: clamp(Number(($('#pro-live-wait') && $('#pro-live-wait').value) || 12), 1, 60),
    quiet_window_seconds: clamp(Number(($('#pro-live-quiet') && $('#pro-live-quiet').value) || 6), 1, 60),
  };
}

async function applyWatcherOptions() {
  if (!state.liveActive || !state.sessionId) return;
  try {
    const data = await proApi('POST', `/api/chief/proactive/live/${encodeURIComponent(state.sessionId)}/start`, watcherOptions());
    if (data && data.watcher) state.watcher = data.watcher;
    renderLive();
  } catch (err) {
    proToast('更新侦测参数失败：' + (err.message || err), 'err');
  }
}

async function startLive() {
  if (state.liveActive || state.starting) return;
  state.starting = true;
  setStatePill('starting', 'warn');
  renderPills();
  setControls();
  let sid = '';
  try {
    const mode = ($('#pro-live-mode') && $('#pro-live-mode').value) || 'video';
    const options = watcherOptions();
    await startMic();
    if (mode === 'video' && !state.cameraStream) {
      try { await startCamera(); } catch (err) { proToast('摄像头未开启：' + (err.message || err) + '（可改用屏幕共享，或纯音频模式）', 'err'); }
    }
    const created = await proApi('POST', '/api/chief/realtime/sessions', {
      mode, persona_id: state.personaId,
      inputs: { audio: true, video: mode === 'video' },
      config: { generate_audio: true, tts_enabled: true, max_slice_nums: 1, force_listen: false },
      duration_seconds: mode === 'video' ? 300 : 600, auto_continue: true,
      proactive: {
        enabled: true, scenario_id: options.scenario_id,
        still_threshold_seconds: options.still_threshold_seconds,
      },
    });
    sid = created.session.id;
    state.sessionId = sid;
    state.session = created.session;
    state.liveActive = true;
    state.stats = { chunks: 0, audioBytes: 0, frames: 0, frameBytes: 0, lastFrameSource: '' };
    state.audioCursor = 0; state.audioEventsSeen = 0;
    if (state.audioOutput) ensureAudioCtx();
    const started = await proApi('POST', `/api/chief/proactive/live/${encodeURIComponent(sid)}/start`, options);
    state.watcher = started.watcher || null;
    if (mode === 'video') startFrameSender();
    startPolling();
    setHint('实时双工已开启：session=' + sid + '（' + mode + '）。双工模型已加载主动行为规则，会自己看画面 / 听声音并决定是否开口（同一音色）；按演绎步骤表现，做完后点「✅ 我已完成该动作（开始判定）」。');
    proToast('实时双工已开启：双工模型自身侦测 + 播放同一路语音', 'ok');
  } catch (err) {
    proToast('开启实时双工失败：' + (err.message || err), 'err');
    setHint('开启失败：' + (err.message || err) + '（提示：当前模型 provider 需支持 Chief 双工——mock 或 minicpm_realtime；hackson / N1X 配置下 Chief 双工不可用）');
    if (sid) {
      try { await proApi('POST', `/api/chief/realtime/sessions/${encodeURIComponent(sid)}/close`, { reason: 'proactive_lab_abort' }); } catch (_) {}
    }
    stopMic(); stopCamera(); stopScreen();
    state.sessionId = ''; state.session = null; state.watcher = null; state.liveActive = false;
  } finally {
    state.starting = false;
    setStatePill(state.liveActive ? 'live' : 'idle', state.liveActive ? 'ok' : '');
    renderAll();
    renderPills();
    setControls();
  }
}

async function stopLive(silent) {
  const sid = state.sessionId;
  state.liveActive = false;
  if (state.frameTimer) { clearInterval(state.frameTimer); state.frameTimer = 0; }
  if (state.pollTimer) { clearInterval(state.pollTimer); state.pollTimer = 0; }
  if (state.audioTimer) { clearInterval(state.audioTimer); state.audioTimer = 0; }
  stopAudioOutput();
  stopMic(); stopCamera(); stopScreen();
  if (sid) {
    try { await proApi('POST', `/api/chief/proactive/live/${encodeURIComponent(sid)}/stop`, {}); } catch (_) {}
    try { await proApi('POST', `/api/chief/realtime/sessions/${encodeURIComponent(sid)}/close`, { reason: 'proactive_lab_stop' }); } catch (_) {}
  }
  state.sessionId = ''; state.session = null; state.watcher = null;
  setStatePill('idle', '');
  setHint('已结束实时双工会话与采集。可重新点击「▶ 开启实时双工并侦测」。');
  renderAll();
  renderPills();
  setControls();
  if (!silent) proToast('实时双工会话已结束', '');
  refreshHistory().catch(() => {});
}

async function evalNow() {
  if (!state.sessionId || !state.liveActive) { proToast('请先开启实时双工', ''); return; }
  if (state.audioOutput) ensureAudioCtx();
  const btn = $('#pro-live-eval'); if (btn) btn.disabled = true;
  try {
    const data = await proApi('POST', `/api/chief/proactive/live/${encodeURIComponent(state.sessionId)}/cue`, {
      scenario_id: state.scenarioId || '',
    });
    const pending = data.pending || (data.watcher && data.watcher.pending_check) || null;
    proToast(pending
      ? ('已开始观察：' + (pending.checkpoint_title || '') + ' · 期望 ' + pending.expect + ' · 剩余 ' + pending.remaining_seconds + 's')
      : '已记录当前观察状态', '');
    pollLive();
    refreshHistory().catch(() => {});
  } catch (err) {
    proToast('开始判定失败：' + (err.message || err), 'err');
  } finally {
    if (btn) btn.disabled = !state.liveActive;
  }
}

async function pollLive() {
  if (!state.sessionId) return;
  try {
    const data = await proApi('GET', `/api/chief/proactive/live/${encodeURIComponent(state.sessionId)}`);
    if (!state.sessionId) return;
    state.watcher = data.watcher || null;
    state.session = data.session || null;
    renderLive();
    const status = data.session && data.session.status;
    if (status && !['active', 'reconnecting'].includes(status)) {
      proToast('实时双工会话已结束（' + status + '）', '');
      stopLive(true);
    }
  } catch (_) { /* keep the previous snapshot while polling */ }
}

function startPolling() {
  if (state.pollTimer) clearInterval(state.pollTimer);
  if (state.audioTimer) clearInterval(state.audioTimer);
  pollLive();
  pollDuplexAudio();
  state.pollTimer = setInterval(pollLive, 1000);
  state.audioTimer = setInterval(pollDuplexAudio, 300);
}

function renderLive() {
  renderLiveStats();
  renderLiveState();
  renderCue();
  renderLiveTimeline();
  renderResults();
  renderPills();
}

function renderAll() {
  renderPills();
  renderAudioToggle();
  renderBrief();
  renderCue();
  renderLiveStats();
  renderLiveState();
  renderLiveTimeline();
  renderResults();
}

function onScenarioChange() {
  const sel = $('#pro-scenario-select'); if (!sel) return;
  const prev = state.scenarioId;
  state.scenarioId = sel.value || '';
  const still = $('#pro-live-still');
  if (state.scenarioId === 'act3_screen_stall' && still) still.value = '420';
  if (prev !== state.scenarioId) {
    if (state.watcher) { state.watcher.results = []; state.watcher.timeline = []; }
    renderBrief(); renderCue(); renderResults(); renderLiveTimeline(); renderLiveState();
  }
  if (state.liveActive) applyWatcherOptions();
}

function bindEvents() {
  const startBtn = $('#pro-live-start');
  if (startBtn) startBtn.addEventListener('click', () => {
    if (state.audioOutput) ensureAudioCtx();
    startLive();
  });
  const stopBtn = $('#pro-live-stop'); if (stopBtn) stopBtn.addEventListener('click', () => stopLive(false));
  const evalBtn = $('#pro-live-eval'); if (evalBtn) evalBtn.addEventListener('click', evalNow);
  const audioBtn = $('#pro-audio-toggle');
  if (audioBtn) audioBtn.addEventListener('click', () => {
    state.audioOutput = !state.audioOutput;
    if (state.audioOutput) {
      ensureAudioCtx();
      proToast('🔊 双工语音播放已开启（与双工模型同一音色）', 'ok');
    } else {
      stopAudioOutput();
      proToast('🔇 双工语音已静音（文字话语仍显示在结果卡里）', '');
    }
    renderAudioToggle();
    renderLiveStats();
  });
  const camBtn = $('#pro-live-cam');
  if (camBtn) camBtn.addEventListener('click', () => {
    if (state.cameraStream) stopCamera();
    else startCamera().catch(err => proToast('打开摄像头失败：' + (err.message || err), 'err'));
  });
  const screenBtn = $('#pro-live-screen-btn');
  if (screenBtn) screenBtn.addEventListener('click', () => {
    if (state.screenStream) stopScreen();
    else startScreen().catch(err => proToast('屏幕共享失败：' + (err.message || err), 'err'));
  });
  const persona = $('#pro-persona');
  if (persona) persona.addEventListener('change', () => { state.personaId = persona.value; });
  const scenario = $('#pro-scenario-select');
  if (scenario) scenario.addEventListener('change', onScenarioChange);
  ['#pro-live-auto', '#pro-live-wait', '#pro-live-quiet', '#pro-live-still'].forEach(sel => {
    const el = $(sel);
    if (el) el.addEventListener('change', () => { if (state.liveActive) applyWatcherOptions(); });
  });
  const histBtn = $('#pro-history-refresh');
  if (histBtn) histBtn.addEventListener('click', () => refreshHistory().catch(err => proToast('刷新记录失败：' + err.message, 'err')));
  window.addEventListener('beforeunload', () => {
    const sid = state.sessionId;
    stopAudioOutput();
    stopMic(); stopCamera(); stopScreen();
    if (sid) {
      try {
        fetch(`/api/chief/realtime/sessions/${encodeURIComponent(sid)}/close`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ reason: 'page_unload' }), keepalive: true,
        }).catch(() => {});
      } catch (_) { /* ignore */ }
    }
  });
}

async function init() {
  if (state.inited) return;
  if (state.initPromise) return state.initPromise;
  state.initPromise = (async () => {
    bindEvents();
    const [cap, scData, personaData] = await Promise.all([
      proApi('GET', '/api/chief/proactive/capabilities'),
      proApi('GET', '/api/chief/proactive/scenarios'),
      proApi('GET', '/api/chief/personas').catch(() => ({ personas: [] })),
    ]);
    state.capabilities = cap;
    state.scenarios = scData.scenarios || [];
    state.behaviors = scData.behaviors || [];
    state.personas = personaData.personas || [];
    state.personaId = personaData.active_persona_id || (state.personas[0] && state.personas[0].id) || '';
    renderPersonaOptions();
    renderScenarioSelect();
    updateCaptureButtons();
    setControls();
    renderAll();
    state.inited = true;
  })().catch(err => {
    state.initPromise = null;
    proToast('加载主动侦测台失败：' + err.message, 'err');
    throw err;
  });
  return state.initPromise;
}

async function activate() {
  await init();
  const sel = $('#pro-persona');
  if (sel && sel.value) state.personaId = sel.value;
  updateCaptureButtons();
  setControls();
  renderAll();
  refreshHistory().catch(() => {});
  if (state.liveActive && !state.pollTimer) startPolling();
}

window.ChiefProactive = { init, activate };

})();

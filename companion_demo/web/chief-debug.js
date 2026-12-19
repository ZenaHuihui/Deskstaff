/* 幕僚后台调试台模块（内嵌于 /chief 同一页面的「后台调试台」页签；开发者内部使用） */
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
function fmtTime(ts) { if (!ts) return '—'; const d = new Date(ts); return isNaN(d.getTime()) ? String(ts) : d.toLocaleTimeString('zh-CN', { hour12: false }) + '.' + String(d.getMilliseconds()).padStart(3, '0'); }
function fmtBytes(n) { n = Number(n) || 0; if (n < 1024) return n + 'B'; if (n < 1024 * 1024) return (n / 1024).toFixed(1) + 'KB'; return (n / 1048576).toFixed(2) + 'MB'; }
function b64Bytes(b64) { if (!b64) return 0; const s = String(b64); const pad = s.endsWith('==') ? 2 : (s.endsWith('=') ? 1 : 0); return Math.max(0, Math.floor(s.length * 3 / 4) - pad); }
function bytesToB64(bytes) { let binary = ''; const chunk = 0x8000; for (let i = 0; i < bytes.length; i += chunk) binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk)); return btoa(binary); }
function float32ToB64(f32) { const buf = new ArrayBuffer(f32.length * 4); const view = new DataView(buf); for (let i = 0; i < f32.length; i += 1) view.setFloat32(i * 4, f32[i], true); return bytesToB64(new Uint8Array(buf)); }
function pcmToneBase64(sampleCount = 1600, freq = 440) { const f = new Float32Array(sampleCount); for (let i = 0; i < sampleCount; i += 1) f[i] = 0.02 * Math.sin(2 * Math.PI * freq * i / 16000); return float32ToB64(f); }

function dbgToast(message, kind = '') {
  const el = $('#dbg-toast'); if (!el) return;
  el.textContent = message; el.className = 'dbg-toast ' + kind;
  clearTimeout(dbgToast._t); dbgToast._t = setTimeout(() => { el.className = 'dbg-toast hidden'; }, 4200);
}

const state = {
  status: null, personas: [], sessions: [], current: null,
  events: [], transcript: '', sessionES: null, globalES: null,
  globalEvents: [], eventPaused: false, globalPaused: false,
  inputStats: { audioChunks: 0, audioBytes: 0, videoFrames: 0, videoBytes: 0, droppedAudio: 0, droppedVideo: 0, errors: 0 },
  inputLog: [], httpLog: [],
  capture: { mic: null, camera: null, screen: null, synthAudioTimer: null, synthVideoTimer: null, synthAudioBusy: false, synthVideoBusy: false },
  snapshotTimer: null, sseOpen: false,
  presets: [
    { name: 'GET /api/chief/health', method: 'GET', path: '/api/chief/health', body: '' },
    { name: 'GET /api/chief/system/status', method: 'GET', path: '/api/chief/system/status', body: '' },
    { name: 'GET /api/chief/bootstrap', method: 'GET', path: '/api/chief/bootstrap', body: '' },
    { name: 'GET /api/chief/realtime/capabilities', method: 'GET', path: '/api/chief/realtime/capabilities', body: '' },
    { name: 'GET /api/chief/realtime/sessions', method: 'GET', path: '/api/chief/realtime/sessions', body: '' },
    { name: 'GET 当前会话快照', method: 'GET', path: '/api/chief/realtime/sessions/{{session_id}}', body: '' },
    { name: 'GET 当前会话 events?after=0', method: 'GET', path: '/api/chief/realtime/sessions/{{session_id}}/events?after=0&limit=200', body: '' },
    { name: 'PATCH 当前会话 inputs', method: 'PATCH', path: '/api/chief/realtime/sessions/{{session_id}}/inputs', body: '{"audio": true, "video": false, "force_listen": false, "max_slice_nums": 1}' },
    { name: 'POST 当前会话 input/append (小段静音示例；后端按 1s 窗口合并)', method: 'POST', path: '/api/chief/realtime/sessions/{{session_id}}/input/append', body: '{"audio": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==", "sample_rate": 16000, "channels": 1, "dtype": "float32"}' },
    { name: 'POST 当前会话 close', method: 'POST', path: '/api/chief/realtime/sessions/{{session_id}}/close', body: '{"reason": "debug_close"}' },
    { name: 'GET /api/chief/personas', method: 'GET', path: '/api/chief/personas', body: '' },
    { name: 'GET /api/chief/personas/schema', method: 'GET', path: '/api/chief/personas/schema', body: '' },
    { name: 'POST /api/chief/memory/search', method: 'POST', path: '/api/chief/memory/search', body: '{"query": "汇报偏好", "top_k": 3}' },
    { name: 'GET /api/chief/audit', method: 'GET', path: '/api/chief/audit', body: '' },
    { name: 'POST /demo-a2a SendMessage', method: 'POST', path: '/demo-a2a', body: '{"jsonrpc":"2.0","id":"dbg-1","method":"SendMessage","params":{"message":{"messageId":"dbg-msg-1","contextId":"dbg-ctx-1","role":"ROLE_USER","parts":[{"text":"调试查询：竞品公开资料"}]},"configuration":{"returnImmediately":true}}}' },
  ],
};

async function dbgApi(method, path, body) {
  const t0 = performance.now();
  const opts = { method, headers: {} };
  if (body !== undefined && method !== 'GET' && method !== 'HEAD') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res, text;
  try { res = await fetch(path, opts); text = await res.text(); }
  catch (err) {
    state.httpLog.push({ ts: Date.now(), method, path, status: 0, ms: Math.round(performance.now() - t0), error: String(err) });
    throw new Error('网络错误：' + err.message);
  }
  let data = text;
  try { data = text ? JSON.parse(text) : {}; } catch (_) { /* keep text */ }
  state.httpLog.push({ ts: Date.now(), method, path, status: res.status, ms: Math.round(performance.now() - t0) });
  if (!res.ok) {
    const msg = (data && data.error && data.error.message) || (typeof data === 'string' ? data : '') || ('HTTP ' + res.status);
    const error = new Error(msg); error.status = res.status; error.data = data; throw error;
  }
  return data;
}

/* ---------------------------------------------------------------- logging */
function logInput(message, kind = '') {
  const stamp = new Date().toLocaleTimeString('zh-CN', { hour12: false });
  state.inputLog.push('[' + stamp + '] ' + (kind ? '<' + kind + '> ' : '') + message);
  if (state.inputLog.length > 160) state.inputLog = state.inputLog.slice(-160);
  const el = $('#dbg-input-log'); if (el) { el.textContent = state.inputLog.join('\n'); el.scrollTop = el.scrollHeight; }
}

function setPill(sel, text, cls) { const el = $(sel); if (!el) return; el.textContent = text; el.className = 'dbg-pill ' + (cls || ''); }

function renderTop() {
  const st = state.status; if (!st) return;
  const rt = st.model && st.model.realtime ? st.model.realtime : {};
  const modelOk = st.model.provider === 'mock' || rt.api_key_configured !== false;
  setPill('#dbg-pill-model', 'model=' + (rt.adapter || st.model.provider) + ' · ' + (st.model.provider === 'mock' ? 'mock' : (rt.api_key_configured ? 'key✓' : 'key✗')), modelOk ? 'ok' : 'warn');
  const cap = state.capabilities || st.realtime || {};
  setPill('#dbg-pill-duplex', 'duplex=' + (cap.transport || '—') + ' [' + ((cap.modes || []).join('/')) + ']', cap.supported === false ? 'err' : (cap.transport === 'mock_duplex' ? 'warn' : 'ok'));
  setPill('#dbg-pill-version', 'v' + (st.version || '0.3.0') + ' · ' + (st.persona && st.persona.protocol || 'chief.persona/v1'), '');
}

function renderPersonaOptions() {
  const sel = $('#dbg-persona'); if (!sel) return;
  const prev = sel.value; clear(sel);
  state.personas.forEach(p => sel.appendChild(h('option', { value: p.id }, p.id + ' · ' + p.name + ' · ' + p.archetype + (p.custom ? ' · custom' : ''))));
  const active = state.status && state.status.persona ? state.status.persona.active_id : '';
  if (prev && state.personas.some(p => p.id === prev)) sel.value = prev;
  else if (active && state.personas.some(p => p.id === active)) sel.value = active;
}

function syncModeFields() {
  const mode = $('#dbg-mode').value;
  const video = $('#dbg-video-in'), dur = $('#dbg-duration');
  if (mode === 'audio') { video.checked = false; video.disabled = true; dur.max = '600'; if (Number(dur.value) > 600) dur.value = 600; }
  else { video.disabled = false; video.checked = true; dur.max = '300'; if (Number(dur.value) > 300) dur.value = 300; }
}

function renderSessionList() {
  const box = $('#dbg-session-list'); if (!box) return;
  clear(box);
  if (!state.sessions.length) { box.appendChild(h('div', { class: 'dbg-muted' }, '暂无会话')); return; }
  state.sessions.forEach(s => {
    box.appendChild(h('div', { class: 'dbg-session-item' + (state.current && state.current.id === s.id ? ' active' : ''), onclick: () => selectSession(s.id) },
      h('span', null, s.id + ' · ' + s.mode + ' · ' + (s.transport || '') + (s.mock ? ' · mock' : '')),
      h('span', { class: s.status === 'active' ? 'dbg-pill ok' : (s.status === 'error' ? 'dbg-pill err' : 'dbg-pill') }, s.status)));
  });
}

function updateSessionControls() {
  const c = state.current;
  const live = !!c && (c.status === 'active' || c.status === 'reconnecting');
  const audioEl = $('#dbg-live-audio'), videoEl = $('#dbg-live-video'), forceEl = $('#dbg-live-force'), sliceEl = $('#dbg-live-slices');
  if (audioEl) audioEl.checked = !!(c && c.inputs && c.inputs.audio);
  if (videoEl) { videoEl.checked = !!(c && c.inputs && c.inputs.video); videoEl.disabled = !c || c.mode === 'audio'; }
  if (forceEl) forceEl.checked = !!(c && c.inputs && c.inputs.force_listen);
  if (sliceEl && document.activeElement !== sliceEl) sliceEl.value = (c && c.config && c.config.max_slice_nums) || 1;
  ['#dbg-patch-inputs', '#dbg-close-session', '#dbg-refresh-session', '#dbg-poll-events'].forEach(sel => { const el = $(sel); if (el) el.disabled = !c; });
  const closeBtn = $('#dbg-close-session'); if (closeBtn) closeBtn.disabled = !live;
  const patchBtn = $('#dbg-patch-inputs'); if (patchBtn) patchBtn.disabled = !live;
  renderCaptureButtons();
}

function renderCaptureButtons() {
  const mic = state.capture.mic, cam = state.capture.camera, screen = state.capture.screen;
  const set = (id, disabled, text) => { const b = $(id); if (!b) return; b.disabled = disabled; if (text !== undefined) b.textContent = text; };
  const hasActive = !!state.current && (state.current.status === 'active' || state.current.status === 'reconnecting');
  set('#dbg-mic-start', !!mic || !hasActive); set('#dbg-mic-stop', !mic);
  set('#dbg-cam-start', !!cam || !hasActive); set('#dbg-cam-stop', !cam);
  set('#dbg-screen-start', !!screen || !hasActive); set('#dbg-screen-stop', !screen);
  set('#dbg-synth-audio-toggle', !hasActive, state.capture.synthAudioTimer ? '停止模拟音频流' : '开始模拟音频流');
  set('#dbg-synth-video-toggle', !hasActive, state.capture.synthVideoTimer ? '停止模拟视频流' : '开始模拟视频流');
  set('#dbg-send-one', !hasActive);
  set('#dbg-send-manual-audio', !hasActive); set('#dbg-send-files', !hasActive);
}

function renderActiveBrief() {
  const box = $('#dbg-active-brief'); if (!box) return;
  clear(box);
  const c = state.current;
  if (!c) { box.appendChild(h('span', { class: 'dbg-muted' }, '未选择会话：先在左侧创建或选择会话')); return; }
  const items = [
    ['session', c.id, 'blue'], ['mode', c.mode, ''], ['status', c.status, c.status === 'active' ? 'ok' : (c.status === 'error' ? 'err' : 'warn')],
    ['inputs.audio', c.inputs && c.inputs.audio, c.inputs && c.inputs.audio ? 'ok' : ''], ['inputs.video', c.inputs && c.inputs.video, c.inputs && c.inputs.video ? 'ok' : ''],
    ['force_listen', c.inputs && c.inputs.force_listen, ''], ['mock', !!c.mock, c.mock ? 'warn' : ''],
  ];
  items.forEach(([k, v, cls]) => box.appendChild(h('span', { class: 'kv ' + cls }, k, h('b', null, String(v)))));
}

function renderSessionKv() {
  const box = $('#dbg-session-kv'); if (!box) return;
  clear(box);
  const c = state.current;
  if (!c) { box.appendChild(h('span', { class: 'dbg-muted' }, '无当前会话')); return; }
  const s = c.stats || {}; const p = c.pending || {};
  const rows = [
    ['id', c.id, 'blue'], ['status', c.status, c.status === 'active' ? 'ok' : (c.status === 'error' ? 'err' : 'warn')],
    ['mode', c.mode, ''], ['persona', c.persona_id, ''], ['transport', c.transport, c.mock ? 'warn' : ''],
    ['remote_session_id', c.remote_session_id || '—', ''], ['backend_mode', c.backend_mode || '—', ''],
    ['latest_seq', c.latest_seq != null ? c.latest_seq : state.events.length, ''],
    ['pending', 'audio=' + fmtBytes(p.audio_bytes || 0) + ' frames=' + (p.video_frames || 0), ''],
    ['inputs', JSON.stringify(c.inputs || {}), ''],
    ['config', JSON.stringify(c.config || {}), ''],
    ['audio_in', (s.audio_chunks_in || 0) + '块/' + fmtBytes(s.audio_bytes_in || 0), 'blue'],
    ['video_in', (s.video_frames_in || 0) + '帧', 'blue'],
    ['appends_sent', s.appends_sent || 0, ''],
    ['forwarded', 'audio=' + fmtBytes(s.audio_bytes_forwarded || 0) + ' video=' + (s.video_frames_forwarded || 0) + '帧', ''],
    ['dropped', 'audio=' + (s.audio_chunks_dropped || 0) + ' video=' + (s.video_frames_dropped || 0), (s.audio_chunks_dropped || s.video_frames_dropped) ? 'warn' : ''],
    ['output', 'text=' + (s.output_text_chunks || 0) + '块/' + (s.output_text_chars || 0) + '字 audio=' + (s.output_audio_chunks || 0) + '块/' + fmtBytes(s.output_audio_bytes || 0) + ' listen=' + (s.output_listen_events || 0), 'ok'],
  ];
  if (c.error) rows.push(['error', c.error, 'err']);
  if (c.close_reason) rows.push(['close_reason', c.close_reason, 'warn']);
  rows.forEach(([k, v, cls]) => box.appendChild(h('span', { class: 'kv ' + (cls || '') }, k, h('b', null, String(v)))));
}

function updateInputStats() {
  const box = $('#dbg-input-stats'); if (!box) return;
  clear(box);
  const st = state.inputStats;
  const items = [
    ['audio_chunks', st.audioChunks, 'blue'], ['audio_bytes', fmtBytes(st.audioBytes), 'blue'],
    ['video_frames', st.videoFrames, 'blue'], ['video_bytes', fmtBytes(st.videoBytes), 'blue'],
    ['dropped_audio', st.droppedAudio, st.droppedAudio ? 'warn' : ''], ['dropped_video', st.droppedVideo, st.droppedVideo ? 'warn' : ''],
    ['errors', st.errors, st.errors ? 'err' : ''],
    ['mic', state.capture.mic ? ('on ' + state.capture.mic.inRate + 'Hz→16k rms=' + (state.capture.mic.rms || 0).toFixed(3)) : 'off', state.capture.mic ? 'ok' : ''],
    ['camera', state.capture.camera ? 'on' : 'off', state.capture.camera ? 'ok' : ''],
    ['screen', state.capture.screen ? 'on' : 'off', state.capture.screen ? 'ok' : ''],
    ['synth', (state.capture.synthAudioTimer ? 'audio ' : '') + (state.capture.synthVideoTimer ? 'video' : ''), (state.capture.synthAudioTimer || state.capture.synthVideoTimer) ? 'ok' : ''],
  ];
  items.forEach(([k, v, cls]) => box.appendChild(h('span', { class: 'kv ' + (cls || '') }, k, h('b', null, String(v)))));
}

function renderTranscript() {
  const el = $('#dbg-transcript'); if (!el) return;
  el.textContent = state.transcript || '（暂无 output.text）';
  el.scrollTop = el.scrollHeight;
}

function summarizeEvent(ev) {
  const d = ev.data || {};
  if (ev.type === 'output.text') return JSON.stringify(d.text || '').slice(0, 160);
  if (ev.type === 'output.audio') return 'bytes=' + d.bytes + ' sr=' + d.sample_rate + ' dtype=' + d.dtype + ' b64len=' + String(d.audio || '').length + ' mock=' + d.mock;
  if (ev.type === 'output.listen') return 'metrics=' + JSON.stringify(d.metrics || {}) + ' mock=' + d.mock;
  if (ev.type === 'input.sent') return 'audio=' + d.audio_bytes + 'B video=' + d.video_frames + '帧 force=' + d.force_listen + ' slices=' + d.max_slice_nums;
  if (ev.type === 'inputs.updated') return JSON.stringify(d.inputs || {});
  if (ev.type === 'session.created') return 'remote=' + (d.remote_session_id || '') + ' backend=' + (d.backend_mode || '') + ' mock=' + d.mock;
  if (ev.type === 'closed' || ev.type === 'error') return (d.reason || '') + ' ' + (d.error || '');
  if (ev.type === 'queue') return JSON.stringify(d);
  return JSON.stringify(d).slice(0, 160);
}

function buildEventNode(ev, maxJson = 6000) {
  let raw = '';
  try { raw = JSON.stringify(ev, null, 2); } catch (_) { raw = String(ev); }
  if (raw.length > maxJson) raw = raw.slice(0, maxJson) + '\n…（已截断）';
  return h('div', { class: 'dbg-ev' },
    h('div', { class: 'dbg-ev-line' },
      h('span', { class: 'dbg-ev-seq' }, '#' + ev.seq),
      h('span', { class: 'dbg-ev-ts' }, fmtTime(ev.ts)),
      h('span', { class: 'dbg-ev-type t-' + String(ev.type || '').replace(/[^a-zA-Z0-9_-]/g, '\\.') }, ev.type || '?'),
      h('span', { class: 'dbg-ev-summary' }, summarizeEvent(ev))),
    h('details', null, h('summary', null, 'raw JSON'), h('pre', null, raw)));
}

function renderEvents() {
  if (state.eventPaused) return;
  const box = $('#dbg-event-list'); if (!box) return;
  const filter = $('#dbg-event-filter') ? $('#dbg-event-filter').value : '';
  const search = ($('#dbg-event-search') ? $('#dbg-event-search').value : '').trim().toLowerCase();
  const filtered = state.events.filter(ev => {
    if (filter && ev.type !== filter) return false;
    if (search && !JSON.stringify(ev).toLowerCase().includes(search)) return false;
    return true;
  });
  clear(box);
  if (!filtered.length) { box.appendChild(h('div', { class: 'dbg-muted' }, '暂无事件')); return; }
  filtered.slice(-300).forEach(ev => box.appendChild(buildEventNode(ev)));
  box.scrollTop = box.scrollHeight;
}

function renderGlobalEvents() {
  const box = $('#dbg-global-events'); if (!box) return;
  if (state.globalPaused) return;
  const search = ($('#dbg-global-search') ? $('#dbg-global-search').value : '').trim().toLowerCase();
  const filtered = state.globalEvents.filter(ev => !search || JSON.stringify(ev).toLowerCase().includes(search));
  clear(box);
  if (!filtered.length) { box.appendChild(h('div', { class: 'dbg-muted' }, '暂无全局事件')); return; }
  filtered.slice(-200).forEach(ev => box.appendChild(buildEventNode(ev, 3000)));
  box.scrollTop = box.scrollHeight;
}

function renderAll() {
  renderTop(); renderPersonaOptions(); renderSessionList(); renderActiveBrief(); renderSessionKv();
  updateSessionControls(); updateInputStats(); renderTranscript(); renderEvents(); renderGlobalEvents(); renderCaptureButtons();
}

/* -------------------------------------------------------------- session lifecycle */
async function loadBootstrap() {
  const data = await dbgApi('GET', '/api/chief/bootstrap');
  state.status = data.status; state.personas = data.personas || []; state.sessions = data.realtime_sessions || []; state.capabilities = data.realtime || null;
  renderTop(); renderPersonaOptions(); renderSessionList(); syncModeFields(); updateInputStats();
  if (!state.current && state.sessions.length) {
    const active = state.sessions.find(s => s.status === 'active') || state.sessions[0];
    await selectSession(active.id);
  } else {
    renderAll();
  }
  const sel = $('#dbg-preset'); if (sel && !sel.options.length) {
    state.presets.forEach((p, i) => sel.appendChild(h('option', { value: String(i) }, p.name)));
  }
}

async function refreshSessions() {
  const data = await dbgApi('GET', '/api/chief/realtime/sessions');
  state.sessions = data.sessions || []; state.capabilities = data.capabilities || state.capabilities;
  renderSessionList(); renderTop();
}

async function createSession(ev) {
  if (ev) ev.preventDefault();
  const btn = $('#dbg-create-btn'); if (btn.disabled) return;
  const mode = $('#dbg-mode').value;
  const audioIn = $('#dbg-audio-in').checked;
  const videoIn = mode === 'video' ? $('#dbg-video-in').checked : false;
  const outAudio = $('#dbg-out-audio').checked;
  const force = $('#dbg-force-listen').checked;
  const body = {
    mode, persona_id: $('#dbg-persona').value || undefined,
    inputs: { audio: audioIn, video: videoIn }, outputs: { audio: outAudio },
    config: { generate_audio: outAudio, tts_enabled: outAudio, force_listen: force,
              length_penalty: Number($('#dbg-length-penalty').value || 1), max_slice_nums: Number($('#dbg-slices').value || 1) },
    duration_seconds: Number($('#dbg-duration').value || 600),
    auto_continue: $('#dbg-auto-continue') ? $('#dbg-auto-continue').checked : true,
  };
  const sys = $('#dbg-system-prompt').value.trim(); if (sys) body.system_prompt = sys;
  const voice = $('#dbg-voice-ref').value.trim(); if (voice) body.voice = { ref_audio_base64: voice };
  btn.disabled = true; $('#dbg-create-result').textContent = '创建中…';
  try {
    await closeOtherLiveSessions();
    const data = await dbgApi('POST', '/api/chief/realtime/sessions', body);
    stopAllCaptures();
    if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} state.sessionES = null; }
    state.current = data.session; state.events = []; state.transcript = '';
    state.inputStats = { audioChunks: 0, audioBytes: 0, videoFrames: 0, videoBytes: 0, droppedAudio: 0, droppedVideo: 0, errors: 0 };
    $('#dbg-create-result').textContent = 'created ' + data.session.id + (data.session.mock ? ' (mock)' : '');
    logInput('session created: ' + JSON.stringify({ id: data.session.id, mode: data.session.mode, inputs: data.session.inputs, config: data.session.config }), 'session');
    renderAll();
    subscribeSession(data.session.id, 0);
    refreshSessions().catch(() => {});
    dbgToast('会话已创建：' + data.session.id, 'ok');
  } catch (err) {
    $('#dbg-create-result').textContent = '失败：' + err.message;
    logInput('create failed: ' + err.message, 'error');
    dbgToast('创建会话失败：' + err.message, 'err');
  } finally { btn.disabled = false; }
}

async function closeOtherLiveSessions(keepId) {
  try {
    const data = await dbgApi('GET', '/api/chief/realtime/sessions');
    const live = (data.sessions || []).filter(s => (s.status === 'active' || s.status === 'reconnecting') && s.id !== keepId);
    for (const s of live) {
      try { await dbgApi('POST', '/api/chief/realtime/sessions/' + encodeURIComponent(s.id) + '/close', { reason: 'switch_session' }); }
      catch (_) { /* ignore */ }
    }
  } catch (_) { /* ignore */ }
}

async function selectSession(sessionId) {
  try {
    stopAllCaptures();
    if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} state.sessionES = null; }
    let [sData, eData] = await Promise.all([
      dbgApi('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(sessionId)),
      dbgApi('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(sessionId) + '/events?after=0&limit=500'),
    ]);
    if ((eData.latest_seq || 0) > 500) {
      eData = await dbgApi('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(sessionId) + '/events?after=' + ((eData.latest_seq || 0) - 500) + '&limit=500');
    }
    await closeOtherLiveSessions(sessionId);
    state.current = sData.session;
    state.events = eData.events || [];
    state.transcript = sData.session.transcript || '';
    renderAll();
    if (sData.session.status === 'active' || sData.session.status === 'reconnecting') subscribeSession(sessionId, eData.latest_seq || 0);
    logInput('selected session ' + sessionId + ' (' + sData.session.status + ', events=' + state.events.length + ')', 'session');
  } catch (err) { dbgToast('读取会话失败：' + err.message, 'err'); logInput('select failed: ' + err.message, 'error'); }
}

function subscribeSession(sessionId, after) {
  if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} state.sessionES = null; }
  try {
    const es = new EventSource('/api/chief/realtime/sessions/' + encodeURIComponent(sessionId) + '/stream?after=' + (after || 0));
    state.sessionES = es;
    es.onmessage = (raw) => {
      try {
        const event = JSON.parse(raw.data);
        if (state.current && state.current.id === sessionId) handleSessionEvent(event);
      } catch (_) { /* ignore */ }
    };
    es.onerror = () => { /* auto reconnect; closed event ends server stream */ };
    logInput('SSE subscribed ' + sessionId + ' after=' + (after || 0), 'sse');
  } catch (err) { logInput('SSE subscribe failed: ' + err.message, 'error'); }
}

function handleSessionEvent(event) {
  const cur = state.current; if (!cur) return;
  if (event.seq && state.events.some(e => e.seq === event.seq)) return;
  state.events.push(event);
  if (state.events.length > 2000) state.events = state.events.slice(-2000);
  if (event.type === 'session.created') {
    if (cur.status !== 'reconnecting') cur.status = 'active';
    cur.remote_session_id = event.data.remote_session_id || cur.remote_session_id;
  }
  else if (event.type === 'reconnecting') {
    cur.status = 'reconnecting'; cur.error = ''; cur.close_detail = event.data.reason || '';
    if (event.data.rotating) dbgToast('到达单段时长，正在自动续接上游会话…', '');
  }
  else if (event.type === 'session.recreated') {
    cur.status = 'active'; cur.remote_session_id = event.data.remote_session_id || cur.remote_session_id;
    cur.error = ''; cur.close_detail = '';
    if (event.data.rotated) cur.rotation_count = (cur.rotation_count || 0) + 1;
  }
  else if (event.type === 'output.text') { state.transcript += (event.data.text || ''); }
  else if (event.type === 'inputs.updated') { cur.inputs = { ...(cur.inputs || {}), ...(event.data.inputs || {}) }; }
  else if (event.type === 'error') { cur.status = 'error'; cur.error = event.data.error || ''; }
  else if (event.type === 'closed') {
    cur.status = event.data.status || 'closed'; cur.close_reason = event.data.reason || ''; cur.error = event.data.error || '';
    stopAllCaptures();
    if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} state.sessionES = null; }
    dbgToast('会话结束：' + cur.id + ' · ' + (cur.close_reason || cur.status), '');
  }
  if (!state.eventPaused) { renderSessionKv(); renderTranscript(); renderEvents(); updateSessionControls(); renderActiveBrief(); }
  scheduleSnapshot();
}

function scheduleSnapshot() {
  clearTimeout(state.snapshotTimer);
  state.snapshotTimer = setTimeout(() => { refreshSnapshot().catch(() => {}); }, 220);
}

async function refreshSnapshot() {
  const cur = state.current; if (!cur) return;
  const data = await dbgApi('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(cur.id));
  if (state.current && state.current.id === data.session.id) {
    const wasActive = state.current.status === 'active' || state.current.status === 'reconnecting';
    state.current = { ...data.session, transcript: state.transcript || data.session.transcript };
    const stillLive = data.session.status === 'active' || data.session.status === 'reconnecting';
    if (wasActive && !stillLive) {
      stopAllCaptures();
      if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} state.sessionES = null; }
    }
    renderSessionKv(); updateSessionControls(); renderActiveBrief();
  }
}

async function pollEvents() {
  const cur = state.current; if (!cur) return;
  const lastSeq = state.events.reduce((m, e) => Math.max(m, Number(e.seq) || 0), 0);
  try {
    const data = await dbgApi('GET', '/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/events?after=' + lastSeq + '&limit=500');
    (data.events || []).forEach(ev => handleSessionEvent(ev));
    logInput('polled events after=' + lastSeq + ' got=' + ((data.events || []).length), 'poll');
  } catch (err) { logInput('poll failed: ' + err.message, 'error'); }
}

async function patchInputs() {
  const cur = state.current; if (!cur) return;
  const body = {
    audio: $('#dbg-live-audio').checked,
    force_listen: $('#dbg-live-force').checked,
    max_slice_nums: Number($('#dbg-live-slices').value || 1),
  };
  if (cur.mode === 'video') body.video = $('#dbg-live-video').checked;
  try {
    const data = await dbgApi('PATCH', '/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/inputs', body);
    state.current = { ...state.current, ...data.session, transcript: state.transcript };
    logInput('PATCH inputs -> ' + JSON.stringify(data.session.inputs), 'input');
    renderAll();
  } catch (err) { logInput('PATCH inputs failed: ' + err.message, 'error'); dbgToast('更新输入开关失败：' + err.message, 'err'); updateSessionControls(); }
}

async function closeSession() {
  const cur = state.current; if (!cur) return;
  try {
    const data = await dbgApi('POST', '/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/close', { reason: 'debug_close' });
    state.current = { ...state.current, ...data.session, transcript: state.transcript };
    stopAllCaptures();
    if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} state.sessionES = null; }
    logInput('session closed ' + cur.id, 'session');
    renderAll(); refreshSessions().catch(() => {});
  } catch (err) { logInput('close failed: ' + err.message, 'error'); dbgToast('关闭失败：' + err.message, 'err'); }
}

function downloadText(filename, text, mime = 'application/json') {
  const blob = new Blob([text], { type: mime });
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = filename;
  document.body.appendChild(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 500);
}

/* ------------------------------------------------------------- input send */
async function sendInput(payload, source) {
  const cur = state.current;
  if (!cur || (cur.status !== 'active' && cur.status !== 'reconnecting')) {
    const err = new Error('当前没有 active 会话');
    state.inputStats.errors += 1; updateInputStats(); logInput(source + ' aborted: no active session', 'error');
    throw err;
  }
  try {
    const res = await dbgApi('POST', '/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/input/append', payload);
    if (res.session) state.current = { ...state.current, ...res.session, transcript: state.transcript };
    if (payload.audio !== undefined) {
      const nbytes = b64Bytes(payload.audio);
      if (res.audio_accepted) { state.inputStats.audioChunks += 1; state.inputStats.audioBytes += nbytes; }
      else { state.inputStats.droppedAudio += (res.dropped && res.dropped.audio_chunks) || 1; }
    }
    if (Array.isArray(payload.video_frames)) {
      const nf = payload.video_frames.length;
      const nb = payload.video_frames.reduce((s, b) => s + b64Bytes(b), 0);
      if (res.video_accepted) { state.inputStats.videoFrames += nf; state.inputStats.videoBytes += nb; }
      else { state.inputStats.droppedVideo += (res.dropped && res.dropped.video_frames) || nf; }
    }
    logInput(source + ' accepted=' + res.accepted + ' audio=' + res.audio_accepted + ' video=' + res.video_accepted + ' dropped=' + JSON.stringify(res.dropped || {}), res.accepted ? 'tx' : 'dropped');
    updateInputStats(); renderSessionKv(); updateSessionControls();
    return res;
  } catch (err) {
    state.inputStats.errors += 1; updateInputStats();
    logInput(source + ' failed: ' + err.message, 'error');
    throw err;
  }
}

/* ---------------------------------------------------------- synthetic data */
function syntheticJpegBase64(width = 160, height = 120, quality = 0.6) {
  const canvas = document.createElement('canvas'); canvas.width = width; canvas.height = height;
  const ctx = canvas.getContext('2d'); const t = Date.now();
  const hue = (t / 15) % 360;
  const g = ctx.createLinearGradient(0, 0, width, height);
  g.addColorStop(0, 'hsl(' + hue + ',65%,55%)'); g.addColorStop(1, 'hsl(' + ((hue + 90) % 360) + ',60%,30%)');
  ctx.fillStyle = g; ctx.fillRect(0, 0, width, height);
  ctx.fillStyle = 'rgba(255,255,255,.92)'; ctx.font = Math.max(10, Math.round(width / 16)) + 'px monospace';
  ctx.fillText('DEBUG FRAME ' + width + 'x' + height, 8, 20);
  ctx.fillText(new Date().toLocaleTimeString('zh-CN', { hour12: false }) + '.' + String(new Date().getMilliseconds()).padStart(3, '0'), 8, 20 + Math.max(12, Math.round(width / 14)));
  const url = canvas.toDataURL('image/jpeg', clamp(quality, 0.1, 0.95));
  return url.slice(url.indexOf(',') + 1);
}

async function sendOneInput() {
  const cur = state.current;
  if (!cur || cur.status !== 'active') { dbgToast('当前没有 active 会话', ''); return; }
  const body = { audio: pcmToneBase64(16000, 440) };
  if (cur.mode === 'video') body.video_frames = [syntheticJpegBase64(160, 120, 0.6)];
  try { await sendInput(body, 'single'); } catch (err) { dbgToast('单次追加失败：' + err.message, 'err'); }
}

function toggleSynthAudio() {
  if (state.capture.synthAudioTimer) {
    clearInterval(state.capture.synthAudioTimer); state.capture.synthAudioTimer = null; logInput('synth audio stopped', 'capture');
  } else {
    const cur = state.current; if (!cur || cur.status !== 'active') { dbgToast('请先创建/选择 active 会话', ''); return; }
    state.capture.synthAudioTimer = setInterval(async () => {
      if (state.capture.synthAudioBusy) return;
      if (!state.current || state.current.status !== 'active') return;
      state.capture.synthAudioBusy = true;
      try { await sendInput({ audio: pcmToneBase64(16000, 440) }, 'synth-audio'); }
      catch (_) { /* logged by sendInput */ }
      finally { state.capture.synthAudioBusy = false; }
    }, 1000);
    logInput('synth audio started: 1s 440Hz tone every 1000ms (backend batches per 1s window)', 'capture');
  }
  updateInputStats(); renderCaptureButtons();
}

function toggleSynthVideo() {
  if (state.capture.synthVideoTimer) {
    clearInterval(state.capture.synthVideoTimer); state.capture.synthVideoTimer = null; logInput('synth video stopped', 'capture');
  } else {
    const cur = state.current;
    if (!cur || cur.status !== 'active') { dbgToast('请先创建/选择 active 会话', ''); return; }
    if (cur.mode !== 'video') { dbgToast('video 模式才能发送 video_frames', 'err'); logInput('synth video requires video-mode session', 'error'); return; }
    state.capture.synthVideoTimer = setInterval(async () => {
      if (state.capture.synthVideoBusy) return;
      if (!state.current || state.current.status !== 'active') return;
      state.capture.synthVideoBusy = true;
      const b64 = syntheticJpegBase64(160, 120, 0.6);
      const img = $('#dbg-last-frame'); if (img) img.src = 'data:image/jpeg;base64,' + b64;
      try { await sendInput({ video_frames: [b64] }, 'synth-video'); }
      catch (_) { /* logged */ }
      finally { state.capture.synthVideoBusy = false; }
    }, 1000);
    logInput('synth video started: 160x120 JPEG every 1000ms (backend keeps latest 1 frame per 1s audio window)', 'capture');
  }
  updateInputStats(); renderCaptureButtons();
}

/* --------------------------------------------------------- media capture */
async function startMicCapture() {
  if (state.capture.mic) return;
  const cur = state.current;
  if (!cur || cur.status !== 'active') { dbgToast('请先创建/选择 active 会话', ''); return; }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { dbgToast('浏览器不支持 getUserMedia（需要 localhost 或 HTTPS）', 'err'); logInput('getUserMedia unavailable', 'error'); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx(); await ctx.resume().catch(() => {});
    const source = ctx.createMediaStreamSource(stream);
    const proc = ctx.createScriptProcessor(2048, 1, 1);
    const chunkMs = clamp($('#dbg-audio-chunk-ms').value, 20, 1000);
    const mic = {
      stream, ctx, source, proc, inRate: ctx.sampleRate, chunkSamples: Math.max(160, Math.round(16000 * chunkMs / 1000)),
      carry: new Float32Array(0), pos: 0, pendingOut: [], queue: [], inFlight: false, chunks: 0, bytes: 0, rms: 0, peak: 0,
    };
    proc.onaudioprocess = (ev) => {
      if (state.capture.mic !== mic) return;
      const block = ev.inputBuffer.getChannelData(0);
      let sum = 0, peak = 0;
      for (let i = 0; i < block.length; i += 1) { const v = block[i]; sum += v * v; const a = Math.abs(v); if (a > peak) peak = a; }
      mic.rms = Math.sqrt(sum / Math.max(1, block.length)); mic.peak = peak;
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
    state.capture.mic = mic;
    logInput('mic capture started: inputRate=' + ctx.sampleRate + 'Hz -> 16000Hz, chunk=' + mic.chunkSamples + ' samples (' + chunkMs + 'ms)', 'capture');
    updateInputStats(); renderCaptureButtons();
  } catch (err) {
    logInput('mic capture failed: ' + err.message, 'error'); dbgToast('麦克风采集失败：' + err.message, 'err');
  }
}

function flushMicQueue(mic) {
  if (!mic || mic.inFlight) return;
  if (state.capture.mic !== mic) return;
  if (!mic.queue.length) return;
  const b64 = mic.queue.shift();
  mic.inFlight = true;
  sendInput({ audio: b64, sample_rate: 16000, channels: 1, dtype: 'float32' }, 'mic')
    .then((res) => { if (res.audio_accepted) { mic.chunks += 1; mic.bytes += b64Bytes(b64); updateInputStats(); } })
    .catch((err) => { logInput('mic tx error: ' + err.message, 'error'); })
    .finally(() => { mic.inFlight = false; if (state.capture.mic === mic) flushMicQueue(mic); });
}

function stopMicCapture() {
  const mic = state.capture.mic; if (!mic) return;
  state.capture.mic = null;
  try { if (mic.proc) mic.proc.disconnect(); } catch (_) {}
  try { if (mic.source) mic.source.disconnect(); } catch (_) {}
  try { mic.stream.getTracks().forEach(t => t.stop()); } catch (_) {}
  try { mic.ctx.close().catch(() => {}); } catch (_) {}
  logInput('mic capture stopped (chunks=' + mic.chunks + ', bytes=' + mic.bytes + ')', 'capture');
  updateInputStats(); renderCaptureButtons();
}

async function startVideoCapture(kind) {
  if (state.capture[kind]) return;
  const cur = state.current;
  if (!cur || cur.status !== 'active') { dbgToast('请先创建/选择 active 会话', ''); return; }
  if (cur.mode !== 'video') { dbgToast('视频采集需要 video 模式会话', 'err'); logInput(kind + ' capture requires video-mode session', 'error'); return; }
  if (!navigator.mediaDevices) { dbgToast('浏览器不支持 mediaDevices', 'err'); return; }
  const other = kind === 'camera' ? 'screen' : 'camera';
  if (state.capture[other]) { logInput('stopping ' + other + ' capture before starting ' + kind, 'capture'); stopVideoCapture(other); }
  try {
    let stream;
    if (kind === 'camera') stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 360 } }, audio: false });
    else {
      if (!navigator.mediaDevices.getDisplayMedia) { dbgToast('浏览器不支持 getDisplayMedia', 'err'); return; }
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
    }
    const video = $('#dbg-video-preview');
    video.srcObject = stream;
    await video.play().catch(() => {});
    const interval = Math.round(clamp($('#dbg-frame-interval-ms').value, 200, 5000));
    const cap = { kind, stream, canvas: document.createElement('canvas'), inFlight: false, frames: 0, bytes: 0, skipped: 0, timer: null };
    cap.timer = setInterval(() => pumpFrame(cap), interval);
    state.capture[kind] = cap;
    logInput(kind + ' capture started: interval=' + interval + 'ms width=' + $('#dbg-frame-width').value + ' quality=' + $('#dbg-jpeg-quality').value, 'capture');
    updateInputStats(); renderCaptureButtons();
  } catch (err) {
    logInput(kind + ' capture failed: ' + err.message, 'error'); dbgToast(kind + ' 采集失败：' + err.message, 'err');
  }
}

function pumpFrame(cap) {
  if (state.capture[cap.kind] !== cap) return;
  const cur = state.current; if (!cur || cur.status !== 'active') return;
  if (cap.inFlight) { cap.skipped += 1; return; }
  const video = $('#dbg-video-preview');
  if (!video.videoWidth || !video.videoHeight) return;
  const width = Math.round(clamp($('#dbg-frame-width').value, 64, 1280));
  const height = Math.max(2, Math.round(width * video.videoHeight / video.videoWidth / 2) * 2);
  cap.canvas.width = width; cap.canvas.height = height;
  const ctx = cap.canvas.getContext('2d');
  ctx.drawImage(video, 0, 0, width, height);
  const q = clamp($('#dbg-jpeg-quality').value, 0.1, 0.95);
  const dataUrl = cap.canvas.toDataURL('image/jpeg', q);
  const b64 = dataUrl.slice(dataUrl.indexOf(',') + 1);
  const img = $('#dbg-last-frame'); if (img) img.src = dataUrl;
  cap.inFlight = true;
  sendInput({ video_frames: [b64] }, cap.kind)
    .then((res) => { if (res.video_accepted) { cap.frames += 1; cap.bytes += b64Bytes(b64); updateInputStats(); } })
    .catch((err) => { logInput(cap.kind + ' tx error: ' + err.message, 'error'); })
    .finally(() => { cap.inFlight = false; });
}

function stopVideoCapture(kind) {
  const cap = state.capture[kind]; if (!cap) return;
  clearInterval(cap.timer); state.capture[kind] = null;
  try { cap.stream.getTracks().forEach(t => t.stop()); } catch (_) {}
  const video = $('#dbg-video-preview');
  if (video && video.srcObject === cap.stream) video.srcObject = null;
  logInput(kind + ' capture stopped (frames=' + cap.frames + ', skipped=' + cap.skipped + ', bytes=' + cap.bytes + ')', 'capture');
  updateInputStats(); renderCaptureButtons();
}

function stopAllCaptures() {
  stopMicCapture(); stopVideoCapture('camera'); stopVideoCapture('screen');
  if (state.capture.synthAudioTimer) { clearInterval(state.capture.synthAudioTimer); state.capture.synthAudioTimer = null; }
  if (state.capture.synthVideoTimer) { clearInterval(state.capture.synthVideoTimer); state.capture.synthVideoTimer = null; }
  state.capture.synthAudioBusy = false; state.capture.synthVideoBusy = false;
  updateInputStats(); renderCaptureButtons();
}

/* ------------------------------------------------------------- manual data */
async function sendManualAudio() {
  const b64 = $('#dbg-manual-audio').value.trim();
  if (!b64) { dbgToast('请先粘贴音频 base64', ''); return; }
  try { await sendInput({ audio: b64, sample_rate: 16000, channels: 1, dtype: 'float32' }, 'manual-audio'); }
  catch (err) { dbgToast('发送音频失败：' + err.message, 'err'); }
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => { const s = String(reader.result || ''); resolve(s.slice(s.indexOf(',') + 1)); };
    reader.onerror = () => reject(new Error('读取文件失败：' + file.name));
    reader.readAsDataURL(file);
  });
}

async function sendFrameFiles() {
  const input = $('#dbg-frame-files');
  const files = Array.from(input.files || []);
  if (!files.length) { dbgToast('请先选择 JPEG 文件', ''); return; }
  if (files.length > 8) { logInput('files truncated to 8 (got ' + files.length + ')', 'warn'); }
  try {
    const frames = await Promise.all(files.slice(0, 8).map(fileToBase64));
    await sendInput({ video_frames: frames }, 'manual-files');
    input.value = '';
  } catch (err) { logInput('manual files failed: ' + err.message, 'error'); dbgToast('发送帧失败：' + err.message, 'err'); }
}

/* -------------------------------------------------------------- global SSE */
/* 与主页面共用同一个 /api/chief/stream EventSource，由 chief.js 转发事件与连接状态 */
function onGlobalEvent(ev) {
  if (!ev || !ev.type) return;
  state.globalEvents.push(ev);
  if (state.globalEvents.length > 1200) state.globalEvents = state.globalEvents.slice(-1200);
  if (!state.globalPaused) renderGlobalEvents();
  if (ev.type === 'duplex.created' || ev.type === 'duplex.closed' || ev.type === 'duplex.error') refreshSessions().catch(() => {});
}

function onSseState(open) {
  state.sseOpen = !!open;
  const st = $('#dbg-global-state'); if (st) st.textContent = open ? '已连接（共享主页面 SSE）' : '重连中…';
  setPill('#dbg-pill-sse', open ? 'SSE=open' : 'SSE=retry', open ? 'ok' : 'warn');
}

/* ------------------------------------------------------------ HTTP console */
function applySessionPlaceholder(text) {
  const sid = state.current ? state.current.id : 'NO_SESSION';
  return String(text || '').replace(/\{\{session_id\}\}/g, sid);
}

function loadPreset() {
  const idx = Number($('#dbg-preset').value || 0);
  const preset = state.presets[idx]; if (!preset) return;
  $('#dbg-http-method').value = preset.method;
  $('#dbg-http-path').value = preset.path;
  $('#dbg-http-body').value = preset.body;
  $('#dbg-http-meta').textContent = '已载入 preset：' + preset.name + '（发送时替换 {{session_id}}）';
}

async function sendHttpConsole() {
  const method = $('#dbg-http-method').value;
  const path = applySessionPlaceholder($('#dbg-http-path').value.trim());
  if (!path) { dbgToast('请填写 path', ''); return; }
  let bodyText = $('#dbg-http-body').value.trim();
  let body;
  if (method !== 'GET' && method !== 'HEAD') {
    if (bodyText) {
      try { body = JSON.parse(bodyText); }
      catch (err) { $('#dbg-http-meta').textContent = '请求体 JSON 解析失败：' + err.message; $('#dbg-http-response').textContent = ''; return; }
    } else { body = {}; }
  }
  const btn = $('#dbg-http-send'); btn.disabled = true;
  const t0 = performance.now();
  try {
    const opts = { method, headers: {} };
    if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    const res = await fetch(path, opts);
    const text = await res.text();
    const ms = (performance.now() - t0).toFixed(1);
    $('#dbg-http-meta').textContent = method + ' ' + path + ' → ' + res.status + ' ' + res.statusText + ' · ' + ms + ' ms · ' + text.length + ' chars · ' + (res.headers.get('content-type') || '');
    let pretty = text;
    try { pretty = JSON.stringify(JSON.parse(text), null, 2); } catch (_) { /* raw */ }
    if (pretty.length > 60000) pretty = pretty.slice(0, 60000) + '\n…（已截断）';
    $('#dbg-http-response').textContent = pretty;
    state.httpLog.push({ ts: Date.now(), method, path, status: res.status, ms: Number(ms), bytes: text.length });
  } catch (err) {
    $('#dbg-http-meta').textContent = method + ' ' + path + ' → 请求失败：' + err.message;
    $('#dbg-http-response').textContent = String(err);
  } finally { btn.disabled = false; }
}

/* ------------------------------------------------------------------- init */
function bindDebugEvents() {
  $('#dbg-session-form').addEventListener('submit', createSession);
  $('#dbg-mode').addEventListener('change', syncModeFields);
  $('#dbg-sessions-refresh').addEventListener('click', () => refreshSessions().catch(err => dbgToast('刷新失败：' + err.message, 'err')));
  $('#dbg-patch-inputs').addEventListener('click', patchInputs);
  $('#dbg-close-session').addEventListener('click', closeSession);
  $('#dbg-refresh-session').addEventListener('click', () => refreshSnapshot().catch(err => dbgToast(err.message, 'err')));
  $('#dbg-poll-events').addEventListener('click', pollEvents);
  $('#dbg-live-video').addEventListener('change', (ev) => { if (state.current && state.current.mode === 'audio') { ev.target.checked = false; dbgToast('audio 模式不支持 video 输入', 'err'); } });

  $('#dbg-mic-start').addEventListener('click', startMicCapture);
  $('#dbg-mic-stop').addEventListener('click', stopMicCapture);
  $('#dbg-cam-start').addEventListener('click', () => startVideoCapture('camera'));
  $('#dbg-cam-stop').addEventListener('click', () => stopVideoCapture('camera'));
  $('#dbg-screen-start').addEventListener('click', () => startVideoCapture('screen'));
  $('#dbg-screen-stop').addEventListener('click', () => stopVideoCapture('screen'));
  $('#dbg-synth-audio-toggle').addEventListener('click', toggleSynthAudio);
  $('#dbg-synth-video-toggle').addEventListener('click', toggleSynthVideo);
  $('#dbg-send-one').addEventListener('click', sendOneInput);
  $('#dbg-send-manual-audio').addEventListener('click', sendManualAudio);
  $('#dbg-send-files').addEventListener('click', sendFrameFiles);

  $('#dbg-event-filter').addEventListener('change', renderEvents);
  $('#dbg-event-search').addEventListener('input', renderEvents);
  $('#dbg-event-pause').addEventListener('change', (ev) => {
    state.eventPaused = ev.target.checked;
    if (!state.eventPaused) { renderSessionKv(); renderTranscript(); renderEvents(); updateSessionControls(); renderActiveBrief(); }
  });
  $('#dbg-events-clear').addEventListener('click', () => { state.events = []; renderEvents(); });
  $('#dbg-events-export').addEventListener('click', () => {
    const sid = state.current ? state.current.id : 'no-session';
    downloadText('chief-duplex-' + sid + '-events.json', JSON.stringify({ session: state.current, events: state.events }, null, 2));
  });
  $('#dbg-transcript-clear').addEventListener('click', () => { state.transcript = ''; renderTranscript(); });

  $('#dbg-global-search').addEventListener('input', renderGlobalEvents);
  $('#dbg-global-pause').addEventListener('change', (ev) => { state.globalPaused = ev.target.checked; if (!state.globalPaused) renderGlobalEvents(); });
  $('#dbg-global-clear').addEventListener('click', () => { state.globalEvents = []; renderGlobalEvents(); });

  $('#dbg-preset-load').addEventListener('click', loadPreset);
  $('#dbg-http-send').addEventListener('click', sendHttpConsole);
  $('#dbg-http-clear').addEventListener('click', () => { $('#dbg-http-response').textContent = ''; $('#dbg-http-meta').textContent = ''; });
}

async function loadClientContract() {
  const box = $('#dbg-client-contract'), pre = $('#dbg-client-endpoints');
  if (!box || !pre) return;
  try {
    const c = await dbgApi('GET', '/api/chief/client-contract');
    clear(box);
    const items = [
      ['base_url', c.base_url, 'blue'], ['version', (c.version_label || '') + ' / ' + (c.version || ''), ''],
      ['audience', c.audience || '', 'warn'], ['transports', (c.transports || []).join(' + '), ''],
      ['cors', (c.cors && c.cors.auto_allowed || []).join('  '), ''],
      ['auth', c.auth || '', 'warn'], ['error', JSON.stringify(c.error_format || {}), ''],
    ];
    items.forEach(([k, v, cls]) => box.appendChild(h('span', { class: 'kv ' + (cls || '') }, k, h('b', null, String(v)))));
    const lines = []; let group = '';
    (c.endpoints || []).forEach(ep => {
      if (ep.group !== group) { group = ep.group; lines.push(''); lines.push('## ' + group); }
      lines.push((ep.method + '      ').slice(0, 6) + ' ' + ep.path + '  —  ' + ep.summary);
    });
    pre.textContent = lines.join('\n').trim();
  } catch (err) { pre.textContent = '加载 client-contract 失败：' + err.message; }
}

let _dbgInited = false;
let _dbgInitPromise = null;

async function initDebug() {
  if (_dbgInited) return;
  if (_dbgInitPromise) return _dbgInitPromise;
  _dbgInitPromise = (async () => {
    bindDebugEvents();
    syncModeFields();
    loadPreset();
    onSseState(state.sseOpen);
    try { await loadBootstrap(); }
    catch (err) { logInput('bootstrap failed: ' + err.message, 'error'); dbgToast('加载调试台失败：' + err.message, 'err'); }
    setInterval(() => { if (state.current && state.current.status === 'active') refreshSnapshot().catch(() => {}); }, 2000);
    setInterval(() => { refreshSessions().catch(() => {}); }, 5000);
    window.addEventListener('beforeunload', () => {
      const cur = state.current;
      if (cur && (cur.status === 'active' || cur.status === 'reconnecting')) {
        try {
          fetch('/api/chief/realtime/sessions/' + encodeURIComponent(cur.id) + '/close', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ reason: 'page_unload' }), keepalive: true,
          }).catch(() => {});
        } catch (_) { /* ignore */ }
      }
      stopAllCaptures();
      if (state.sessionES) { try { state.sessionES.close(); } catch (_) {} }
    });
    _dbgInited = true;
  })();
  try { await _dbgInitPromise; } finally { _dbgInitPromise = null; }
}

async function activate() {
  await initDebug();
  try { await refreshSessions(); } catch (_) { /* ignore */ }
  try { await refreshSnapshot(); } catch (_) { /* ignore */ }
  try { await loadClientContract(); } catch (_) { /* ignore */ }
  onSseState(state.sseOpen);
  renderAll();
}

window.ChiefDebug = { init: initDebug, activate, onGlobalEvent, onSseState };

})();

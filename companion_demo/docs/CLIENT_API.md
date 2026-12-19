# 外部客户端接入契约（幕僚后端 v0.3）

> 使用 N1X 时，React 工作台按 [工作台接口](Dashboard.md) 连接。文字使用 `/api/chief/chat/stream`，音视频使用 `/ws/perception`，记忆与人格演化见 [通话接口](Adaptation.md)。本文的 `/api/chief/realtime/sessions` 供支持该协议的远端模型和模拟服务使用。

> **定位**：`companion_demo/web/` 下的 `/chief`（含 `/chief/debug`）**只是开发者控制台**，用于联调、观察与验收。真正的用户级前端/客户端（桌面应用、Web 客户端、移动端、其他 Agent 宿主等）是独立程序，直接调用本后端暴露的 HTTP / SSE 接口，不依赖开发者页面。
>
> 机器可读版本：`GET /api/chief/client-contract`（返回 base_url、版本、端点清单、CORS 规则、双工数据格式、事件列表）。

## 1. 基础约定

| 项目 | 约定 |
| --- | --- |
| 监听地址 | 默认 `http://127.0.0.1:8765`（`config/chief.json` 的 `server.host/port`） |
| 版本 | `GET /api/chief/health` → `version=0.3.0`、`version_label=v0.3` |
| 编码 | 请求/响应 JSON 均为 UTF-8；SSE 为 `text/event-stream` |
| 鉴权 | 当前为本地回环联调，**无内置鉴权**；不要绑定公网地址或暴露到公网，需要时在反向代理层加鉴权 |
| CORS | 自动允许 `http://localhost:*`、`http://127.0.0.1:*`、`tauri://localhost`、`http://tauri.localhost`、`https://tauri.localhost`；其他来源通过 `server.cors_origins` 配置。`OPTIONS` 预检返回 204 + `Access-Control-Allow-*`；SSE 与普通响应都带 CORS 头 |
| 错误格式 | `{"error":{"code":"bad_request","message":"...","errors":["...可选校验错误"]}}`；HTTP 状态 400/404/409/413/502/503/500 |
| 流式 | 全局事件与双工输出使用 SSE（`data: <json>\n\n`，`id: <seq>`）；也提供 `?after=<seq>` JSON 轮询 |
| 推荐入口 | 先 `GET /api/chief/health` / `GET /api/chief/client-contract`，再按需调用各分组接口 |

## 2. 接口分组

完整列表见 `GET /api/chief/client-contract` 的 `endpoints`，下面是按使用场景的摘要。

### 2.1 元信息

- `GET /api/chief/health`：版本、模型/Embedding 状态、当前人格、计数。
- `GET /api/chief/system/status`：完整运行状态（模型适配器、Embedding、向量索引、双工能力、统计、警告）。
- `GET /api/chief/realtime/capabilities`：双工模式、传输、采样格式、时长上限、端点。
- `GET /api/chief/client-contract`：本契约。

### 2.2 人格（标准协议 `chief.persona/v1`）

- `GET /api/chief/personas`：人格目录（内置 + 自定义，含 `protocol`、`custom`、`invalid_custom`）。
- `GET /api/chief/personas/schema`：JSON Schema 与示例（协议源文件：`personas/persona.schema.json`）。
- `GET /api/chief/personas/{id}`：导出标准 JSON。
- `POST /api/chief/personas/validate`：校验 `{spec}`，返回 `{valid, errors, normalized?}`。
- `POST /api/chief/personas`（新建/覆盖）、`PUT /api/chief/personas/{id}`（更新）、`DELETE /api/chief/personas/{id}`（删除）——仅自定义人格；内置 `linyan/adou/chenmo` 只读。
- `POST /api/chief/personas/active`：`{persona_id}` 切换当前人格。
- 试聘：`POST /api/chief/personas/trials {persona_id}` → `POST /api/chief/chat {session_id: trial_id}` → `POST /api/chief/personas/trials/{id}/adopt` 或 `.../eliminate`。

### 2.3 对话与任务

- `POST /api/chief/chat`：`{message, session_id?, force_channel?}`；`channel=chat` 直接回复；`channel=task` 返回 `task`（`AWAITING_APPROVAL` 需审批，或已在后台执行）。
- `GET /api/chief/sessions/main`、`GET /api/chief/sessions/{id}/messages`：会话消息历史（含试聘会话）。
- 任务：`GET /api/chief/tasks`、`GET /api/chief/tasks/{id}`、`POST /api/chief/tasks/{id}/cancel`。
- 审批：`GET /api/chief/approvals?state=pending`、`POST /api/chief/approvals/{id}/approve`、`POST /api/chief/approvals/{id}/reject {reason?}`。
- 进度推荐：订阅 `GET /api/chief/stream` SSE，监听 `task.*`、`approval.*`、`job.*`、`artifact.*`、`duplex.*` 等事件；断线可重连（全局 SSE 不带重放，重连后调用 `GET /api/chief/bootstrap` 或对应列表接口补齐）。

### 2.4 A2A 外部智能体

- `GET /api/chief/agents`、`POST /api/chief/agents {card_url}`。
- `GET /api/chief/grants`、`POST /api/chief/grants/{id}/revoke`。
- `GET /api/chief/jobs`、`POST /api/chief/jobs/{id}/respond {answer}`（外部任务 `NEEDS_INPUT` 时）。
- `GET /api/chief/audit`（返回 `audits` 与 `chain.ok`）、`GET /api/chief/artifacts`。
- 内置演示外部智能体：`GET /demo-agent/.well-known/agent-card.json`、`POST /demo-a2a`（A2A v1.0 JSON-RPC）。

### 2.5 记忆

- `GET /api/chief/memories?type=&q=&limit=`、`POST /api/chief/memory/search {query, top_k?, type?}`、`POST /api/chief/memory/consolidate`。

## 3. 实时双工（audio / video）客户端接口

### 3.1 创建会话

`POST /api/chief/realtime/sessions`

```json
{
  "mode": "video",
  "persona_id": "linyan",
  "inputs": { "audio": true, "video": true },
  "outputs": { "audio": true },
  "config": { "generate_audio": true, "tts_enabled": true, "length_penalty": 1.0, "max_slice_nums": 1, "force_listen": false },
  "duration_seconds": 600,
  "auto_continue": true,
  "system_prompt": "可选，追加到人格提示词之后",
  "voice": { "ref_audio_base64": "可选；PCM base64", "tts_ref_audio_base64": "可选；PCM base64" }
}
```

响应 `201`：`{session: {id, mode, status, inputs, config, limits, transport, mock, stats, transcript, latest_seq, ...}, capabilities}`。
上限：audio 600 秒、video 300 秒；`duration_seconds` 取请求值与上限的较小值，缺省为上限。`auto_continue` 缺省 `true`：到达 `duration_seconds`（或上游 600s/300s 上限关闭）时不结束本地会话，而是自动轮换新的上游会话并继续（本地 `session.id` 不变，发布 `reconnecting {rotating:true}` → `session.recreated {rotated:true, reason:"duration_limit"}`；新上游会话不保留旧会话上下文）。显式传 `auto_continue:false` 时到期按 `duration_limit` 关闭。Mock 模式下 `mock=true`，输出文本会明确标注为模拟。

### 3.2 数据格式

| 方向 | 字段 | 格式 |
| --- | --- | --- |
| 上行音频 | `audio` | base64 的 **float32 小端 PCM，16 kHz，单声道**；单次 ≤512 KiB；解码字节数必须是 4 的倍数 |
| 上行视频 | `video_frames` | base64 JPEG 字符串数组；仅 `mode=video`；**依赖 audio 输入**；单次 1–8 帧、每帧 ≤2 MiB；后端每个 1s 音频窗口只发送最新 **1 帧**（`video_frames_per_window` 默认 1），建议客户端按 1 fps 采集上传 |
| 下行音频 | `event=output.audio` 的 `data.audio` | base64 的 **float32 小端 PCM，24 kHz，单声道**；`data.bytes` 为解码字节数（时长秒 ≈ bytes / 4 / 24000） |
| 下行文本 | `event=output.text` 的 `data.text` | 文本增量，按到达顺序拼接；`data.mock=true` 表示 Mock 双工模拟输出 |

### 3.3 运行时输入开关

`PATCH /api/chief/realtime/sessions/{id}/inputs`，body 可含任意组合：`audio`(bool)、`video`(bool)、`force_listen`(bool)、`max_slice_nums`(1–9)。

- 关闭 audio/video 会立即丢弃待发送队列；之后对应的流式输入返回 `{accepted:false, dropped:true, reason:"audio_input_disabled"|"video_input_disabled"}`，不会报错。
- audio 模式不接受打开 `video`（400）；可将输入全部关闭以暂停，再重新打开。
- **video 依赖 audio**：官方 MiniCPM-o 全双工协议要求每次 `input.append` 都带 `audio`；所以 `video=true` 时 `audio` 必须保持开启——创建时 `inputs:{audio:false,video:true}` 返回 400；运行时关闭 `audio` 前须先关闭 `video`（`PATCH {"audio":false}` 在 video 仍开启时返回 400）；`PATCH {"audio":true,"video":true}` 作为整体原子校验。
- 响应返回更新后的 `session` 快照。

### 3.4 流式输入

推荐统一用与官方 `input.append.input` 同形的接口（可同时带音频与视频帧，保证时间对齐）：

`POST /api/chief/realtime/sessions/{id}/input/append`

```json
{ "audio": "<base64 f32le PCM 16k mono>", "video_frames": ["<base64 JPEG>"], "force_listen": false, "max_slice_nums": 1 }
```

便捷拆分接口（都进入同一缓冲并合并上行）：

- `POST .../input/audio {audio, sample_rate?, channels?, dtype?, force_listen?}`
- `POST .../input/video {video_frames: [...], force_listen?}`（仅 video 模式）

**关键：音频窗口、视频帧与发送节奏**。MiniCPM-o 4.5 全双工按约 **1 秒**的 Omni-Flow 时间片推进，**每次 `input.append` 会驱动模型前进一步**。如果把 100ms 音频碎片直接逐个 `input.append`（10 次/秒），模型会在几秒内被推进几十步，KV/步数预算很快耗尽并被上游断开。因此后端内置了窗口合并层：无论客户端每次上传多少（100ms 分片、小段手动上传或直接 1 秒音频），都先进入会话缓冲，凑满 **1.0 秒音频（16,000 个 float32 = 64,000 字节）** 或等待超过 1.0 秒后，才向上游发送 **一次** `input.append`（其中音频最多 64,000 字节）；真实上游还受 `audio_min_interval_ms=850` 的最小发送间隔约束。**每次 `input.append` 必带 audio**——video 帧只随音频窗口发送，默认每个窗口只保留最新 **1 帧**（约 1 fps，与官方全双工演示一致），更早的排队帧丢弃并计入 `video_frames_dropped`；如果只上传视频帧而没有音频，后端等待 1 秒后自动补一段 1s 静音音频来承载画面（`input.sent` 的 `silent:true`、`stats.silence_windows_sent`），因此永远不会向上游发出无音频的 append（否则上游会返回 `session.closed` 并带 `reason:"backend_error"`）。相关配置：`model.duplex.audio_window_seconds`、`audio_partial_flush_seconds`、`audio_min_interval_ms`、`video_frames_per_window`、`flush_interval_ms`。客户端音频可按 100–200ms 采集上传，视频按 **1 fps** 上传 JPEG 即可。网络超时默认：连接/初始化 30s、排队等待上限 240s、发送 60s、单帧读取 60s（`model.duplex.connect_timeout_seconds / max_queue_wait_seconds / send_timeout_seconds / frame_timeout_seconds`）。

### 3.5 输出订阅

- **SSE（推荐）**：`GET /api/chief/realtime/sessions/{id}/stream?after=<seq>`（也支持 `Last-Event-ID`）。每个事件 `data:` 为 `{seq, ts, type, data}`；`session.created / queue / input.sent / inputs.updated / output.listen / output.text / output.audio / reconnecting / session.recreated / error / closed`。收到 `closed` 后服务端正常结束响应。
  - 上游远端异常断开（含发送失败）时，后端保持本地 `session.id` 不变，自动以 `reconnecting` →（重建上游会话）→ `session.recreated` 恢复（默认最多 3 次、退避 300ms×次数）；客户端无需重建本地会话，期间可继续 `input/append`（排队），收到 `session.recreated` 后恢复正常。若自动重连关闭或耗尽，则收到 `closed`（`close_reason=remote_closed` 或 `reconnect_failed`）。
  - **持续会话**：默认 `auto_continue=true`、`duration_seconds` 为 600（audio）/300（video）。每到单段时长自动轮换新的上游会话（`reconnecting` 事件带 `rotating:true`、`session.recreated` 带 `rotated:true, reason:"duration_limit"`，快照 `rotation_count` 递增），不发送 `closed`；客户端无需处理断线，但需知道新上游会话不保留旧上下文。若需在到点时真正结束，创建时传 `auto_continue:false`。
- **轮询**：`GET /api/chief/realtime/sessions/{id}/events?after=<seq>&limit=200` → `{events, latest_seq, session}`。
- **快照**：`GET /api/chief/realtime/sessions/{id}`（状态、inputs、config、pending、stats、transcript）。
- **关闭**：`POST /api/chief/realtime/sessions/{id}/close {reason?}`；`auto_continue:false` 到期（`duration_limit`）或远端关闭且无法重连时也会收到 `closed`。
- 会话结束后仍可用 `events` / 快照查询有限历史（内存事件环最多 1500 条；进程重启后仅保留数据库快照）。

### 3.6 最小客户端流程（JavaScript）

```js
const base = "http://127.0.0.1:8765";
const created = await (await fetch(base + "/api/chief/realtime/sessions", {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ mode: "audio", inputs: { audio: true }, auto_continue: true }),
})).json();
const sid = created.session.id;

const es = new EventSource(`${base}/api/chief/realtime/sessions/${sid}/stream?after=0`);
es.onmessage = (m) => {
  const ev = JSON.parse(m.data);
  if (ev.type === "output.text") console.log("text:", ev.data.text);
  if (ev.type === "output.audio") { /* atob(ev.data.audio) -> Float32Array(24kHz mono) */ }
  if (ev.type === "closed") es.close();
};
// 开关输入
await fetch(`${base}/api/chief/realtime/sessions/${sid}/inputs`, {
  method: "PATCH", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ audio: true, force_listen: false }),
});
// 流式写入（audio: base64 float32 LE PCM 16k mono）
await fetch(`${base}/api/chief/realtime/sessions/${sid}/input/append`, {
  method: "POST", headers: { "Content-Type": "application/json" },
  body: JSON.stringify({ audio: pcmBase64, video_frames: [] }),
});
```

> 跨源调用（例如本地 Web 客户端在 `http://localhost:3000` 或 Tauri 应用）已被默认 CORS 规则允许；不要在用户级客户端中直接嵌入 `MAP_API_KEY`，模型调用由后端的 `model.realtime/duplex` 配置持有。

## 4. 常用事件（全局 SSE `/api/chief/stream`）

`task.created / task.planned / task.updated / task.completed / task.failed / task.canceled`、`approval.created / approved / rejected`、`job.created / updated`、`artifact.quarantined / committed`、`agent.updated`、`grant.created / revoked`、`persona.updated / custom_saved / custom_deleted`、`trial.started / adopted / eliminated`、`memory.consolidated`、`duplex.created / duplex.closed / duplex.error`。

双工会话的细粒度输出（`output.*`、`input.sent` 等）不在全局 SSE 中，请订阅该会话的 `/stream` 或轮询 `/events`，避免大音频负载广播给所有控制台订阅者。

## 5. 安全与边界

- 后端默认绑定 `127.0.0.1`，无鉴权；不要通过 `0.0.0.0` 暴露到不可信网络。
- CORS 只放行本机回环来源与 Tauri 来源；不要在生产客户端里绕过此限制或用代理转发任意 Origin。
- `MAP_API_KEY` / `EMBEDDING_API_KEY` 只存在后端环境变量中，客户端不应接触。
- 外部客户端若需要流式对话（chat 模式 token 增量），当前只有请求/响应 `POST /api/chief/chat` 与双工 `output.text` 流；后续如提供 chat SSE 会在此文档更新。

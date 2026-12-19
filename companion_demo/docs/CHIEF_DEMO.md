# 幕僚 · Chief of Staff — 智能体后端与开发者控制台

在原有 `companion_demo` 基础上增量实现的幕僚 **v0.3** 演示（对应技术方案 V3）：保留旧版陪伴 Demo（`/` 与原有接口）全部兼容，新增 `/chief` 开发者控制台与 `/api/chief/*`、内置 A2A v1.0 演示智能体、标准人格协议 `chief.persona/v1` 与 Realtime `audio/video` 双工。

> 版本：`v0.3`（接口 `/api/chief/health` 返回 `version=0.3.0`、`version_label=v0.3`）。
>
> **前端定位**：本仓库的 `/chief`、`/chief/debug` 与旧版 `/` 全部属于**开发者控制台**，不是用户级产品界面；真正的用户级前端/客户端是外部程序，通过本后端的 HTTP / SSE 接口接入——契约见 [CLIENT_API.md](CLIENT_API.md) 或 `GET /api/chief/client-contract`。后端 CORS 默认放行本机回环来源与 Tauri 来源。

## 1. 已实现范围

| 模块 | 实现 |
| --- | --- |
| 远程主模型 | `MiniCPM-o-4.5-Realtime`（ModelBest MAP）WebSocket：`mode=chat` 文本流 + `mode=audio` / `mode=video` 全双工；零第三方依赖的最小 RFC 6455 客户端 |
| 远程 Embedding | OpenAI 兼容 `/v1/embeddings` 适配器（默认推荐 `Qwen/Qwen3-Embedding-0.6B`，备选 `BAAI/bge-m3`）；密钥只读环境变量 |
| 本地化扩展 | 同一 Embedding 契约支持 `remote_openai` / `local_openai` 切换；签名变化自动重建本地向量索引 |
| 人格标准协议 | `chief.persona/v1` JSON 协议 + JSON Schema；内置示例文件（林砚 / 阿豆 / 陈默）与 `data/personas/*.persona.json` 自定义目录；支持 API 校验、创建/更新/删除、导入导出；`PromptPersonaEngine` 为当前引擎，`Persona Vector` 预留 |
| 实时双工 | 会话管理（audio ≤600s / video ≤300s）、客户端可控输入开关（audio / video / force_listen / max_slice_nums）、流式输入（PCM f32le 16kHz、JPEG 视频帧）、输出事件（listen / text / audio 24kHz f32le）与 SSE/轮询接口；Mock 模式提供确定性模拟双工 |
| 试聘隔离 | 独立 `session_id` 与临时会话；不立项、不检索/写入长期记忆；录用切换当前人格；淘汰级联删除会话消息 |
| 任务状态机 | 双通道意图路由（接话 / 立项）、`PLANNING → AWAITING_APPROVAL → RUNNING → WAITING_* → VERIFYING → COMPLETED`，后台线程执行、可取消 |
| 权限与审批 | 能力清单 L0–L4；外部调研 L2 首次/载荷变化需知情审批；Grant 粒度 = Agent + Skill；L3 默认拒绝仅建议 |
| A2A 连接层 | Agent Card 登记与校验（仅 JSONRPC + A2A v1.0）、哈希钉住与变更撤销授权、`SendMessage` / `GetTask` / `CancelTask`、8 个 `TaskState` 全映射、未知状态失败关闭 |
| 出站闸门 | 载荷白名单重构（仅 `query / constraints / schemaVersion`）、手机号/邮箱/证件号/本地路径/密钥/金丝雀脱敏、载荷哈希、审批绑定 |
| 结果隔离区 | 外部 Artifact 统一存为 `UNTRUSTED_EXTERNAL`，检测提示注入特征，不自动执行、不自动入长期记忆 |
| 审计 | `chief_egress_audit` 仅存元数据与哈希，哈希链可验证、可检出篡改 |
| 演示外部智能体 | 内置 `Research Agent（本地演示）` A2A JSON-RPC 服务（`/demo-agent/.well-known/agent-card.json`、`/demo-a2a`），走真实注册/审批/出站/回收链路，内容明确标注为模拟数据 |
| 开发者控制台 | `/chief`：对话与任务、实时双工、任务与审批、人格试聘与自定义人格编辑器、A2A 连接、记忆与模型；SSE 实时刷新 + 轮询兜底 |

## 2. 快速开始

环境要求：Python 3.10+，无额外 pip 依赖。

### 2.1 远程模式（MiniCPM-o-4.5-Realtime + 远程 Embedding）

1. 准备 Key（**不要把 Key 提交到仓库或发到聊天/日志**）：

```powershell
cd companion_demo
Copy-Item .env.example .env
# 编辑 .env：
#   MAP_API_KEY=你的 ModelBest MAP Key（国内服务 api.modelbest.cn）
#   EMBEDDING_API_KEY=你的 Embedding API Key（如硅基流动 SiliconFlow；也可用 SILICONFLOW_API_KEY）
```

也可以不建 `.env`，直接设置当前会话环境变量：`$env:MAP_API_KEY="..."`、`$env:EMBEDDING_API_KEY="..."`。系统只读取变量，不回显、不写入数据库或页面。

2. 启动：

```powershell
python run_chief.py
```

默认读取 `config/chief.json`，打开 `http://127.0.0.1:8765/chief`。旧版控制台仍在 `http://127.0.0.1:8765/`。

### 2.2 零 Key 本地 Mock 模式（界面与流程演示）

```powershell
python run_chief.py --mock
# 或：python run_chief.py --config config/chief.mock.json
```

Mock 模式使用 `ChiefMockAdapter` 与零下载哈希向量；任务、审批、A2A、审计、试聘流程与远程模式完全一致。重置演示数据：`python run_chief.py --mock --reset --no-browser`。

## 3. 主模型：远程 MiniCPM-o-4.5-Realtime

依据官方 Realtime API 概览核对（2026-12-19）：

- 端点：`wss://api.modelbest.cn/v1/realtime?mode=chat&model=MiniCPM-o-4.5-Realtime`
- 鉴权：WebSocket Upgrade 请求头 `Authorization: Bearer <MAP_API_KEY>`
- 流程：`session.queue_done` → 发送 `session.init {payload:{}}` → `session.created` → 发送 `input.append {messages, streaming:true, generation:{max_new_tokens,length_penalty}, tts:{enabled:false}}` → 流式 `response.output.delta (kind=text)` → `response.done` → `session.close`

实现文件：

- `companion/ws_client.py`：标准库 RFC 6455 客户端（握手、掩码帧、分片、ping/pong、close、取消与超时）
- `companion/remote_model.py`：`MiniCPMRealtimeAdapter`，实现与现有模型适配器一致的 `stream(messages, context, cancel_event)`；实时与离线记忆整理共用 chat 模式（`offline` 覆盖 `max_tokens` 等配置）
- `companion/model_adapters.py`：`model.provider = "minicpm_realtime"` 时构建该适配器

配置（`config/chief.json`）：

```json
{
  "model": {
    "provider": "minicpm_realtime",
    "realtime": {
      "ws_url": "wss://api.modelbest.cn/v1/realtime?mode=chat&model=MiniCPM-o-4.5-Realtime",
      "model": "MiniCPM-o-4.5-Realtime",
      "api_key_env": "MAP_API_KEY",
      "timeout_seconds": 120,
      "max_queue_wait_seconds": 180,
      "max_tokens": 700
    }
  }
}
```

说明与边界：

- `mode=chat`（文本对话）与 `mode=audio` / `mode=video`（全双工）均已实现；双工协议与客户端流式输入接口见 5.4 节。
- 公共状态与日志只暴露 `api_key_configured` 与 `api_key_env`（变量名），不暴露明文；密钥解析来源支持 `MAP_API_KEY → MINICPM_API_KEY → CPM_API_KEY`。
- 排队事件会被吸收；超过 `max_queue_wait_seconds` 或超时都会以明确错误返回控制台并写入会话失败提示，不静默假成功。
- 上游返回 `audio/video` 双工时，输出音频为 **24 kHz 单声道 float32 小端 PCM 的 base64**（`response.output.delta.kind=audio`）。

## 4. Embedding 选型与本地部署扩展

### 4.1 推荐

| 场景 | 模型 | 理由 |
| --- | --- | --- |
| 远程默认（推荐） | **`Qwen/Qwen3-Embedding-0.6B`**（硅基流动等） | Apache-2.0；1024 维、32K 上下文、100+ 语种；中文语义与长文本强；0.6B 体量后续本地部署成本低；平台提供 OpenAI 兼容 `/v1/embeddings` |
| 远程备选 | `BAAI/bge-m3` | 1024 维、8K 上下文、MIT；中文检索生态成熟，平台覆盖广；稠密向量与现有余弦索引直接兼容 |

> 内存记忆语料以中文短文本为主，搭配本地/未来 FTS 关键词召回时，Qwen3-Embedding-0.6B 的效果与体量最均衡。换模型时向量空间不同，**必须重建索引**；现有 `MemoryStore` 会因签名变化自动全量重建。

### 4.2 当前远程配置（`config/chief.json`）

```json
{
  "memory": {
    "embedding": {
      "provider": "remote_openai",
      "base_url": "https://api.siliconflow.cn/v1",
      "embed_path": "/embeddings",
      "model": "Qwen/Qwen3-Embedding-0.6B",
      "api_key_env": ["EMBEDDING_API_KEY", "SILICONFLOW_API_KEY"],
      "dimension": 0,
      "timeout_seconds": 30,
      "batch_size": 16,
      "max_retries": 1
    }
  }
}
```

- 请求体：`{"model", "input": [...], "encoding_format": "float"}`；`Authorization: Bearer <key>`；`dimension=0` 表示首次调用自动探测（Qwen3-Embedding-0.6B 为 1024）。
- 密钥环境变量按 `api_key_env` 列表依次读取，默认兼容 `EMBEDDING_API_KEY`、`SILICONFLOW_API_KEY`；元数据只暴露 `api_key_configured / api_key_source(变量名)`。
- 429/5xx/网络瞬时错误最多重试 `max_retries` 次；失败会返回清晰的 `EmbeddingBackendError`，不会悄悄换用哈希向量（避免向量空间混用）。

### 4.3 后续切本地部署（零代码改动）

只需把配置改成：

```json
{
  "memory": {
    "embedding": {
      "provider": "local_openai",
      "base_url": "http://127.0.0.1:8001/v1",
      "embed_path": "/embeddings",
      "model": "Qwen/Qwen3-Embedding-0.6B",
      "api_key_env": [],
      "dimension": 0,
      "batch_size": 32
    }
  }
}
```

本地用 vLLM / SGLang / llama.cpp / Ollama / Xinference 等同形状服务暴露 `/v1/embeddings` 即可。`provider` 别名：`remote_openai` / `siliconflow`（远程），`local_openai` / `local`（本地），`openai_compatible`（按 `base_url` 主机自动判断本地/远程），`hash`（零下载兜底）。`signature = mode:model@endpoint`，切换时自动重建索引，可通过 `POST /api/chief/system/probe` 在开发者页做一次真实连接检查（返回维度/模型）。

## 5. 人格标准协议（chief.persona/v1）与实时双工

V0.3 把人格从内置代码提升为**可校验、可导入导出、可热加载的 JSON 标准协议**，方便其他人独立开发与分发。协议定义见 `personas/persona.schema.json`，内置示例见 `personas/linyan.persona.json`、`adou.persona.json`、`chenmo.persona.json`。

### 5.1 标准格式

```json
{
  "schema": "chief.persona/v1",
  "id": "analyst",
  "name": "分析员",
  "version": "1.0.0",
  "profile": {
    "mbti": "INTJ",
    "archetype": "严谨型",
    "tagline": "先看数据，再下判断。",
    "traits": ["冷静", "克制", "结构化"],
    "strengths": ["结构化输出", "会议纪要", "查证与核对"],
    "shortcomings": ["不会寒暄，情绪价值低"],
    "capability_matrix": { "结构化输出": 9, "会议纪要": 8 }
  },
  "communication": {
    "tone": "严谨、简洁、就事论事",
    "language": "zh-CN",
    "style_samples": ["结论先给，理由三条，剩下的你自己判断。"],
    "rules": ["先给结论，再给不超过三条关键理由。", "不确定就直说，不编造来源。"]
  },
  "capabilities": {
    "tags": ["项目管理", "资料检索"],
    "tools": ["local.summarize", "local.organize", "local.commit", "external.research"]
  },
  "engine": { "type": "prompt", "persona_vector_id": null },
  "presentation": { "color": "#2e6da4" },
  "metadata": { "author": "your-name", "description": "自定义人格示例", "license": "MIT" },
  "extensions": {}
}
```

| 区块 | 必填 | 关键字段与约束 |
| --- | --- | --- |
| 顶层 | 是 | `schema` 固定 `chief.persona/v1`；`id` 为 `^[a-z][a-z0-9_-]{1,47}$`（内置 `linyan/adou/chenmo` 保留）；`name` 1–32 字；`version` ≤24；未知顶层字段会被拒绝（扩展请放 `extensions`） |
| `profile` | 是 | `archetype` 1–24、`tagline` 1–120、`traits` 1–12 项、`strengths` 1–12 项、`shortcomings` 1–12 项；`mbti` 可选；`capability_matrix` 为 0–10 分数字典 |
| `communication` | 是 | `tone` 1–80、`style_samples` 1–8 条（每条 ≤200 字）、`rules` 最多 20 条；`language` 默认 `zh-CN` |
| `capabilities` | 是 | `tools` 至少 1 项且只能从 `local.organize / local.summarize / local.commit / external.research` 选择（L3 外部副作用能力不可写入人格白名单）；`tags` 最多 16 项 |
| `engine` | 是 | V0.3 仅支持 `type="prompt"`；`persona_vector_id` 为后续向量引擎预留；`vector` 引擎会被校验器明确拒绝 |
| `presentation` | 否 | `color` 为 `#RRGGBB`，默认 `#2e6da4` |
| `metadata` / `extensions` | 否 | 自由 JSON 对象，供第三方工具携带作者、许可、主页或扩展字段；内核忽略未知内容 |

### 5.2 自定义与分发方式

1. **文件投放（热加载）**：把 `<id>.persona.json` 放入 `chief.persona_dir`（默认 `data/personas/`，已在 `.gitignore`）。无需重启，`GET /api/chief/personas` 会列出；无效文件不加载并在 `invalid_custom` 中报告文件名与错误列表。
2. **API 管理**：`POST /api/chief/personas/validate` 只校验、`POST /api/chief/personas` 新建/覆盖自定义人格、`PUT /api/chief/personas/{id}` 更新、`DELETE /api/chief/personas/{id}` 删除、`GET /api/chief/personas/{id}` 导出标准 JSON、`GET /api/chief/personas/schema` 获取 JSON Schema 与示例。
3. **控制台**：`/chief` 的「人格试聘」页提供 JSON 编辑器、模板载入、文件导入、协议校验、保存、编辑、删除；内置人格只读，可“查看 / 另存 JSON”为新的自定义人格。
4. **复用**：保存后的自定义人格可以立即设为当前、发起试聘/录用，并自动用于对话、任务规划/成稿与实时双工系统提示词。删除当前启用的自定义人格时自动回退默认人格 `linyan`；内置人格不可修改或删除。

### 5.3 引擎与试聘

- `PromptPersonaEngine` 根据标准协议字段编译系统提示词；后续接 `Persona Vector` 只需实现新 `PersonaEngine` 并在 `build_persona_engine()` 注册，注册表、试聘、任务、A2A、双工与记忆均无需修改。
- 试聘：`POST /api/chief/personas/trials {persona_id}` → `POST /api/chief/chat {session_id: trial_id}`；试聘强制只走对话通道，不立项、不检索/写入长期记忆；`adopt` 录用为当前人格；`eliminate` 级联删除试聘会话消息。`persona delta` 当前不在 V0.3 实现范围内。

### 5.4 实时双工：MiniCPM-o-4.5-Realtime audio / video

协议依据官方 Realtime API 概览（2026-12-19 核对）：

- 端点：`wss://api.modelbest.cn/v1/realtime?mode={audio|video}&model=MiniCPM-o-4.5-Realtime`（`model.duplex.ws_url_template`）
- 鉴权：与 chat 相同，WebSocket Upgrade 头 `Authorization: Bearer <MAP_API_KEY>`
- 建链：`session.queued/queue_update/queue_done` → `session.init {system_prompt, config:{generate_audio, tts_enabled, length_penalty}, voice?}` → `session.created`
- 持续上行：`input.append {audio?, video_frames?, force_listen?, max_slice_nums?}`
  - `audio`：base64 的 **16 kHz 单声道 float32 小端 PCM**（主要输入）
  - `video_frames`：base64 JPEG 数组，仅 `mode=video`（官方能力最高 10fps、`max_slice_nums` 1–9）
  - `force_listen`：强制本轮只监听；后端另提供持久开关
- 持续下行：`response.output.delta` 的 `kind` 为 `listen` / `text` / `audio`；`audio` 为 base64 的 **24 kHz 单声道 float32 小端 PCM**；`session.closed` 结束
- 时长限制：官方单会话上限 audio 600 秒、video 300 秒（后端按 `model.duplex.audio_max_seconds/video_max_seconds` 与请求 `duration_seconds` 取较小值）。`auto_continue` 默认 `true`：本地计时到点或上游到上限关闭时，自动关闭旧连接并重建新的上游会话（本地 session 不变、状态经 `reconnecting` 回到 `active`、`rotation_count` 递增），持续对话不中断；新上游会话不保留旧上下文。传 `auto_continue:false` 时到期按 `close_reason=duration_limit` 关闭

后端实现：

- `companion/duplex.py`：`MiniCPMDuplexTransport`（持久 WebSocket、初始化、读线程、发送锁、关闭）与 `MockDuplexTransport`（零 Key 模拟双工，所有输出事件标记 `mock:true`，返回可解码的 24kHz f32le 音调 PCM）
- `companion/chief_duplex_core.py` / `chief_duplex_input.py`：会话状态、输入开关、输入缓冲、按 `flush_interval_ms` 合并 `input.append`、事件环（每会话最多 1500 条）、SSE 订阅、持久化与历史查询

#### 客户端接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/chief/realtime/capabilities` | 模式、传输、采样格式、时长上限、端点列表 |
| `POST` | `/api/chief/realtime/sessions` | 创建会话：`{mode:"audio"|"video", persona_id?, inputs:{audio?,video?}, config:{generate_audio?,tts_enabled?,length_penalty?,max_slice_nums?,force_listen?}, outputs:{audio?}, duration_seconds?, auto_continue?, voice?:{ref_audio_base64?,tts_ref_audio_base64?}, system_prompt?}` → 201 `{session}` |
| `PATCH` | `/api/chief/realtime/sessions/{id}/inputs` | **运行时开关**：`{audio?, video?, force_listen?, max_slice_nums?}`；关闭 audio/video 会丢弃已排队数据；audio 模式禁止打开 video；可将输入全部关闭以暂停 |
| `POST` | `/api/chief/realtime/sessions/{id}/input/audio` | 追加音频流片段：`{audio:"<base64 f32le PCM 16k mono>", sample_rate?:16000, channels?:1, dtype?:"float32", force_listen?}`；≤512 KiB/次；解码字节数必须是 4 的倍数 |
| `POST` | `/api/chief/realtime/sessions/{id}/input/video` | 追加视频帧：`{video_frames:["<base64 JPEG>", ...], frame?: "<base64 JPEG>", force_listen?}`；单次 1–8 帧；每帧 ≤2 MiB；校验 JPEG 魔数 |
| `POST` | `/api/chief/realtime/sessions/{id}/input/append` | 与官方 `input.append.input` 同形：`{audio?, video_frames?, force_listen?, max_slice_nums?}`，推荐音视频对齐时使用 |
| `GET` | `/api/chief/realtime/sessions/{id}/events?after=0&limit=200` | 轮询会话事件（`seq` 单调递增） |
| `GET` | `/api/chief/realtime/sessions/{id}/stream?after=0` | 会话 SSE 事件流（支持 `Last-Event-ID`），收到 `closed` 事件后服务端结束响应 |
| `GET` | `/api/chief/realtime/sessions[/{id}]` | 会话快照/列表（状态、inputs、config、统计、transcript、pending） |
| `POST` | `/api/chief/realtime/sessions/{id}/close` | `{reason?}` 主动关闭（发送 `session.close` 并落库） |

输入开关语义：

- 关闭的输入在 HTTP 层即被丢弃并返回 `{accepted:false, dropped:true, reason:"audio_input_disabled"|"video_input_disabled"}`，会话 `stats.audio_chunks_dropped / video_frames_dropped` 计数，不会触发上游错误。
- 写入线程按约 **1 秒音频窗口**（`model.duplex.audio_window_seconds=1.0`，16,000 个 float32 = 64,000 字节）合并待发数据后才发一次 `input.append`（部分窗口等待超过 `audio_partial_flush_seconds=1.0s` 也会发出；真实上游受 `audio_min_interval_ms=850` 最小间隔约束）。这是必须的：MiniCPM-o 4.5 全双工按 1 秒时间片推进，**每个 `input.append` 对应模型前进一步**；若把 100ms 麦克风碎片逐个上行（10 次/秒），步数/KV 会快速消耗并在数秒后被远端断开。后端统一合并：100ms 麦克风分片、模拟流、外部客户端的任意分片都会先进入缓冲，攒够 1 秒才上行一次。
- **每次 `input.append` 必带 audio（视频断线根因）**：官方 MAP 全双工后端要求 `input.append.input.audio` 非空，无音频的帧/控制 append 会被抛 `full_duplex input requires audio` 并以 `session.closed {reason:"backend_error"}` 断开（本地日志在视频会话中多次出现该 `backend_error`）。因此 video 帧**只随音频窗口发送**，每个窗口只取最新 `video_frames_per_window=1` 帧（旧帧丢弃计入 `video_frames_dropped`）；`force_listen` 也只在音频窗口里携带；如果只开了摄像头/或 `force_listen` 而没有麦克风音频，等待 1 秒后写入线程生成 1s 静音窗口承载（`input.sent.silent=true`，`stats.silence_windows_sent` 计数）。同时 API 强制 `video` 输入依赖 `audio`：创建 `video` 通道必须含 `audio:true`；关闭 `audio` 前必须先关闭 `video`；`PATCH {"audio":true,"video":true}` 按整体结果原子校验。相机默认 **1000ms 一帧（约 1 fps）**，与官方全双工示例一致。
- 会话事件：`queue`、`session.created`、`input.sent`、`inputs.updated`、`output.listen`、`output.text`、`output.audio`（含 `encoding/dtype/endian/sample_rate=24000/channels=1/bytes`）、`reconnecting`、`session.recreated`、`error`、`closed`；Mock 输出带 `mock:true`。
- **上游异常断开、发送失败与自动重连**：双工进行中若上游 WebSocket 被远端关闭/异常断开，或写入线程发送 `input.append` 失败（例如远端读得慢造成背压），统一走重连路径而不是把本地会话判死：后端会把异常 reason 规整为简短描述（`<binary N bytes>` / `<non-text reason N bytes>`）而不会把原始二进制塞进日志/界面；本地会话 ID 保持不变，状态转 `reconnecting` 并发布 `reconnecting` 事件，按 `model.duplex.reconnect_delay_ms × 尝试次数` 退避最多重建 3 次上游会话（`reconnect_max_attempts`，可用 `auto_reconnect=false` 关闭）。重连期间客户端仍可继续 `input/append`（在缓冲区排队），重建成功后发布 `session.recreated`、状态回到 `active`，排队输入继续上行，并重新开始本地时长计时。重建失败或关闭重连时：普通远端关闭只标记 `closed` + `close_reason=remote_closed` 并在 `close_detail` 保留简短原因，不伪造红色错误；只有重连耗尽/协议错误才进入 `error`。注意重建的是上游实时会话（新 `remote_session_id`），模型不会保留断开前的上下文，系统提示词与人格保持不变。
- **持续会话（auto_continue）**：默认 `auto_continue=true`，`duration_seconds` 缺省为 600s（audio）/300s（video）。到点时不关闭本地会话，而是自动轮换一个新的上游会话：发布 `reconnecting`（`rotating:true, kind:"duration_limit"`）→ 重建 → `session.recreated`（`rotated:true, reason:"duration_limit"`），`rotation_count` 递增，客户端无需重建。传 `auto_continue:false` 可恢复“到点 `closed(reason=duration_limit)`”的行为。控制台创建表单默认勾选「自动续接」，单段时长默认 600s / 300s。
- **WebSocket 读写解耦与帧边界保护**：`ws_client.py` 使用非阻塞 socket + `select` 读超时，发送走独立超时（默认 60s，`model.duplex.send_timeout_seconds`）；读线程不再修改共享 socket 超时，避免远端短时背压时 `sendall` 被 0.25s 读超时误杀（本地日志曾出现 `发送 input.append 失败：The write operation timed out`）。另外，读循环传入的 0.5s `deadline` 只约束“下一条消息开始前”的空闲等待：一旦读到帧头，整帧（含 115–190KB 的大音频输出帧及分片续帧）按 `frame_timeout_seconds=60s` 读完；旧实现会在帧中间抛出 `WebSocketTimeout` 并继续读，导致字节流失步、剩余音频负载被误解析为关闭帧（现象：不输出时不断开，模型输出音频/文字时频繁出现异常关闭码 18753/28481 并触发重连）。连接超时默认 30s、队列等待上限 240s。
- **避免上游会话泄漏**：控制台约定同一时间只保留一个活动双工会话——创建新会话或切换到其它会话前会先关闭其它 `active/reconnecting` 会话；页面刷新/卸载时用 `fetch(keepalive)` 关闭当前会话；后端关闭（Ctrl+C）时也会对所有未结束会话发送 `session.close`，避免历史连接占用上游并发配额。外部客户端批量创建会话时仍可直接使用 API（后端不强制单会话）。

示例（Python 客户端最小流式喂数据）：

```python
import base64, json, struct, urllib.request

BASE = "http://127.0.0.1:8765"
def call(method, path, body=None):
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))

session = call("POST", "/api/chief/realtime/sessions", {
    "mode": "video", "inputs": {"audio": True, "video": True},
    "config": {"generate_audio": True, "tts_enabled": True, "max_slice_nums": 1},
    "duration_seconds": 300, "auto_continue": True,
})["session"]
sid = session["id"]
# 100ms 静音：16kHz 单声道 float32 小端 PCM = 1600 个 float = 6400 字节
pcm = base64.b64encode(struct.pack("<1600f", *([0.0] * 1600))).decode()
call("POST", f"/api/chief/realtime/sessions/{sid}/input/audio", {"audio": pcm})
call("PATCH", f"/api/chief/realtime/sessions/{sid}/inputs", {"video": False})  # 动态关闭视频输入
# 关闭输入后仍可查询事件或订阅 SSE：/api/chief/realtime/sessions/{sid}/stream
call("POST", f"/api/chief/realtime/sessions/{sid}/close", {"reason": "user_stop"})
```

开发者控制台「实时双工」页提供创建表单、运行中开关（音频/视频/`force_listen`/`max_slice_nums`）、**真实设备采集（打开/停止麦克风、摄像头、屏幕共享帧，带本地预览与采集统计）**、模拟音频/视频流、单次追加、实时事件列表、文本输出、可选 24kHz PCM 播放与最近会话切换。**通道由先打开的传感器决定**：顶部采集栏在无会话时也可点击——先开麦克风自动创建 `audio` 通道（仅音频）；先开摄像头/屏幕自动创建 `video` 通道（`inputs:{audio:true,video:true}`，并自动尝试打开麦克风，失败时由后端静音窗口承载画面）；已有 audio 通道时点摄像头会提示先关闭会话，不会中途把通道切成 video；video 通道下音频输入开关锁定为开启（官方协议要求）。真实采集说明：麦克风通过 `getUserMedia` 采集并按浏览器 `AudioContext` 采样率重采样为 16kHz 单声道 float32 PCM（页面按 100ms 分片上传，后端合并为约 1 秒窗口后再发上游）→ `input/append`；摄像头 `getUserMedia` / 屏幕 `getDisplayMedia` 按可调间隔（**默认 1000ms，约 1 fps**）与宽度（默认 320px）绘制到 Canvas 后导出 JPEG → `input/append`（后端每个 1s 音频窗口只携带最新 1 帧）；关闭输入开关/切换会话/关闭会话/页面卸载会自动停止采集并释放设备。媒体采集需要 `localhost`/HTTPS 与浏览器授权。Mock 模式的输出明确标注“Mock 模拟双工”，真实质量需配置 `MAP_API_KEY` 后对接官方端点验证。

## 6. 任务、审批与 A2A 流程

1. `POST /api/chief/chat`：启发式意图路由（可 `force_channel` 指定）→ 接话走实时回复；立项进入任务状态机。
2. 规划：模型输出结构化 JSON 计划（失败时回退到确定性模板，`planner_source` 标注 `model` / `fallback`）；校验能力白名单。
3. 外部调研步骤：从注册表按 skill 选择 Agent → Egress Gate 生成最小载荷、脱敏、哈希 → 无有效 Grant 时创建审批（`AWAITING_APPROVAL`），不派发。
4. `POST /api/chief/approvals/{id}/approve`：记录同意 + 30 天 Grant → 后台派发：`SendMessage`（新 `contextId`/`messageId`、`returnImmediately=true`）→ `GetTask` 轮询 → 8 个 `TaskState` 映射；未知状态 `PROTOCOL_ERROR` 失败关闭。拒绝 → `GATE_DENIED`。
5. `COMPLETED`：Artifact 进入结果隔离区（类型/大小校验、注入特征检测、`UNTRUSTED_EXTERNAL` 标注）→ 本地面板成稿（明确把外部资料当数据而非指令）→ 写入 `data/chief/幕僚交付-<task>.md` → 汇报进主会话。外部结果不自动写长期记忆。
6. 审计：`awaiting_approval / allow / deny` 全量记录元数据、载荷哈希、脱敏命中与哈希链；`GET /api/chief/audit` 返回链校验结果。

内置演示 Research Agent 为本地模拟服务：跳过真实联网，只返回明确标注“演示数据”的 Markdown 摘要；它用于验证 A2A 协议与安全边界，不代表真实调研质量。

尚未在 v0.3 实现（V3 文档中已设计，留待后续）：浏览器/GUI Worker 适配器（豆包等低信任通道）、`SendStreamingMessage`/`SubscribeToTask`/push、A2A 入站服务、Persona Vector 引擎与 persona delta、真正的桌面壳与本地模型部署。

## 7. 开发者控制台

`/chief` 单页八个页签（顶栏显示实现版本 v0.3；统一主题与交互风格）：

- **对话与任务**：主会话、意图路由/命中记忆侧栏、示例问题（含本地立项与 A2A 调研立项）、通道强制。
- **实时双工**：创建 audio/video 会话；运行中开关音频/视频/`force_listen`/`max_slice_nums`；模拟音频/视频流式输入与单次追加；实时事件流、文本输出、可选音频播放、最近会话。
- **任务与审批**：任务列表、步骤状态机、出站载荷预览与批准/拒绝、ExternalJob 进度与 `NEEDS_INPUT` 补充、产物与隔离区、最终结果、取消。
- **人格试聘**：候选人卡片（内置/自定义标识）、设为当前、发起试聘、独立试聘会话对话、录用/淘汰；自定义人格 JSON 编辑器（模板、文件导入、校验、保存、编辑、删除）。
- **A2A 连接**：Agent 卡片（接口、哈希、skills、授权）、登记 Agent Card、Grants（可撤销）、ExternalJob、出站审计链。
- **记忆与模型**：模型/Embedding 配置与 Key 状态、Embedding 连接检查、选型说明、记忆检索、离线整理、长期记忆列表。
- **后台调试台（DEV，页签 07）**：Duplex 会话控制、麦克风/摄像头/屏幕共享/模拟流/手动输入、原始事件与全局事件、HTTP 回放；详见 7.1。
- **主动侦测测试（LAB，页签 08）**：按演示剧本五幕回放实时双工感知时间线，在检测点调用当前模型判定行为是否被侦测并评分（入座唤醒 / 中途打断 / 屏幕停滞 / 指代消解 / 离开休眠）；支持可调倍速回放、整场一键检测、可选附加画面、检测记录持久化与回看；详见 7.2 与 [ProactiveLab.md](ProactiveLab.md)。
- 顶部状态条：模型 / Embedding / 人格 / SSE；SSE 实时刷新任务、审批、Job、审计、试聘与记忆，断开时自动轮询兜底。

### 7.1 后台调试台（同一页面的「后台调试台」页签，`/chief#debug` / `/chief/debug`）

面向内部联调的开发者页签（左侧导航 07，非用户级界面），**与主控制台同一 HTML 页面、同一浅色主题、共享同一个 `/api/chief/stream` SSE 连接**，样式与控件统一在 `web/chief.css` 中；`/chief/debug` 是同一页面的别名路径，打开后自动切到该页签。集中提供原始输入与协议级观察能力：

- **双工会话**：创建 audio/video 会话（含 system_prompt 追加、voice 参考音频、length_penalty、force_listen 等），查看会话快照与原始统计，切换历史会话。
- **各种输入采集**：浏览器麦克风（`getUserMedia` → 重采样到 16kHz 单声道 float32 PCM → base64 → `/input/append`）、摄像头（`getUserMedia` → Canvas → JPEG）、屏幕共享帧（`getDisplayMedia` → JPEG）；可调分片毫秒数、帧间隔、JPEG 宽度/质量；同时提供模拟音频/视频流、单次追加 `audio(+video)`、手动 base64 音频、手动选择 JPEG 文件（≤8 帧）。
- **原始流式数据**：实时开关 `audio/video/force_listen/max_slice_nums`；`output.text` 累积；`input.sent / output.listen / output.text / output.audio / error / closed` 原始事件列表（类型筛选、文本过滤、暂停、清空、导出 JSON、展开 raw JSON）；手动轮询 `/events`；最近 500 条历史回放。
- **全局事件总线**：订阅 `/api/chief/stream` 查看任务/审批/Job/Agent/双工等所有后端事件（过滤、暂停、清空）。
- **原始 HTTP 调试器**：任意 method/path/JSON body 请求，支持 `{{session_id}}` 占位符与常用 endpoint preset（health、duplex capabilities、events、PATCH inputs、input/append、close、personas/schema、memory/search、audit、`/demo-a2a` SendMessage 等），展示状态码、耗时、content-type、字节数与格式化响应。
- 页面输入会写入滚动调试日志（`#dbg-input-log`），所有日志只在浏览器本地展示；媒体采集需要 localhost/HTTPS 与浏览器授权。

主要接口（均为 JSON，SSE 除外）：

| 分类 | 接口 |
| --- | --- |
| 总览 | `GET /api/chief/health`、`GET /api/chief/bootstrap`、`GET /api/chief/system/status`、`POST /api/chief/system/probe`、`GET /api/chief/stream` |
| 对话/人格 | `POST /api/chief/chat`、`GET /api/chief/personas`、`GET /api/chief/personas/schema`、`GET /api/chief/personas/{id}`、`POST /api/chief/personas`、`PUT|DELETE /api/chief/personas/{id}`、`POST /api/chief/personas/validate`、`POST /api/chief/personas/active`、`GET/POST /api/chief/personas/trials`、`POST /api/chief/personas/trials/{id}/adopt|eliminate`、`GET /api/chief/sessions/main`、`GET /api/chief/sessions/{id}/messages` |
| 实时双工 | `GET /api/chief/realtime/capabilities`、`GET/POST /api/chief/realtime/sessions`、`GET /api/chief/realtime/sessions/{id}`、`PATCH /api/chief/realtime/sessions/{id}/inputs`、`POST /api/chief/realtime/sessions/{id}/input/audio|video|append`、`GET /api/chief/realtime/sessions/{id}/events`、`GET /api/chief/realtime/sessions/{id}/stream`、`POST /api/chief/realtime/sessions/{id}/close` |
| 任务/审批 | `GET /api/chief/tasks`、`GET /api/chief/tasks/{id}`、`POST /api/chief/tasks/{id}/cancel`、`GET /api/chief/approvals`、`POST /api/chief/approvals/{id}/approve|reject` |
| A2A | `GET/POST /api/chief/agents`、`GET /api/chief/grants`、`POST /api/chief/grants/{id}/revoke`、`GET /api/chief/jobs`、`POST /api/chief/jobs/{id}/respond`、`GET /api/chief/audit`、`GET /api/chief/artifacts[/{id}]` |
| 记忆 | `GET /api/chief/memories`、`GET /api/chief/memory/status`、`POST /api/chief/memory/search`、`POST /api/chief/memory/consolidate` |
| 主动侦测 | `GET /api/chief/proactive/capabilities`、`GET /api/chief/proactive/scenarios`、`POST /api/chief/proactive/evaluate`、`POST /api/chief/proactive/run`、`GET /api/chief/proactive/runs`、`GET /api/chief/proactive/runs/{id}` |
| 演示 A2A 服务 | `GET /demo-agent/.well-known/agent-card.json`、`POST /demo-a2a`（JSON-RPC 2.0） |

### 7.2 实时双工主动侦测（页签 08，`/chief#proactive` / `/chief/proactive`）

面向“主动业务”能力验收的开发者页签，**在真实的实时双工会话过程中侦测主动行为**（不再以离线时间线回放为主流程）：

- **演绎环境**：点「▶ 开启实时双工并侦测」→ 创建 Chief 实时双工会话（`POST /api/chief/realtime/sessions`；`video` 模式 = 麦克风音频 + 摄像头/屏幕画面，`audio` 模式仅麦克风）→ 浏览器用 `getUserMedia` 采集麦克风并重采样为 16kHz 单声道 float32 PCM（100ms 分片 → `/input/append`）；`video` 模式下把摄像头（640 宽 JPEG）或屏幕共享（960 宽 JPEG，开启共享后优先）约 1 秒一帧写入同一会话（后端按 1 秒音频窗口合并后发往双工上游）。
- **实时感知信号（来自真实双工流）**：后端为每个活动双工会话挂一个轻量 watcher（`companion/chief_proactive_live.py`），在 `_flush_duplex_input` 实际上行窗口与 `_on_duplex_event` 输出事件上打点：音频 RMS 人声活动（`voiced` / `speech_onsets`）、**实时打断候选**（`barge_in_candidate` = 人声起始时秘书正在输出 text/audio）、画面哈希变化与**画面静止时长**（`still_seconds` / `frame_changes`，观察点 60s 与阈值 `still_threshold_seconds`）、秘书输出状态（`assistant_speaking` / `output_text_chunks`），以及真实事件时间线（`vad_speech_start` / `vad_speech_end` / `barge_in` / `frame_changed` / `frame_same` / `frame_still` / `speaking`）。
- **双工模型自身侦测（不另调模型）**：创建带 `proactive` 的双工会话时，后端把**主动行为规则**追加到双工会话 `system_prompt`（`_build_proactive_duplex_prompt`：优先级规则 + 场景规则 `live_prompt` + 阈值）。双工模型自己在实时音视频流中判断何时保持安静 / 主动开口，文本输出走 `output.text`、语音输出走 `output.audio`（**同一路语音、同一音色**，页面只播放 `output.audio`，不再使用浏览器 TTS，也不再并发调用独立文本模型，因此不会输出打架）。后端 watcher 只做**流上观察判定**（`companion/chief_proactive_live.py`）：把 `output.text/audio` 归并为 speech burst，区分“用户发言后的优先回应”（burst 起始距用户人声 ≤4s）与“模型主动开口”（此前无用户发言），对照当前场景/检查点期望（`speak` / `reply` / `quiet` / `sleep`）生成判定结果（`observer:true, source:"duplex_model_output", model.voice:"duplex_output.audio"`）。
- **优先级**：用户直接说话 / 提问 / 插话永远优先于主动侦测——系统提示要求“用户直接说话或插话时立刻停止输出并回应用户；用户说话期间不要抢话”；观察判定中用户发言后模型的新 burst 记为“用户优先交互”回应，**不计作主动侦测**，也不能满足等待中的主动开口检查；只有用户未直接交互时的模型开口才算主动触发。
- **观察窗口**：`manual_cue`（页面「✅ 我已完成该动作（开始判定）」）按当前场景/检查点期望启动观察：`speak`（等待模型在 `wait_timeout_seconds` 内主动开口，默认 12s）、`reply`（用户发言后等待模型回应）、`quiet`/`sleep`（在 `quiet_window_seconds` 内模型保持安静则通过，提前主动开口则 FAIL）；`barge_in` / `user_speech` 自动为第 2/4 幕启动 `reply` 观察；`still_watch`（60s）/`still_threshold` 自动为第 3 幕启动 `quiet` / `speak` 观察。观察超时则 FAIL；`observer` 结果仍用 `evaluate_detection` 判触发（`JSON 可解析` 不适用、`detected/behavior/action/proactive` 为核心，话术/证据/指代/脱敏/记忆要点为参考项 `advisories`）。`auto=false` 时只做手动 cue 观察。
- **页面操作**：A 区实时双工设置（模式 / 人格 / 场景 / 自动观察 / 等待响应 s / 安静观察 s / 静止阈值 s / 摄像头与屏幕预览 / ✅ 我已完成该动作 / `🔊 播放双工语音` 开关 / 结束会话）；B 区演绎脚本 + 当前提示 + 实时感知信号 chips + pending 观察 + 实时事件时间线；C 区观察判定结果卡（PASS/FAIL/自由、触发来源、双工模型自身输出标记、核心判定项、参考项、模型本次话语 `output.text`、证据、理由）；D 区最近检测记录（`chief_proactive_runs`，实时与离线同表）。
- **接口**：`GET /api/chief/proactive/live/{session_id}`、`POST /api/chief/proactive/live/{session_id}/start {scenario_id?, persona_id?, auto?, still_threshold_seconds?, wait_timeout_seconds?, quiet_window_seconds?, voice_rms?, use_memories?}`、`POST /api/chief/proactive/live/{session_id}/stop`、`POST /api/chief/proactive/live/{session_id}/cue {scenario_id?}`（`/evaluate` 为同义别名）；创建双工会话时传 `proactive:{scenario_id?, still_threshold_seconds?, auto?, ...}` 会同时注入主动规则到 system_prompt 并开启观察 watcher。
- **离线脚本自检（保留为 API）**：`POST /api/chief/proactive/evaluate`（单检测点，支持 `images:[{source:"camera"|"screen", data}]` ≤2 张或 `image` 单张）、`POST /api/chief/proactive/run`（整场）、`GET /api/chief/proactive/scenarios`、`GET /api/chief/proactive/runs[/{id}]` 仍保留，用于无麦克风/无摄像头的自动化回归与脚本化回放；页面 08 默认走实时双工通道。
- **音频输出**：页面只播放双工上游的 `output.audio`（24kHz 单声道 float32 PCM，轮询会话 `/events` 每 300ms 用 Web Audio 顺序播放），即双工模型自己的声音；`🔊 播放双工语音：开/关` 按钮控制播放/静音。不再使用浏览器 `speechSynthesis` 合成第二把声音——主动开口的文本与语音都来自同一个双工模型（`output.text` / `output.audio`），结果卡展示该次 burst 的 `output.text` 作为文字对照。
- **模型 provider 边界**：Chief 的双工通道（`/api/chief/realtime/sessions`）仅在 `provider=mock` 或 `minicpm_realtime` 下可用；`hackson`（N1X）配置下双工 transport 为 `unsupported`（既有 P2 限制），页面会提示开启失败——N1X 工作台当前是浏览器直连 N1X `/ws` 的实时双工，不在 Chief 双工 watcher 覆盖内。`--mock` 模式下双工上游为 `MockDuplexTransport`（第二轮输入起固定回显一段 mock 文本/音频），watcher 仍处理真实浏览器音频/画面信号并由双工模型自身输出触发观察判定，用于验证实时链路、优先级与页面；真实主动行为质量需接 `minicpm_realtime` 实测。
- **不影响的边界**：实时侦测不写入主会话消息、不读写长期记忆、不改变当前人格；记录写入 `chief_proactive_runs` 并发布全局 SSE `proactive.evaluated`（`live:true`）与会话事件 `proactive.detected`。

## 8. 测试

```powershell
cd companion_demo
python -m unittest discover -s tests -q
```

新增测试：`test_ws_remote.py`（本地假 WebSocket 服务验证 MAP Realtime chat 协议、鉴权头、流式/非流式、错误、取消）、`test_embeddings_remote.py`（远程/本地 Embedding 契约、Key 环境变量、重试、签名切换重建）、`test_a2a.py`（8 状态映射、Card 校验、脱敏、注入检测、演示 Agent 生命周期）、`test_chief_api.py`（页面/引导、提示词人格与试聘隔离、本地任务、审批拒绝/批准/Grant 复用、金丝雀脱敏、审计链篡改检测、记忆检索整理）、`test_chief_a2a.py`（外部提示注入隔离、未知状态失败关闭、出站载荷无金丝雀、Card 变更撤销 Grant、JSON-RPC 取消/错误）、`test_persona_protocol.py`（标准协议校验、自定义人格 CRUD/热加载/试聘/删除回退、内置只读）、`test_duplex_realtime.py`（双工会话、流式音频/视频输入、输入开关与丢弃、SSE 事件、校验与关闭、1 秒窗口合并、断线与发送失败自动重连、auto_continue 到点续接/关闭、视频帧必带音频/静音承载/视频依赖音频校验）、`test_duplex_transport.py`（假 WebSocket 验证 mode=audio/video 握手、session.init、input.append、output delta 与错误、慢读背压下大包发送不超时、分段到达的大输出帧不误判关闭）。原有 49 个测试保持通过，**总计 105 个测试**（含外部客户端接入契约、本机 CORS 预检、双工断线/发送失败自动重连、到点自动续接上游会话、1 秒音频窗口合并、视频帧必随音频发送与依赖校验、慢读背压下发送不超时、大输出帧跨 0.5s 到达不丢帧边界/不误判关闭、异常关闭帧规整与连接中断噪音抑制）。

## 9. 配置项速查（`config/chief.json`）

| 键 | 说明 |
| --- | --- |
| `model.provider` | `minicpm_realtime`（远程）或 `mock`（零 Key） |
| `model.realtime.api_key_env` | 模型 Key 环境变量名，默认 `MAP_API_KEY` |
| `memory.embedding.provider` | `remote_openai` / `local_openai` / `openai_compatible` / `hash` |
| `memory.embedding.api_key_env` | 可为字符串或数组，默认兼容 `EMBEDDING_API_KEY`、`SILICONFLOW_API_KEY` |
| `chief.external_poll_interval_ms` | `GetTask` 轮询间隔（默认 400ms 远程；Mock 100ms） |
| `chief.external_timeout_seconds` | 单个外部任务超时（超时尽力 `CancelTask` 并转 `TIMED_OUT`） |
| `chief.approval_ttl_seconds` | 审批有效期（默认 24 小时） |
| `chief.demo_agent_enabled` | 是否自动登记本地演示 Research Agent |
| `chief.persona_dir` | 自定义人格目录（默认 `data/personas`，`*.persona.json` 热加载） |
| `chief.data_dir` | 本地交付产物目录（默认 `data/chief`，已在 `.gitignore`） |
| `chief.seed_memories` | 首次空库时写入 4 条幕僚演示记忆 |
| `model.duplex.ws_url_template` | 双工 WebSocket 模板，`{mode}` 替换为 `audio` / `video` |
| `model.duplex.flush_interval_ms` | 写入线程检查/合并缓冲的间隔（默认 120ms） |
| `model.duplex.connect_timeout_seconds` / `max_queue_wait_seconds` | 连接/初始化超时（默认 30s）与排队等待上限（默认 240s） |
| `model.duplex.send_timeout_seconds` / `frame_timeout_seconds` | WebSocket 单次发送超时与单帧读取上限（默认均 60s；0.5s 空闲超时只约束新消息开始，不打断帧中途读取） |
| `model.duplex.audio_window_seconds` / `audio_partial_flush_seconds` / `audio_min_interval_ms` | 上行音频按约 1s 窗口合并为一次 `input.append`，避免小碎片把模型推进过快而被远端断开 |
| `model.duplex.video_frames_per_window` | 每个 1s 音频窗口携带的最新视频帧数（默认 1，约 1 fps；旧帧丢弃）。每次 `input.append` 必带 audio，视频帧不会单独发送 |
| `model.duplex.audio_max_seconds` / `video_max_seconds` | 双工会话上限（不超过官方 600s / 300s） |
| `model.duplex.auto_reconnect` / `reconnect_max_attempts` / `reconnect_delay_ms` | 上游双工断线/发送失败自动重连（默认开启，最多 3 次，退避基数 300ms；保持本地 session_id 不变） |
| `model.duplex.auto_continue` | 默认 `true`：到单段时长（audio 600s / video 300s）自动轮换新上游会话并继续，不关闭本地会话；`false` 时按 `duration_limit` 关闭 |

> 说明：服务端在浏览器刷新/关闭 SSE 连接时会遇到 Windows `ConnectionAbortedError (WinError 10053)`；HTTP 服务已对这类良性断开静默处理，不再打印 `socketserver` traceback。

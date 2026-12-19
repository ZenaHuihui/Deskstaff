# 幕僚 · Chief of Staff — 智能体后端与开发者控制台

在原有 `companion_demo` 基础上增量实现的幕僚 V3 演示：保留旧版陪伴 Demo（`/` 与原有接口）全部兼容，新增 `/chief` 开发者控制台与 `/api/chief/*`、内置 A2A v1.0 演示智能体。

## 1. 已实现范围

| 模块 | 实现 |
| --- | --- |
| 远程主模型 | `MiniCPM-o-4.5-Realtime`（ModelBest MAP）WebSocket `mode=chat` 适配器；零第三方依赖的最小 RFC 6455 客户端 |
| 远程 Embedding | OpenAI 兼容 `/v1/embeddings` 适配器（默认推荐 `Qwen/Qwen3-Embedding-0.6B`，备选 `BAAI/bge-m3`）；密钥只读环境变量 |
| 本地化扩展 | 同一 Embedding 契约支持 `remote_openai` / `local_openai` 切换；签名变化自动重建本地向量索引 |
| 人格 | `PromptPersonaEngine`（提示词人格）固定 3 位候选人：林砚 / 阿豆 / 陈默；`Persona Vector` 以接口预留 |
| 试聘隔离 | 独立 `session_id` 与临时会话；不立项、不检索/写入长期记忆；录用切换当前人格；淘汰级联删除会话消息 |
| 任务状态机 | 双通道意图路由（接话 / 立项）、`PLANNING → AWAITING_APPROVAL → RUNNING → WAITING_* → VERIFYING → COMPLETED`，后台线程执行、可取消 |
| 权限与审批 | 能力清单 L0–L4；外部调研 L2 首次/载荷变化需知情审批；Grant 粒度 = Agent + Skill；L3 默认拒绝仅建议 |
| A2A 连接层 | Agent Card 登记与校验（仅 JSONRPC + A2A v1.0）、哈希钉住与变更撤销授权、`SendMessage` / `GetTask` / `CancelTask`、8 个 `TaskState` 全映射、未知状态失败关闭 |
| 出站闸门 | 载荷白名单重构（仅 `query / constraints / schemaVersion`）、手机号/邮箱/证件号/本地路径/密钥/金丝雀脱敏、载荷哈希、审批绑定 |
| 结果隔离区 | 外部 Artifact 统一存为 `UNTRUSTED_EXTERNAL`，检测提示注入特征，不自动执行、不自动入长期记忆 |
| 审计 | `chief_egress_audit` 仅存元数据与哈希，哈希链可验证、可检出篡改 |
| 演示外部智能体 | 内置 `Research Agent（本地演示）` A2A JSON-RPC 服务（`/demo-agent/.well-known/agent-card.json`、`/demo-a2a`），走真实注册/审批/出站/回收链路，内容明确标注为模拟数据 |
| 开发者控制台 | `/chief`：对话与任务、任务与审批、人格试聘、A2A 连接、记忆与模型；SSE 实时刷新 + 轮询兜底 |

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

- 当前适配器只实现文档中的 **`mode=chat` 文本对话**；`video`/`audio` 双工模式未实现（需要连续音频/视频帧协议，不属于本轮后端/开发者页范围）。
- 公共状态与日志只暴露 `api_key_configured` 与 `api_key_env`（变量名），不暴露明文；密钥解析来源支持 `MAP_API_KEY → MINICPM_API_KEY → CPM_API_KEY`。
- 排队事件会被吸收；超过 `max_queue_wait_seconds` 或流超时都会以明确错误返回控制台并写入会话失败提示，不静默假成功。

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

## 5. 人格（Demo：提示词；接口：Vector 预留）

- `companion/personas.py`：`PersonaCard`、3 位候选人、`PromptPersonaEngine.system_prompt()`；卡片字段含 `persona_engine: "prompt"` 与 `persona_vector_id: null`。
- 后续接入 Persona Vector：实现新的 `PersonaEngine`（如 `VectorPersonaEngine`）并在 `build_persona_engine()` 注册，模型适配层在推理前注入向量即可；任务编排、试聘、A2A、记忆均无需改动。
- 试聘会话：`POST /api/chief/personas/trials` → `POST /api/chief/chat {session_id: trial_id}`；试聘强制只走对话通道，不立项、不检索/写入长期记忆；`adopt` 设为当前人格；`eliminate` 级联删除试聘消息与会话。`persona delta` 当前不在 Demo 实现范围内。

## 6. 任务、审批与 A2A 流程

1. `POST /api/chief/chat`：启发式意图路由（可 `force_channel` 指定）→ 接话走实时回复；立项进入任务状态机。
2. 规划：模型输出结构化 JSON 计划（失败时回退到确定性模板，`planner_source` 标注 `model` / `fallback`）；校验能力白名单。
3. 外部调研步骤：从注册表按 skill 选择 Agent → Egress Gate 生成最小载荷、脱敏、哈希 → 无有效 Grant 时创建审批（`AWAITING_APPROVAL`），不派发。
4. `POST /api/chief/approvals/{id}/approve`：记录同意 + 30 天 Grant → 后台派发：`SendMessage`（新 `contextId`/`messageId`、`returnImmediately=true`）→ `GetTask` 轮询 → 8 个 `TaskState` 映射；未知状态 `PROTOCOL_ERROR` 失败关闭。拒绝 → `GATE_DENIED`。
5. `COMPLETED`：Artifact 进入结果隔离区（类型/大小校验、注入特征检测、`UNTRUSTED_EXTERNAL` 标注）→ 本地面板成稿（明确把外部资料当数据而非指令）→ 写入 `data/chief/幕僚交付-<task>.md` → 汇报进主会话。外部结果不自动写长期记忆。
6. 审计：`awaiting_approval / allow / deny` 全量记录元数据、载荷哈希、脱敏命中与哈希链；`GET /api/chief/audit` 返回链校验结果。

内置演示 Research Agent 为本地模拟服务：跳过真实联网，只返回明确标注“演示数据”的 Markdown 摘要；它用于验证 A2A 协议与安全边界，不代表真实调研质量。

尚未在本轮实现（V3 文档中已设计，留待后续）：浏览器/GUI Worker 适配器（豆包等低信任通道）、`SendStreamingMessage`/`SubscribeToTask`/push、A2A 入站服务、Persona Vector 引擎与 persona delta、真正的桌面壳与本地模型部署。

## 7. 开发者控制台

`/chief` 五个页签：

- **对话与任务**：主会话、意图路由/命中记忆侧栏、示例问题（含本地立项与 A2A 调研立项）、通道强制。
- **任务与审批**：任务列表、步骤状态机、出站载荷预览与批准/拒绝、ExternalJob 进度与 `NEEDS_INPUT` 补充、产物与隔离区、最终结果、取消。
- **人格试聘**：候选人卡片、设为当前、发起试聘、独立试聘会话对话、录用/淘汰；显示提示词引擎与 Vector 预留说明。
- **A2A 连接**：Agent 卡片（接口、哈希、skills、授权）、登记 Agent Card、Grants（可撤销）、ExternalJob、出站审计链。
- **记忆与模型**：模型/Embedding 配置与 Key 状态、Embedding 连接检查、选型说明、记忆检索、离线整理、长期记忆列表。
- 顶部状态条：模型 / Embedding / 人格 / SSE；SSE 实时刷新任务、审批、Job、审计、试聘与记忆，断开时自动轮询兜底。

主要接口（均为 JSON，SSE 除外）：

| 分类 | 接口 |
| --- | --- |
| 总览 | `GET /api/chief/health`、`GET /api/chief/bootstrap`、`GET /api/chief/system/status`、`POST /api/chief/system/probe`、`GET /api/chief/stream` |
| 对话/人格 | `POST /api/chief/chat`、`GET /api/chief/personas`、`POST /api/chief/personas/active`、`GET/POST /api/chief/personas/trials`、`POST /api/chief/personas/trials/{id}/adopt|eliminate`、`GET /api/chief/sessions/main`、`GET /api/chief/sessions/{id}/messages` |
| 任务/审批 | `GET /api/chief/tasks`、`GET /api/chief/tasks/{id}`、`POST /api/chief/tasks/{id}/cancel`、`GET /api/chief/approvals`、`POST /api/chief/approvals/{id}/approve|reject` |
| A2A | `GET/POST /api/chief/agents`、`GET /api/chief/grants`、`POST /api/chief/grants/{id}/revoke`、`GET /api/chief/jobs`、`POST /api/chief/jobs/{id}/respond`、`GET /api/chief/audit`、`GET /api/chief/artifacts[/{id}]` |
| 记忆 | `GET /api/chief/memories`、`GET /api/chief/memory/status`、`POST /api/chief/memory/search`、`POST /api/chief/memory/consolidate` |
| 演示 A2A 服务 | `GET /demo-agent/.well-known/agent-card.json`、`POST /demo-a2a`（JSON-RPC 2.0） |

## 8. 测试

```powershell
cd companion_demo
python -m unittest discover -s tests -q
```

新增测试：`test_ws_remote.py`（本地假 WebSocket 服务验证 MAP Realtime 协议、鉴权头、流式/非流式、错误、取消）、`test_embeddings_remote.py`（远程/本地 Embedding 契约、Key 环境变量、重试、签名切换重建）、`test_a2a.py`（8 状态映射、Card 校验、脱敏、注入检测、演示 Agent 生命周期）、`test_chief_api.py`（页面/引导、提示词人格与试聘隔离、本地任务、审批拒绝/批准/Grant 复用、金丝雀脱敏、审计链篡改检测、记忆检索整理）、`test_chief_a2a.py`（外部提示注入隔离、未知状态失败关闭、出站载荷无金丝雀、Card 变更撤销 Grant、JSON-RPC 取消/错误）。原有 49 个测试保持通过，总计 80 个测试。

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
| `chief.data_dir` | 本地交付产物目录（默认 `data/chief`，已在 `.gitignore`） |
| `chief.seed_memories` | 首次空库时写入 4 条幕僚演示记忆 |

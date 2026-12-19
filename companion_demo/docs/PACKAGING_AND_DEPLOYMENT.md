# 打包、迁移与部署手册

本文说明如何把整个开发控制台项目打包，迁移到一台具备完整软硬件基础的目标电脑，并在目标机上完成部署、模型服务接入、备份和验收。文档与配置均只使用相对路径或回环地址。

> 当前交付包**不下载、不捆绑任何模型权重**，也只交付**开发者级控制台**，不包含角色形象、桌宠或桌面客户端；基础控制台、记忆逻辑、测试与示例不依赖外部网络。Embedding 与轻量记忆提取模型通过标准 HTTP 契约接入，完整硬件到位后只需启动对应本地服务并切换配置。后续桌面客户端由专人基于现有 HTTP / SSE / feed 接口独立实现。

---

## 1. 部署拓扑

```text
┌──────────────────────────── 目标电脑 / 单机或局域网内网 ────────────────────────────┐
│                                                                                       │
│  开发控制台（本交付包，默认 127.0.0.1:8765）                                           │
│  ├─ 感知/对话编排、协议解析、触发闸门、工作记忆、长期记忆模块、下游 API                 │
│  ├─ 纯开发控制台（不含角色形象、桌宠或桌面客户端；后续客户端独立开发）                 │
│  └─ SQLite：data/companion.db（内容 + 本地向量索引 + 审计 + 轨迹 + 事件流）              │
│                                                                                       │
│  主模型：CPM-o 4.5 本地服务                 127.0.0.1:8000  /v1/chat/completions (SSE) │
│  记忆 Embedding：本地模型服务               127.0.0.1:8001  /v1/embeddings            │
│  记忆提取：轻量文本模型服务                 127.0.0.1:8002  /v1/chat/completions (SSE) │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

三个模型服务只监听本机回环地址；开发控制台不访问公网。没有完整模型环境时，控制台默认使用：

- 主对话/感知：`mock` 本地模拟器（不加载真实权重）；
- 记忆向量化：`hash` 本地确定性哈希向量兜底（零下载、零依赖）；
- 离线记忆提取：默认复用主模型离线通道；在 mock 模式下使用规则模拟。

---

## 2. 发布包内容

在项目根目录执行打包命令后，生成便携源码包。压缩包内容包括：

| 路径 | 内容 |
|---|---|
| `run_demo.py` | 一键启动入口 |
| `companion/` | 控制台后端、模型适配器、流式协议解析、记忆模块、向量索引 |
| `web/` | 无外部资源依赖的开发控制台前端 |
| `config/` | `demo.json`（零下载默认）与 `local.example.json`（完整模型环境示例） |
| `examples/memory_downstream.py` | 记忆模块最小下游示例 |
| `tests/` | 自动化测试 |
| `scripts/package_release.py` | 可重复执行的打包与发布校验脚本 |
| `docs/` | 本部署手册及其他说明 |
| `README.md`、`.gitignore` | 使用说明与忽略规则 |
| `RELEASE_MANIFEST.json` | 压缩包内自动生成的文件清单与 SHA256 |

**不会进入发布包**：`data/` 下的数据库与运行日志、`.venv/` 等虚拟环境、`__pycache__`、`.pyc`、`dist/` 旧压缩包、PID 文件和本地缓存。

---

## 3. 运行环境要求

### 3.1 基础控制台（本交付包）

- Python 3.10 及以上（已在 Python 3.11 验证）；
- 基础运行、测试、下游示例只用 Python 标准库，无需 `pip install`，不需要 Tkinter 或桌面图形环境（只需浏览器访问控制台页面）；
- 支持的操作系统：Windows 10/11、常见 Linux 发行版；macOS 未专门验证；
- 磁盘：基础程序与 SQLite 足够小；长期运行请为 `data/` 预留空间并定期备份。

### 3.2 完整模型服务（目标电脑另行准备）

以下服务由模型/推理环境负责，不属于本源码包，只要满足 HTTP 契约即可（vLLM、llama.cpp server、兼容网关或自建服务均可）：

| 服务 | 建议监听 | 接口契约 | 配置项 |
|---|---|---|---|
| MiniCPM-o 4.5 主模型 | `127.0.0.1:8000` | OpenAI 兼容 `POST /v1/chat/completions`，`stream=true` 返回 SSE `choices[].delta.content` | `model.realtime`、`model.offline` |
| 本地 Embedding 模型 | `127.0.0.1:8001` | `POST /v1/embeddings`，请求 `{"model", "input": [...]}`，返回 `{"data":[{"index":0,"embedding":[...]}]}` | `memory.embedding` |
| 轻量记忆提取模型 | `127.0.0.1:8002` | OpenAI 兼容 `POST /v1/chat/completions`，流式返回离线整理 JSON | `memory.extraction` |

- GPU 显存与模型量化档位由模型服务侧决定；建议主模型、Embedding、提取模型分别评估显存/内存占用，避免互相挤占；
- 轻量提取模型建议使用支持中文指令跟随的小参数文本模型，并在输出端强制 JSON；示例配置使用 `Qwen2.5-1.5B-Instruct` 作为占位选型，可按目标机实际模型替换；
- Embedding 模型示例配置使用 `BAAI/bge-m3`；若换用其他模型，只需改 `memory.embedding.model`，`dimension` 设为 `0` 由服务返回自动探测；
- 所有 `api_key` 可填本地占位值，真实网关要求鉴权时再替换；对外的状态与配置快照会自动脱敏为 `***`。

---

## 4. 打包步骤

在项目根目录（包含 `run_demo.py` 的目录）执行：

```bash
python scripts/package_release.py --check-only
python scripts/package_release.py
```

默认生成 `dist/agent-dev-console-portable.zip`。也可指定项目目录内的相对输出路径：

```bash
python scripts/package_release.py --output dist/agent-console-release.zip
```

脚本会自动完成：

1. 只收集白名单源码、静态资源、测试、示例、文档与配置；
2. 排除 `data/`、`.venv/`、缓存、数据库、日志、PID 与旧压缩包；
3. 校验所有文本型发布文件：
   - 不得包含 `盘符:\` 或 `盘符:/` 形式的绝对路径、UNC 共享路径、常见用户目录绝对路径或 `file:` 本地 URI；
   - 不得包含已停用的旧固定名字；
4. 写入 `RELEASE_MANIFEST.json`；
5. 重新打开 ZIP 校验完整性、成员路径安全（无绝对路径、无 `..`、无反斜杠/盘符）以及排除规则；
6. 输出文件数、大小和 SHA256。

> 输出路径必须是项目目录内的**相对路径**；脚本拒绝绝对输出路径。

---

## 5. 迁移到目标电脑

### 5.1 复制与解压

1. 把生成的 `dist/agent-dev-console-portable.zip` 和它的 SHA256 记录复制到目标电脑（U 盘、内网文件共享、`scp` 等均可）；
2. 校验压缩包哈希后，解压到一个任意可写的项目目录，例如新建的空目录；下文把这个解压后的目录称为**项目根目录**；
3. 确认项目根目录直接包含 `run_demo.py`、`companion/`、`web/`、`config/`，而不是多套了一层空目录；
4. 不要从其他机器直接复制 `data/companion.db` 作为首次部署数据；需要保留旧数据时走“数据备份与恢复”章节。

### 5.2 基础自检

在项目根目录执行：

```bash
python -m unittest discover -s tests -v
python scripts/package_release.py --check-only
```

Windows 如命令名不是 `python`，改用本机 Python 3 启动器（如 `py -3`）；Linux 使用 `python3`，以下命令相同。

### 5.3 启动方式

Windows / 本地图形桌面（启动控制台并自动打开浏览器）：

```bash
python run_demo.py
```

不自动打开浏览器（本地或远程浏览器手动访问 `127.0.0.1:8765`）：

```bash
python run_demo.py --no-browser
```

Linux / 无图形环境（控制台服务 + 浏览器手动访问）：

```bash
python3 run_demo.py --no-browser --host 127.0.0.1 --port 8765
```

常用参数：

- `--config <相对配置文件路径>`：切换配置，例如 `config/local.json`；
- `--host` / `--port`：覆盖监听地址与端口；
- `--reset`：启动时重置演示数据并重新导入种子记忆；
- `--no-browser`：不自动打开浏览器。

本交付不会启动任何独立桌面客户端或角色窗口；后续桌面客户端由专人另行实现。控制台进程按 `Ctrl+C` 停止。

默认监听回环地址 `127.0.0.1:8765`。若确需局域网访问，请放在带鉴权的反向代理后，不要把无鉴权控制台直接暴露到公网。

---

## 6. 接入真实模型服务

### 6.1 准备配置

复制示例配置为本地配置（保留示例文件便于升级时比对）：

```bash
cp config/local.example.json config/local.json
```

Windows 可用 `copy config\local.example.json config\local.json`。根据目标机实际服务修改 `config/local.json` 中：

- `model.realtime` / `model.offline`：CPM-o 4.5 本地地址、模型名、超时与生成参数；
- `memory.embedding`：Embedding 服务的 `base_url`、`embed_path`、`model`、`dimension`（未知填 `0`）、批大小、超时；
- `memory.extraction`：轻量提取模型的 `base_url`、`chat_path`、`model`、`temperature`、`max_tokens`、超时；
- 检索阈值 `memory.retrieval.min_score` / `min_cosine`：真实 Embedding 通常需要比哈希兜底更高的余弦门槛，示例配置给出 0.45 / 0.35 的起点，需按实际模型在第 8 节验收中调优；
- `storage.db_path` 保持 `data/companion.db` 这类相对路径即可。

配置中所有文件路径都必须写成相对项目根目录的路径，禁止写入绝对路径。

### 6.2 启动顺序

1. 启动 CPM-o 4.5 主模型服务（如启用主模型实时调用）；
2. 启动本地 Embedding 服务，确认 `POST /v1/embeddings` 返回向量；
3. 启动轻量记忆提取服务，确认 `POST /v1/chat/completions` 以流式方式返回文本；
4. 启动开发控制台：

```bash
python run_demo.py --config config/local.json --reset
```

说明：

- `--reset` 会清空当前数据库中的数据并重新导入种子记忆，一般仅首次切换环境或需要重置演示时使用；已有本地数据请直接启动，让系统自动迁移和重建向量索引；
- 如果 Embedding 服务在启动时无法连接且本地没有可用的同空间向量，控制台会明确报“初始化后端失败/Embedding 无法连接”，修复服务后重试即可；
- 若仅模型推理服务暂时不可用而向量空间签名未变，控制台仍可启动；对话轮次会记录错误轨迹并跳过记忆注入，下游检索会返回 HTTP 503，而不会返回伪造结果或跨空间相似度。

### 6.3 验证模型接入

1. 打开 `GET http://127.0.0.1:8765/api/health`，确认 `memory_ready=true`、`embedding_provider=openai_compatible`、`extraction_provider=openai_compatible`；
2. 打开 `GET http://127.0.0.1:8765/api/memory/status`，检查：
   - `embedding.model` / `dimension` / `signature` 与实际服务一致；
   - `vector_store.indexed_vectors == active_memories` 且 `space_ready=true`；
   - `extraction.model` 为独立轻量模型，`uses_main_cpm=false`；
3. 在控制台“记忆中心”查看“记忆后端与下游接入”卡片，也可点击“重建向量索引”；
4. 运行下游示例：

```bash
python examples/memory_downstream.py --query "把昨天没收尾的方案接着做完" --top-k 3
```

5. 在控制台完成一次对话与“离线整理长期记忆”，到“模型调用”中确认：
   - 实时调用轨迹指向主模型端点；
   - 离线整理轨迹的 `model` / `endpoint` 指向轻量提取模型；
   - `request.memory_backend` 中记录 Embedding 模型与签名；
   - `request.retrieved_memories` 中包含 `score` 与 `cosine`。

### 6.4 Embedding 模型切换与自动重建

每条记忆向量都带有生成它的 Embedding 空间签名（由 provider、模型名和端点等决定）。以下情况会触发**自动重建索引**：

- 配置中的 Embedding 签名与数据库记录不一致（例如从默认哈希兜底切换到真实 Embedding，或更换 Embedding 模型/端点）；
- 检索时发现某个活跃记忆的向量签名或维度与当前空间不一致；
- 旧版本数据库没有签名，且向量长度无法安全回填。

重建在 SQLite 事务中批量完成，日志写入 `memory_ops`（`action=reindex`）；失败时回滚，不会把两种模型的向量混在一起计算余弦。也可以手动重建：

```bash
curl -X POST http://127.0.0.1:8765/api/memory/reindex -H "Content-Type: application/json" -d "{\"reason\":\"切换 Embedding 模型后重新编码\"}"
```

> 真实 Embedding 服务未启动时，重建会失败并保留原向量；这是有意行为，避免静默降级产生不可比的结果。

### 6.5 离线记忆提取模型输出要求

提取服务必须只返回一个 JSON 对象（允许 ```json 代码围栏）：

```json
{
  "operations": [
    {
      "action": "upsert",
      "type": "semantic | episodic | procedural",
      "key": "稳定的 snake_case 标识",
      "content": "一条独立可读的中文记忆",
      "tags": ["标签1"],
      "importance": 0.0,
      "confidence": 0.0,
      "reason": "为什么值得记住"
    }
  ]
}
```

- `action` 支持 `upsert` 与 `forget`；
- 解析器容忍围栏与前后说明文字；解析失败会记 `parse_error` 且不写入任何记忆；
- 单条非法操作只计入 `summary.error`，不影响同批其他合法条目；
- 同一 `(type, key)` 同内容 → `reinforce`；同 key 新内容 → `update`；无 key 时同类型余弦达到 `memory.vector_store.dedupe_threshold` 也按重复处理；
- 离线整理完成后会运行一次维护：按 `memory.maintenance` 配置对长期未召回的低价值记忆做衰减与归档，归档项不参与检索但保留在数据库与审计日志中。

---

## 7. 数据备份、恢复与重置

- 数据库位置由 `storage.db_path` 决定，默认是项目内的 `data/companion.db`（相对路径）；SQLite 使用 WAL 模式，运行时同目录会生成 `-wal`、`-shm` 文件；
- **备份**：停止控制台（`Ctrl+C`）后，复制整个 `data/` 目录到备份位置；不要在服务运行时只复制主 `.db` 文件；
- **恢复**：停止控制台，用备份的 `data/` 目录替换目标机项目根目录下的 `data/`，再启动；数据库结构升级与旧名称清理会在启动时自动执行；
- **重置**：点击控制台的“重置演示数据”，或调用 `POST http://127.0.0.1:8765/api/reset`；会清空会话、记忆、轨迹并重新导入 4 条种子记忆；
- **迁移旧库到真实 Embedding**：保留原 `data/`，改好 `config/local.json` 的 Embedding 配置后启动；控制台会检测签名变化并自动重建全部记忆向量；
- 长期运行建议按固定周期停机备份 `data/` 并把压缩包放到另一块磁盘。

---

## 8. 部署验收清单

| 项目 | 期望结果 |
|---|---|
| 发布包自检 | `python scripts/package_release.py --check-only` 通过，无绝对路径、无停用固定名字 |
| 自动化测试 | `python -m unittest discover -s tests -v` 全部通过 |
| 控制台启动 | `GET /api/health` 返回 `ok=true`，默认监听 `127.0.0.1:8765` |
| 无固定名称 | 界面、提示词、种子记忆与响应中不出现已停用的固定名字 |
| 纯控制台 | 界面无角色形象/桌宠预览；启动后不弹独立桌宠窗口；发布包不含 `pet.py` |
| 默认兜底 | `embedding.provider=hash`、`extraction.provider=reuse_offline` 时无需下载即可运行 |
| 真实 Embedding 接入 | 切换配置后 `/api/memory/status` 显示 `openai_compatible`、正确维度、`space_ready=true` |
| 自动重建 | 切换 Embedding 空间或手动调用 `/api/memory/reindex` 后，`indexed_vectors` 对齐、有 `reindex` 审计 |
| 真实提取接入 | 离线整理轨迹指向独立轻量模型；返回合法 JSON 后记忆入库；非法 JSON 记 `parse_error` 不写入 |
| 下游检索 | `python examples/memory_downstream.py ...` 输出命中的记忆与上下文；控制台“下游检索试运行”同样可用 |
| 跨会话召回 | 开启新会话后长期记忆保留，问“你还记得昨天那份方案吗？”能命中 `ppt_unfinished` |
| 模型故障 | Embedding 不可用时下游检索返回 HTTP 503，不返回伪造命中；对话仍完成并留下 warning |
| 数据位置 | 所有文件路径来自相对配置；数据库只写入项目内 `data/`（除非显式改配置） |

---

## 9. 常见问题

**端口被占用**：换端口启动 `python run_demo.py --port 8770`，或修改 `server.port`。

**本包是否包含桌面客户端或角色形象**：不包含。本交付只提供开发者控制台；后续桌面客户端由专人独立开发，可复用 `POST /api/chat`、`GET /api/stream`、`GET /api/feed` 与记忆接口。

**下游检索返回 503 `memory_backend_unavailable`**：Embedding 服务未启动、端点错误、超时或返回了非法/不一致维度。查看返回的错误信息，先恢复服务，再重试；不要在服务不可用时依赖检索结果。

**切换到真实 Embedding 后返回空结果**：真实向量余弦分布与哈希不同，先看 `/api/memory/status` 确认维度与签名，再在“模型调用”轨迹中查看 `cosine` 与 `score`，按实际模型调整 `memory.retrieval.min_cosine` / `min_score`。

**提取模型输出解析失败**：检查它是否严格按第 6.5 节只输出 JSON；可降低 `temperature`（示例为 `0.0`）、增加 `max_tokens`，或更换更稳定的指令模型。失败不会破坏原记忆。

**旧数据里有历史称呼**：启动时会自动把旧固定称呼迁移为中性“助手/智能体”，相关记忆会重新编码向量；迁移后无需手工操作。

**需要完全回到初始演示状态**：停止服务，删除或改名项目内 `data/` 目录，再运行 `python run_demo.py --reset`。

---

## 10. 回滚

1. 保留上一版发布包与对应的数据备份；
2. 新版本出现问题且需要回滚时，停止控制台，恢复旧包与旧 `data/` 备份；
3. 再用旧包启动并运行自动化测试；
4. 若只希望回滚配置，把 `config/local.json` 恢复为备份文件，或删除它回到零下载的 `config/demo.json`。

数据库结构迁移是向前兼容的（新增列采用安全默认值），但旧版本代码可能不认识新列的写入；因此回滚时请同时回滚对应时间点的 `data/` 备份，避免混用。

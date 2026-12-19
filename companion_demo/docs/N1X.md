# Deskstaff 与 N1X 联调

首次运行请先完成 [本机语音转写与人格演化配置](Adaptation.md)。

用户入口是 [React 工作台](http://127.0.0.1:5173/)，详见 [工作台接口](Dashboard.md)。开发者入口是 [幕僚控制台](http://127.0.0.1:8788/chief)。使用 [chief.n1x.json](../config/chief.n1x.json) 启动后，Mac 负责会话、任务、长期记忆和 SQLite 检索。N1X 的两个进程分别运行 MiniCPM-o 4.5 与 Qwen3-Embedding-0.6B。原有云端和 mock 配置仍可单独使用。

| 位置 | 端口或路径 | 用途 |
|---|---|---|
| Mac | `127.0.0.1:8788/chief` | Deskstaff 业务控制台 |
| Mac → N1X | `127.0.0.1:8766/v1/stream` | 普通短文本通过 HTTP SSE 推理 |
| Mac → N1X | `127.0.0.1:8765/ws` | 超过 512 字符的完整输入、图片、可取消调用走 WebSocket |
| Mac → N1X | `127.0.0.1:8001/v1/embeddings` | 独立的 1024 维文本向量服务 |
| Mac | `data/chief-n1x.db` | 本机对话和记忆数据 |
| Mac | `data/chief/n1x` | 本地任务产物 |

这套配置面向一名本地开发者。三个转发地址均绑定本机回环地址。接口没有多用户隔离或公网鉴权，保持本机访问。Deskstaff 的向量检索和业务对话不会经过公网试聊页。两处共用同一个 MiniCPM 工作进程，公网连续通话占用它时，新的聊天请求会收到 HTTP 409。Qwen 进程独立提供检索。

## 1. 检查运行状态

在 Mac 上执行以下命令。检查模型端口和业务接口时，不需要发送密钥。

```bash
curl -sS http://127.0.0.1:8765/health
curl -sS http://127.0.0.1:8001/health
curl -sS http://127.0.0.1:8788/api/chief/health
curl -sS -X POST http://127.0.0.1:8788/api/chief/system/probe -H 'Content-Type: application/json' -d '{}'
```

主模型返回 `ready` 或 `busy`。向量服务健康检查显示模型名、维度和设备。最后一条从 Deskstaff 发出真实的嵌入请求，应得到 `ok=true` 和 `dimension=1024`。浏览器中可以在「记忆与模型」点击「检查 Embedding 连接」。

## 2. 通过业务 API 流式对话

```bash
curl -sSN http://127.0.0.1:8788/api/chief/chat/stream \
  -H 'Content-Type: application/json' \
  -d '{"message":"我窗边那盆植物叫什么名字？","force_channel":"chat","personality":{"openness":0.8,"conscientiousness":0.85,"extraversion":0.35,"agreeableness":0.95,"emotional_stability":0.9}}'
```

- `message` 必填，最多 4000 字符。`session_id` 默认主会话。省略 `force_channel` 时由幕僚路由到聊天、澄清或立项。需要立项时传 `"force_channel":"task"`，可传入单轮人格供任务成稿使用。
- 返回为 UTF-8 SSE。每条 `data:` 后是一个 JSON 对象，空行分隔。逐条拼接 `event=delta` 的 `text`。最后的 `event=done` 含完整 `reply`、命中的 `memories`、`memory_warning` 和本轮模型回执 `inference`。立项时收到含任务信息的 `done`，可通过 `GET /api/chief/tasks/{id}` 查看进度。
- 只想读一次 JSON 时，将地址换为 `POST /api/chief/chat`。出流前参数错误返回 400、模型忙返回 409、上游错误返回 502。出流后异常返回 `event=error`。未收到 `done` 时应按未完成处理。
- `inference.first_text_ms` 从推理端处理 finish 开始计时。它不包含 RAG、网络、建连和输入预处理。要测用户等待，请从发请求计到客户端收到第一条非空 delta。
- 会话历史只在成功回答后新增。试聘会话不检索主会话长期记忆。实时视频和语音直接使用原推理服务的 WebSocket 协议。该页面的文字接口不会把公网通话自动写入长期记忆。

### 五维注入

默认人格卡的五维数值在配置文件 `model.profiles` 中，可调整。初始值是根据卡片做的演示预设。外部 Agent 也可以每轮传入 `personality` 覆盖当前快照，每次需要齐全的五个键，值是 0 到 1 的数字。该覆盖只影响当前回答。全为 0.5 时不施加偏移。

模型接收单独的数值字段，在第 24 层叠加向量。人格特征、数值和风格示例不进入提示文本。聊天使用已选人格，任务成稿优先使用立项时保存的向量，缺省时使用任务的人格卡，规划和离线提取关闭注入。可在响应中核对 `inference.personality`、`inference.steering.layer`、`inference.injection_steps`。注入次数表示实际执行次数，无法保证每句语气都有明显变化。工作台可以按对话偏好和操作调整五维值。

## 3. 检索记忆

以下示例会新增一条本地记忆。只需验收时优先运行第 4 节的隔离测试。

```bash
curl -sS http://127.0.0.1:8788/api/memories \
  -H 'Content-Type: application/json' \
  -d '{"type":"semantic","key":"plant_name","content":"用户给窗台上的盆栽取名青柚，每周六浇水。"}'

curl -sS http://127.0.0.1:8788/api/chief/memory/search \
  -H 'Content-Type: application/json' \
  -d '{"query":"我窗边那盆植物叫什么名字？","top_k":3}'
```

主会话聊天时自动检索相关记忆。点击控制台的整理按钮或调用 `POST /api/chief/memory/consolidate` 并发送 `{}`，MiniCPM 从主会话提取记忆，Qwen 负责编码。当前 MiniCPM 快速接口每次最多生成 160 个 token，整理时要求单次最多提取一条，便于完整输出 JSON。嵌入服务断开时，检索失败会通过 `memory_warning` 返回，不会切换到模拟向量。

直接请求 Qwen 时，`input` 为单个文本或最多 32 条文本。每条截取前 2048 个 token，左侧补齐，取最后一个有效 token 的隐藏状态并做 L2 归一化。支持 `encoding_format=float`，可选 `dimensions` 为 32 到 1024。Deskstaff 存储固定使用 1024 维，只有检索请求会添加 Qwen 的查询指令。

```bash
curl -sS http://127.0.0.1:8001/v1/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3-Embedding-0.6B","input":["窗台上有一盆花","用户喜欢读书"]}' \
  | python3 -c 'import json,sys; print([len(x["embedding"]) for x in json.load(sys.stdin)["data"]])'
```

## 4. 重新启动和复测

在 N1X 的 Ubuntu 22.04 中检查已部署的服务。若 WSL 整体重启，先按原推理引擎的启动步骤恢复 MiniCPM 和 HTTP 适配进程，再启动嵌入服务。

```bash
systemctl --user status hackson-omni hackson-stream hackson-embedding --no-pager
systemctl --user start hackson-embedding
journalctl --user -u hackson-embedding -n 20 --no-pager
```

嵌入进程使用现有的 minicpm-o45-n1x 虚拟环境，从 WSL 本地目录读取模型。N1X 桌面保留传入的原件，WSL 的 `~/hackson-engine/models/Qwen3-Embedding-0.6B` 保留经 SHA-256 校验一致的运行副本，避免每次加载时跨文件系统读取。部署时将 [qwen_embedding.py](../services/qwen_embedding.py) 放在 WSL 的 `~/hackson-engine/`，将该目录下的 `qwen-model` 链接到上述 WSL 模型文件夹。将 [用户服务文件](../services/hackson-embedding.service) 放在 `~/.config/systemd/user/` 并运行 `systemctl --user daemon-reload`。服务按需启动，进程异常时自动重启。

Mac 更换网络后确认 N1X 局域网地址，检查三个本机转发端口是否仍在监听。需要重建时只开一条 SSH 连接，在独立终端执行以下命令并保持连接。将 `N1X` 设置为该机的 SSH 用户与当前地址。

```bash
ssh -NT -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 \
  -L 127.0.0.1:8765:127.0.0.1:8765 \
  -L 127.0.0.1:8766:127.0.0.1:8766 \
  -L 127.0.0.1:8001:127.0.0.1:8001 "$N1X"
```

在 Mac 的 `companion_demo` 下启动业务后端（FastAPI 接入层）。首次使用或依赖变更时，在当前 Python 环境安装锁定依赖 `python -m pip install -r requirements.lock.txt`。已经运行时无需重复启动。

```bash
data/asr-venv/bin/python -m pip install -r requirements.lock.txt   # 首次/依赖变更时执行
data/asr-venv/bin/python -m companion --config config/chief.n1x.json --no-browser
```

> 旧的 `data/asr-venv/bin/python run_chief.py --config config/chief.n1x.json --no-browser` 仍兼容（内部转发到 `python -m companion`）；若该环境未安装 FastAPI 依赖，会自动回退旧版标准库服务，也可显式加 `--legacy-server`。FastAPI 文档位于 `http://127.0.0.1:8788/docs`。

另开终端，在同一目录执行测试。第二条用临时数据库启动独立业务服务，写入两条测试记忆，验证搜索结果、流式回复和向量注入，结束时清理测试数据。它会短暂使用 MiniCPM，请在通话空闲时运行。

```bash
python3 -m unittest discover
python3 scripts/check_n1x.py
```

## 5. 本次联调记录

- 从本机传输的 12 个文件在 N1X Windows 桌面和 WSL 副本中均通过校验。权重文件为 1,191,586,416 字节，SHA-256 为 `0437e45c94563b09e13cb7a64478fc406947a93cb34a7e05870fc8dcd48e23fd`。
- 三轮连续算术问答依次得到 23、46、40，后两轮使用了前文。Chrome 试聊时分段显示了雨声描述。强制立项由模型规划，在本地生成两条待办并写入一个产物。
- 新建空会话与临时数据库，写入两条长期记忆。用「我窗边那盆植物叫什么名字？」检索到盆栽记录，余弦相似度 0.617。MiniCPM 输出「窗台上的植物叫青柚。」流式返回 8 段，首段 1788 毫秒，完整回答 2254 毫秒，模型回执记录 9 次向量注入。这些数字来自单次请求，包含当时的局域网延迟。
- 另一次通过聊天说明早餐饮品偏好，调用记忆整理后实际新建一条，再查询「我习惯早上喝什么？」命中「每天早上喝一杯温豆浆，不喝咖啡」。临时数据库已清理。

### 导入自定义人格卡

开发者控制台支持 `chief.persona/v1` 格式。使用 N1X 时，推理始终走数值向量。单轮 `personality` 优先级最高，其次取与卡片 ID 同名的配置向量，再按卡片的 `engine.persona_vector_id` 选取 `model.profiles` 中已有的向量。找不到匹配项时使用 `linyan`。卡片 JSON 沿用 v1 的 `engine.type` 格式，运行时可通过 `persona_engine` 和 `inference.personality` 确认实际使用的引擎和数值。

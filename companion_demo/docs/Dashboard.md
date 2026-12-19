# 工作台 API 与真机验收

首次运行请先完成 [本机语音转写与人格演化配置](Adaptation.md)。

[启动步骤](../../README.md) · [React 操作说明](../../web/README.md) · [推理服务与 RAG](N1X.md)

## 请求路径

前端从 `http://127.0.0.1:5173` 同源访问下表接口。Vite 代理业务接口到 Mac 的 `127.0.0.1:8788`，实时流连接本机 SSH 转发端口。业务接口使用 JSON。请保留浏览器对麦克风、相机、共享窗口的权限提示。

| 入口 | 作用 |
|---|---|
| `GET /api/chief/health` | 后端配置和嵌入服务状态，模型是否空闲另查 `http://127.0.0.1:8765/health` |
| `POST /api/chief/system/probe` | 发送 `{}`，实际调用 Qwen 嵌入接口 |
| `POST /api/chief/chat/stream` | 主会话文字或图文 SSE，支持强制立项 |
| `GET /api/chief/stream` | 任务和记忆等事件，工作台据此更新看板 |
| `GET /api/chief/tasks/{id}` | 完整结果、步骤、审批和产物 |
| `POST /api/chief/memory/consolidate` | 发送 `{}`，从主会话整理长期记忆 |
| `WS /ws/perception` | 转发至 `ws://127.0.0.1:8765/ws`，浏览器连接需与工作台同源 |
| `/api/permissions/*` | 可选桌面权限桥，单独监听 8000 |

下表为工作台数据接口，所有路径统一加前缀 `/api/chief/dashboard`。当前为单人数据库。录用同步 N1X 活跃角色，解聘后回到默认卡片。保留主会话、记忆和任务。

| 方法与相对路径 | 请求与结果 |
|---|---|
| `GET /state` · `POST /state/reset` | 读取或重置入职状态 |
| `POST /interview` | `message` 与 `traits_vector`，返回 `reply` 和推理回执。面试不写入主会话 |
| `POST /personas/{id}/hire` | `name`、`hiring_brief`、`preferences`、`traits_vector`，入职完成后保存 |
| `POST /personas/{id}/reject` | 结束本地面试，后端不保留面试历史 |
| `PATCH /personas/{id}/traits` | 当前雇员的完整五维 `traits_vector`，均为 0 到 100 |
| `PATCH /preferences` · `GET /sessions/latest` | 更新偏好，读取主会话历史 |
| `GET /memory?layer=semantic&q=植物` | 空查询列出记忆，非空查询使用向量检索。可选分类为 semantic、episodic、persona |
| `POST /memory` · `PATCH /memory/{id}` · `DELETE /memory/{id}` | 新增提供 `layer`、`content` 和可选 `source`。修改支持 `content` 和 `muted` |
| `GET /tasks` · `POST /tasks` | 合并展示人工卡片与后端任务。新增人工卡片传 `title`、`status`、`step` |
| `PATCH /tasks/{id}` · `DELETE /tasks/{id}` | 仅适用人工卡片。草稿可启动，进行中可阻塞和恢复，任意状态可完成。移入 blocked 要传 `blockedReason` |
| `GET /privacy/audit` · `GET /privacy/audit/{id}/diff` | 返回已有的审计摘要，数据库不保存可逆原文映射 |
| `GET /managed/{id}` | 主会话模型任务的状态、成稿、步骤及推理回执、待审批外发内容或待补充信息 |
| `POST /managed/{id}` | 传 `action`。approve 和 reject 带 `approval_id`，respond 带 `job_id` 和 `answer`，cancel 取消任务。禁止外派时不可同意 |
| `GET /policy` · `PATCH /policy` | `network_policy` 为 ask、allow 或 deny。仅影响外部代理委派，allow 仍需有效授权 |
| `GET /metrics/today` | 当日新增记忆数量 |

### 人格和会话

保存时发送如下 JSON。前端每次发起推理时将评分除以 100，并将 `emotionalStability` 改为 `emotional_stability`。直接调用聊天 API 的客户端也应随请求发送归一化后的 `personality`。省略时使用 Chief 当前默认卡片。N1X 从 `personas/workspace.json` 注册工作台的 12 名候选人。角色名和用户称呼作为身份信息提供，五维数值通过模型向量生效。工作台保存滑杆应同时传当前 `generation`。主会话携带 `interaction: {generation, event_id}` 时，后端使用当前已保存向量，版本失效返回 400。任务在派发时保留向量快照。

文字明确要求“记住”时，响应的 `remembered` 为 `created`、`exists` 或 `skipped`，写入失败见 `memory_warning`。通话中收到 `personality_updated` 仅表示同步，核对五维值和修订号后，在同版 `ack.revision_steps > 0` 时才显示已注入。

```json
{"traits_vector":{"openness":80,"conscientiousness":85,"extraversion":35,"agreeableness":95,"emotionalStability":90}}
```

文字请求见 [SSE 示例](N1X.md#2-通过业务-api-流式对话)。附图时增加 `image` 字段，值是 JPEG 或 PNG 的 Base64 data URL，整段最多 950000 字符。使用 `force_channel=chat` 提问，使用 `force_channel=task` 派发纯文字任务。后者返回任务 ID，成稿异步完成。写入记忆和检索使用独立的 Qwen 进程。遇到模型忙返回 409，前端会展示失败原因。

### 连续音视频

1. 发送下方 `start`，等待 `ready`，确认人格、注入层和协商后的音频编码。
2. 每个 `push` 对应 16000 个 16 kHz 单声道采样点。可同时携带一帧 JPEG 和最多 512 个字符的补充文字。用户仍在讲话时可传 `user_speaking=true`，句尾有停顿时可提前补零发送尾块。
3. 收到 `ack` 后累加 `text` 并按 `rate` 顺序播放声音。模型可以保持聆听，单个 `push` 不保证收到回答。`end` 结束单轮发言，连接保持。结束通话发送 `cancel` 并关闭连接。
4. 通话中保存滑杆会发送 `set_personality`，不重建会话。`personality_updated.revision` 表示收到配置。同版本 `ack.revision_steps > 0` 表示实际参与计算。数值变化不能保证每次输出的语气都明显不同。

```json
{"op":"start","mode":"duplex","continuous":true,"codec":"ima4","personality":{"openness":0.8,"conscientiousness":0.85,"extraversion":0.35,"agreeableness":0.95,"emotional_stability":0.9}}
{"op":"push","adpcm":"<Base64>","jpeg":"<不含 data URL 前缀的 Base64>","text":"请看看这个图形"}
{"op":"set_personality","personality":{"openness":0.8,"conscientiousness":0.85,"extraversion":0.86,"agreeableness":0.95,"emotional_stability":0.9}}
{"op":"cancel"}
```

`ready.codec=ima4` 时使用无头 IMA ADPCM，块内先高半字节，块间预测值、索引清零，每秒输入为 8000 字节。PCM16 模式使用 `pcm` 字段，小端序，每秒输入为 32000 字节。两者都需 Base64 编码。工作台另外将用户语音分段在本机转写，按设置提取事实、检索记忆并更新人格。

## 复测

联调时使用独立数据库和浏览器测试设备。下列命令在仓库根目录的两个终端分别运行，避免在日常使用的数据库写入测试内容。

```bash
cd companion_demo
data/asr-venv/bin/python run_chief.py --config config/chief.n1x.json --db "$(mktemp -d)/check.db" --port 8789 --no-browser
```

```bash
cd web
DESKSTAFF_PORT=8789 npm run dev -- --port 5174
```

打开 5174，逐项检查。

- 面试、录用后改动滑杆，刷新页面后数值保留。
- 在记忆中写入「用户给窗台上的盆栽取名青柚」。用不同措辞搜索，随后在会话中提问并检查 `done.memories` 和 `done.inference`。
- 打开摄像头并发送图文问题。再开启语音，两次提问间保持同一条连接，修改滑杆并检查同一版本的实际注入次数。
- 结束语音，派发「整理成两条待办。周二准备演示，周五提交报名表」。查看任务从进行中变成已完成，核对成稿和对应控制台产物。

### 推理观测

工作台侧栏的「推理观测」每 2 秒读取 `GET /api/chief/dashboard/metrics/inference`，离开该页面或隐藏标签页后停止轮询。公网路径加 `/deskstaff` 前缀，沿用工作台登录。后端从本机推理 WS 端口读取 `/metrics.json`，仅转发运行指标。不可用时返回 `{"ok":false}`，界面保留并标记上次快照。

- `engine` 为解码后端及计算图状态，`totals` 为进程启动以来的计数，`samples` 最多 31 个硬件采样点。
- `active` 为空表示空闲，`recent` 最多 40 条。时间戳为 Unix 秒。双工的首字、首音是首次出现对应输出的分段计算耗时，单位毫秒。`steps` 是该请求累计注入次数，`revision` 为通话内的向量修订号。验证某一版真正生效应查看通话 `ack.revision_steps`。

### 主动对话与媒体传输

前台会话和已接通的语音默认空闲 90 秒后发起一次交流。设置可关闭或改成 15、30、60、90、180、300 秒。用户未回应时不追问。勿扰、暂停感知、有输入草稿、后台标签页或正在播放回复时延后。等待时间以当前打开的浏览器为准，页面关闭后不发送通知。

- `PATCH /preferences` 支持 `proactiveEnabled` 和 `proactiveSeconds`。勿扰时间按浏览器本地时钟判断，支持跨夜。
- 文字端向 `POST /proactive` 传 `generation`，返回短期有效的 `ticket`。浏览器仍然空闲时再带两者请求同一地址，返回 `reply` 和 `inference`。如期间发生了新对话、角色变化或已经主动发过消息，可返回 `skipped`。主会话只保存助手回复。
- 语音端通过已打开的双工连接发起。在静音块的 `audio` 中携带 `user_speaking: false` 和 `initiate: true`，用当前向量生成语音。内部指令不作为用户输入交给记忆或人格演化接口。文字补充也使用通话连接，结束通话后才能通过工作台派发任务。
- 屏幕和摄像头都开启时，实时帧上方是屏幕、下方是摄像头。单独截图提问只使用屏幕。画面接收计数在模型返回对应回执后更新。最多两块等待回执，本地最多缓存四块。拥塞时合并静音、降低画面开销并优先保留句尾。持续 10 秒没有回执会中止连接，由用户重新开麦。

### 屏幕人物问答

- 文字接口带图时可传 `image_source`，支持 `screen`、`camera`、`both`。不传时兼容普通附图。图像人物姓名问题使用当前画面，跳过历史猜测和长期记忆检索，保留五维向量。
- 实时通话在句尾暂存当前屏幕帧。已有转写及时返回且明确在问屏幕时，优先使用这一帧。转写只用于选画面，避免让模型听到两遍问题。共享失效时提示重新选择。关闭转写或转写超时仍由模型直接听原声并看实时帧，双路时屏幕在上。
- 推理端在引擎目录应用 [视觉问答补丁](../services/minicpm-visual-grounding.patch) 后重载服务。新会话不再预设固定的助理姓名。姓名依据画面中与人物对应的文字标注，不做身份认证。实时帧最长边为 448 像素，小字请放大或单独共享窗口。

### 通话有回执却没有回答

双工连接持续收到 `ack` 只能说明模型还在处理输入。若用户说完后连续收到至少两次聆听回执，且从句尾发出已过 1.6 秒，或模型空白结束本轮，工作台会在收发队列清空、用户未继续讲话时尝试一次恢复。恢复使用本轮已有的转写或键入文字和静音块，沿用同一连接及人格向量，不重复提取记忆。新发言、角色配置变化、暂停或挂断会取消旧问题的恢复。没有可用转写时不会编造问题。重试后仍然空白或等待超时，工作台会提示重说或重新开麦。关闭自动演化和通话记忆后，不额外开启语音转写。

### 语音播放与文字续写

- 流式语音按浏览器音频时钟安排播放。模型已经开口且用户没有说话时，客户端会提前请求下一段，最多两个请求等待回执。播放期间减少重复的静音和画面上传。用户再次说话时，实际语音优先。网络延迟持续超过可播放的音频长度时仍可能断音。
- 文字聊天从当前会话最近 14 条消息找上下文。输入「继续」会回溯上一项明确请求，优先参考相关代码块。若代码围栏没有闭合或记录的 `finish_reason` 为 `length`，请求生成一份完整实现。普通「继续」不会自动附带截图。要继续查看当前屏幕，可以明确说「继续分析当前屏幕」。
- N1X 在应用 [推理长度补丁](../services/minicpm-token-limit.patch) 并重启后，WebSocket 的 fast 模式支持在 `finish` 传入 `max_new_tokens`，接受 1–1536 的整数。默认 160，工作台代码类回答使用 1024，普通续写用 512。达到长度上限时检查 `inference.finish_reason`。短消息仍可用原有的 SSE 通道。
- 在开发机更新 Python 代码后需要重启对应的 Chief 进程。前端热更新不会替换已运行的 Python 模块。本机和公网的对话分别写入各自 SQLite 数据库。

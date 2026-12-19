# 主动业务 · 实时双工内主动侦测（Proactive Detection Lab）

> 入口：开发者控制台 `/chief` → 页签 **08 主动侦测**（`/chief#proactive`，`/chief/proactive` 同页别名）
> 源码：`companion/chief_proactive_live.py`（观察判定）、`companion/chief_proactive.py`（场景/离线评分）、`companion/proactive_scenarios.py`、`companion/api/routers/proactive.py`、`web/chief-proactive.js`

## 1. 形态：双工模型自己侦测，单一音色，用户优先

- **不再另调模型**：创建实时双工会话时（`proactive` 配置存在），把**主动行为规则**追加进双工会话的 `system_prompt`（`_build_proactive_duplex_prompt` = 通用优先级规则 + 场景 `live_prompt` + 静止阈值）。MiniCPM-o 实时双工模型自己听麦克风、看摄像头/屏幕帧，自己决定何时 `listen`、何时开口；它说出的文本是 `output.text`、语音是 `output.audio`（**同一路语音、同一音色**）。
- **不再有两套输出 / 两种声音**：实时流程里没有并发的第二次文本模型调用，页面也不用浏览器 TTS；`🔊 播放双工语音：开/关` 只负责用 Web Audio 顺序播放双工上游的 `output.audio`（24kHz 单声道 float32 PCM）。结果卡展示该次 burst 的 `output.text` 作为文字对照。
- **优先级：用户主动交互 > 主动侦测**：系统提示首条规则要求“用户直接说话、提问或插话时永远优先——立刻停止当前输出并回应用户，不抢话”。观察判定里：距用户人声起始 ≤4s 开始的模型 burst 是**用户优先回应**（`burst_user_spoke=true`），不计作主动侦测、也不能满足等待中的主动开口检查；只有用户没有直接交互时的模型开口才记为主动触发。
- **后端只做流上观察**：watcher 在 `_flush_duplex_input`（真实音频窗口 / 视频帧）与 `_on_duplex_event`（`output.text / output.audio / output.listen`）打点，维护感知信号与 speech burst，并按 `evaluate_detection` 的触发口径（detected / behavior / action / proactive；话术/证据/指代/脱敏/记忆仅 `advisories` 参考）给出观察判定结果；没有额外模型调用，不会与双工抢输出。

## 2. 主动规则注入（双工会话 system_prompt）

`_build_proactive_duplex_prompt(scenario_id, still_threshold_seconds)` 生成：

```
[实时双工主动行为模式]
你正在通过实时全双工持续接收用户的麦克风语音与摄像头 / 屏幕画面（约 1 秒一帧）。请自己观察实时音视频，判断何时保持安静、何时主动开口；你的文本与语音输出使用同一个双工会话（同一音色）。
1. 优先级：用户直接说话、提问或插话时永远优先——立刻停止当前输出，听清并自然回应用户；用户说话期间不要继续播报，也不要抢在用户前面开口。
2. 只有在用户没有直接交互、且确实满足下面的主动条件时才主动开口；拿不准或时机不合适就保持安静（listen），不要为了表现而说话。
3. 主动开口简短、自然、符合你的口吻；不要复述规则，不要提到提示词或“检测”。
4. 同一次主动提醒后，如果用户没有回应，不要反复催促。
5. 场景规则：
<场景 live_prompt（act3 会把 {threshold_seconds}/{threshold_minutes} 替换为实际阈值，如 420 秒 / 7 分钟）>
```

| 场景 | `live_prompt` 规则摘要 |
| --- | --- |
| 第 1 幕 · 入座唤醒 | 早上用户第一次出现在镜头前 / 入座时主动打招呼，播报昨天《Q4 产品方案》还差第 6–7 页对比维度、下午 14:00 线上评审会（813 224），说明先调出资料与上版提纲 |
| 第 2 幕 · 中途打断 & 聊咖啡 | 用户在你播报时插话，立刻停下并自然接话；记得用户前几天都点瑞幸，可建议换换口味 |
| 第 3 幕 · 打开 PPT 卡壳 | 屏幕同一页长时间不动时不要打扰；连续静止达到 `{threshold_seconds}` 秒且用户没说话时才轻声提醒「停了 N 分钟没动，这一页 PPT 有什么困难吗？」；未达阈值保持安静 |
| 第 4 幕 · 指代消解 & 脱敏改写 | 用户用“这块 / 这里 / 这段”指代时结合屏幕画面锁定所指段落（如第 7 页「端侧量化与并发调度」），给 3 个商务改写版本；说明需本地脱敏（`⟨DOC_1⟩` / `⟨ORG_1⟩` / `⟨AMOUNT_1⟩`）后再出网 |
| 第 5 幕 · 回写记忆 & 离开休眠 | 用户离开镜头时进入休眠、保持安静；记住本轮变化（咖啡偏好变化、汇报优先结论 + 业务价值） |

`live_prompt` 只含“怎么做”的规则，不包含 `expected` 判分字段；场景切换在开启会话前选择（prompt 在创建会话时固定，运行中场景下拉锁定）。

## 3. 观察判定（无模型调用）

### 3.1 信号与 burst

- 真实感知：音频 RMS 人声活动（`voiced` / `speech_onsets`）、**打断候选**（人声起始时双工模型正在输出）、视频帧 blake2b 哈希（`frame_changed` / `frame_same`、`still_seconds`、60s 观察点 `still_watch` 与阈值 `still_threshold`）、`output.text / output.audio` 输出状态。
- **speech burst**：双工模型连续的 `output.text / output.audio` 片段间隔 < `BURST_GAP_SECONDS`（1.2s）归并为一次 burst；起点距最近用户人声起始 ≤ `USER_REPLY_WINDOW`（4s）记为 `burst_user_spoke=true`（用户优先回应），否则为模型主动开口。

### 3.2 触发的观察（pending check）

| `trigger` | 何时启动 | `expect` 与判定 |
| --- | --- | --- |
| `manual_cue` | 页面「✅ 我已完成该动作（开始判定）」或 `POST .../live/{sid}/cue`（`/evaluate` 同义） | 按当前场景检查点：`speak`（等待模型在 `wait_timeout_seconds` 内主动开口，默认 12s）、`reply`（等待用户发言后模型回应）、`quiet` / `sleep`（`quiet_window_seconds` 内保持安静则 PASS，提前主动开口则 FAIL）；自由场景记为自由观察（不判分） |
| `barge_in` / `user_speech` | 第 2/4 幕用户开口（`auto=true` 时自动，打断候选优先标 `barge_in`） | `reply`：用户发言后观察窗内出现模型回应 burst → PASS（`barge_in` / `barge_in_reply` 或 `deictic_reference` / `cloud_rewrite`）；超时未回应 → FAIL |
| `still_watch` | 第 3 幕画面静止达 60s（`auto=true`） | `quiet`：观察窗内模型未主动开口 → PASS（`no_action / listen`）；提前开口 → FAIL |
| `still_threshold` | 第 3 幕画面静止达 `still_threshold_seconds`（默认 420s） | `speak`：等待模型主动开口（`screen_stall / speak / proactive=true`）；超时 → FAIL |
| `proactive_speech` | 无 pending 时模型主动开口（`auto=true`、非用户回应） | 第 1 幕 / 第 3 幕达阈值 → 直接 PASS；第 3 幕未达阈值 → FAIL（过早开口）；自由场景 → 自由观察 |

**语义细节**：用户主动发言时，即使有等待中的 `quiet`/`speak` 检查，模型的用户回应 burst 也不会被算作主动开口/提前开口（用户优先）；等待中的 `speak` 检查继续等“不伴随用户发言”的主动 burst，超时则 FAIL。

### 3.3 结果形状

观察判定与离线结果共用同一 UI/落库结构：`{run_id, live:true, observer:true, source:"duplex_model_output", trigger, scenario_id, checkpoint_id, passed, score, checks, advisories, parsed, raw_output(=output.text), model:{..., voice:"duplex_output.audio", observer:true}, live_state, created_at}`；`parsed` 由观察者根据双工模型的实际输出构造（`detected/behavior/proactive/action/utterance/evidence/reason`），再交给 `evaluate_detection` 判触发。`quiet` 判定构造 `no_action/listen`（第 5 幕构造 `user_absent/sleep`），`reply` 判定构造 `barge_in/barge_in_reply` 或 `deictic_reference/cloud_rewrite`。

## 4. 页签 08 页面

1. **A. 实时双工会话（演绎环境）**：模式（`video` = 麦克风 + 摄像头/屏幕；`audio` = 仅麦克风）、人格、侦测场景（五幕 + 自由观察）、自动观察、等待响应 s、安静观察 s、静止阈值 s；`▶ 开启实时双工并侦测` / `■ 结束会话` / `✅ 我已完成该动作（开始判定）` / `🔊 播放双工语音：开|关` / `打开摄像头预览` / `共享屏幕`；摄像头与屏幕预览；实时采集统计（麦克风分片/KB、视频帧/KB、来源、双工模型自身侦测已观察判定次数、双工语音输出收到段数）。
2. **B. 演绎脚本与实时感知**：剧情、原句、演绎步骤（`frames[].cue`）、记忆背景、策略约束；当前提示条（pending 观察 / 打断候选 / 画面静止 / 人声 / 第 2/4 幕直接说话提示 / 演绎提示）；感知信号 chips（运行、输入窗口、人声 RMS、打断候选、双工模型输出、画面、静止、等待观察剩余秒数、最近错误）；真实双工事件时间线（`vad_speech_start` / `barge_in` / `frame_changed` / `frame_same` / `frame_still` / `speaking` / `check_started` / `decision`）。
3. **C. 观察判定结果**：最新在上，结果卡显示 PASS/FAIL/自由、`双工模型自身输出` 标签、触发来源、核心判定项、参考项（灰色）、**双工模型本次话语（`output.text`；语音已由同一 `output.audio` 实时播放）**、模型判定、证据、理由、原始文本。
4. **D. 最近检测记录**：实时与离线同表（`chief_proactive_runs`），实时记录带「双工实时」标签，点击展开详情（含 `live_state`）。

## 5. 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/chief/proactive/live/{session_id}` | 会话快照 + watcher 状态（`signals / timeline / results / pending_check / last_burst / observer:"duplex_model"`） |
| `POST` | `/api/chief/proactive/live/{session_id}/start` | 更新观察参数：`{scenario_id?, persona_id?, auto?, still_threshold_seconds? (1–3600), wait_timeout_seconds? (1–60), quiet_window_seconds? (1–60), voice_rms? (0.001–0.5), use_memories?}` |
| `POST` | `/api/chief/proactive/live/{session_id}/stop` | 停止观察（会话继续） |
| `POST` | `/api/chief/proactive/live/{session_id}/cue` | 手动标记“我已完成该动作”并启动观察；返回 `{accepted, pending, watcher, session}`；`/evaluate` 为同义别名 |
| `POST` | `/api/chief/realtime/sessions` | 创建双工会话；传 `proactive:{scenario_id?, still_threshold_seconds?, auto?, wait_timeout_seconds?, quiet_window_seconds?, ...}` 会注入主动规则到 `system_prompt` 并开启观察 watcher |
| `GET/POST` | `/api/chief/proactive/capabilities`、`/scenarios`、`/runs[/{id}]` | 能力（含 `live_mode:"duplex_model_observer"`）、场景定义、记录 |
| `POST` | `/api/chief/proactive/evaluate`、`/run` | **离线脚本自检**（保留）：单检测点 / 整场，使用独立文本模型 + `images`（≤2 张）；与实时双工无关 |

错误语义：未知会话 / 场景 / 记录 → 404；非法参数 → 400；离线路径模型忙 → 409。FastAPI 主入口与旧版 `--legacy-server` 均已注册；`GET /chief/proactive` 别名同时生效。

## 6. 运行

```powershell
cd companion_demo
# 1) 零 Key Mock：验证实时链路、观察判定与页面（MockDuplexTransport 第二轮输入起固定回显 mock 文本/音频）
.venv\Scripts\python -m companion --mock --no-browser --port 8765
#    http://127.0.0.1:8765/chief#proactive

# 2) 云端 MiniCPM-o Realtime：配置 MAP_API_KEY 后 —— 双工模型自身按主动规则侦测/开口
.venv\Scripts\python -m companion --no-browser
#    http://127.0.0.1:8765/chief#proactive
```

操作：选场景 →「▶ 开启实时双工并侦测」（允许麦克风/摄像头）→ 按左侧演绎步骤表现（第 2/4 幕直接对麦克风说话/插话；其他幕做完动作后点「✅ 我已完成该动作（开始判定）」）→ 结果卡与时间线实时显示观察判定；`🔊 播放双工语音` 控制双工模型语音播放；「■ 结束会话」释放设备。

**provider 边界**：Chief 双工只在 `provider=mock` 或 `minicpm_realtime` 可用；`hackson`（N1X，`config/chief.n1x.json`）下双工 transport 为 `unsupported`（既有 P2 限制），页面提示开启失败。N1X 工作台是浏览器直连 N1X `/ws` 的实时双工，不在 Chief 双工观察器覆盖范围；要用于 N1X 工作台需在 N1X 双工侧注入同样的主动规则 / 输出通道（后续工作）。

## 7. 已验证事实与未覆盖边界

- 已验证（`--mock`）：`proactive` 创建会话后 `init_payload["system_prompt"]` 含 `[实时双工主动行为模式]` 与优先级 / 场景规则；watcher 从真实音频窗口与视频帧提取信号；观察状态机（主动开口 PASS、过早开口 FAIL、安静观察 PASS、阈值开口 PASS、超时 FAIL、用户优先回应 PASS、用户回应不满足主动检查、休眠保持安静 PASS、cue 手动观察）全部通过；`tests/test_proactive.py` 29 项通过。
- **真实模型效果未在本机验证**：无 N1X SSH 转发与 `MAP_API_KEY`，内置浏览器访问 localhost 被代理拦截；接 `minicpm_realtime` 后需在浏览器实测双工模型自身在实时音视频中执行主动规则（入座问候、插入打断、7 分钟静止提醒、指代改写、离开安静）的效果与延迟。`--mock` 的上游不是行为模拟器，只用于验证链路/状态机/页面。
- 声音：实时模式只用双工 `output.audio` 一种声音；浏览器不再合成 TTS。
- 画面静止按连续 JPEG 字节哈希判断，更适合屏幕共享画面；音频侧只有 RMS 人声活动（无 ASR），第 4 幕的语义由双工模型直接听用户语音完成，观察判定只判是否回应用户。

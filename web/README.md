# Deskstaff Web Frontend (`web/`)

基于 `personal_staff/docs/frontend-design.md` v0.1 重构的新一代前端工程。

## 技术栈
- React 18 + TypeScript + Vite
- Tailwind CSS + CSS Design Tokens（`src/styles/tokens.css`，沿用 `banner.svg` 黑曜石视觉）
- Zustand 状态管理（`src/stores/*`）
- Framer Motion 动效 + Lucide React 线性图标（零 Emoji）

## 启动与构建
```bash
cd web
npm install
npm run dev      # 默认 http://127.0.0.1:5173，已代理 /api 与 /ws 到 127.0.0.1:8000
npm run build    # 生产构建输出至 dist/
```

## 完整流程
1. **初始化阶段（录用前不启动挂件与 Dashboard）**
   - 打字机开场 → 发布招聘岗位（雷达广播 + 合成音效）→ 12 份直角 A4 简历悬停左右滑筛选（带回收站捞回）→ 实时面试弹窗（含 5 维人格特征向量）→ `OFFER GRANTED` 盖章 → 10 秒入职引导（称呼 / 勿扰时段 / 挂件位置）。
2. **启动阶段（录用后同步给后端）**
   - 调用 `POST /api/personas/{id}/hire` 传递完整 `traits_vector`、风格预设、招聘需求与偏好。
   - 自动连接 `WS /ws` 并激活 7 态桌面挂件与 7 页 Dashboard（工作台 / 会话 / 候选人 / 记忆 / 任务 / 隐私 / 设置）。
   - 无后端时自动回落高保真本地事件流模拟，可直接演示全部核心卖点。

## 后端对接契约

### `POST /api/personas/{id}/hire` 请求体
```json
{
  "staff_id": "sec_lin_strict",
  "name": "林致远",
  "mbti": "INTJ",
  "category": "strict",
  "personality_type": "严谨项目型",
  "traits_vector": {
    "openness": 74,
    "conscientiousness": 96,
    "extraversion": 36,
    "agreeableness": 54,
    "emotionalStability": 91
  },
  "work_style": "目标导向 · 结构化拆解 · 结论先行",
  "specialties": ["项目排期拆解", "会议纪要闭环"],
  "quirk": "...",
  "tone_presets": { "default": {}, "serious": {}, "relaxed": {} },
  "hiring_brief": { "title": "...", "styles": [], "needs": [] },
  "preferences": { "callName": "你", "dndStart": "22:30", "dndEnd": "08:00", "petEdge": "right" },
  "launch_pet": true
}
```

### 其他 REST 接口（无后端时自动回落展示内置数据）
- `GET /api/health` · `GET /api/metrics/today`
- `GET /api/state`（返回 `{ onboarded, staff_id, traits_vector, preferences }`，新标签页/挂件点击打开直达工作台）· `POST /api/state/reset`（「炒了他」清空入职态）
- `GET /api/permissions` · `POST /api/permissions/{screen|camera|mic|accessibility}` · `POST /api/permissions/open-settings`（配合 `desktop/os_permissions.py` 使用）
- `POST /api/perception/capture`（截图提问触发后端抓屏）
- `GET /api/personas` · `PATCH /api/personas/{id}/traits` · `POST /api/personas/{id}/reject`
- `GET /api/sessions/latest`
- `GET /api/tasks` · `POST /api/tasks` · `PATCH /api/tasks/{id}`（后端显式拒绝时自动回滚）
- `GET /api/memory?layer=&q=` · `POST /api/memory` · `PATCH /api/memory/{id}` · `DELETE /api/memory/{id}`
- `GET /api/privacy/audit?limit=50` · `GET /api/privacy/audit/{id}/diff` · `DELETE /api/privacy/audit/{id}/mappings`
- `GET /api/policy` · `PATCH /api/policy`
- `PATCH /api/preferences`（勿扰时段 / 称呼 / 挂件位置）

### WebSocket `/ws` 事件
支持 `state` / `intent` / `asr.partial` / `asr.final` / `llm.delta` / `llm.done` / `task.update` / `memory.write` / `privacy.request` / `proactive.suggest`。前端向后端发送 `{ "type": "chat.send", ... }` 与 `{ "type": "interrupt" }`。

### 实时感知上行 WebSocket `/ws/perception`
全局单例 `src/lib/perception.ts`（内联 Web Worker 定时器抗后台节流），切页或收起面板后仍持续传输：
```jsonc
// 摄像头 / 桌面截图（默认 1s 一帧，JPEG 压缩）
{ "type": "perception.frame", "channel": "camera" | "screen", "ts": 1734580000000, "mime": "image/jpeg", "width": 640, "height": 480, "data": "<base64>" }

// 麦克风实时音频（PCM16, 16kHz 单声道）
{ "type": "perception.audio", "ts": 1734580000000, "sample_rate": 16000, "format": "pcm16", "data": "<base64>" }
```

## 快捷键
- `⌘ / Ctrl + K`：命令面板
- `Esc`：立即打断当前输出（≤ 120ms）
- `⌘ / Ctrl + Enter`：会话发送
- `← / →`：简历筛选左滑淘汰 / 右滑面试

# Deskstaff OS 级置顶桌面挂件 (`desktop/pet.py`)

对应 `personal_staff/docs/frontend-design.md` §3 & §6：使用 PySide6 实现**真正悬浮在所有应用之上**（含 macOS 全屏应用）的透明无边框置顶窗口。

## 安装与启动
```bash
pip install PySide6 websockets
python3 desktop/pet.py
```

## 与后端联动
- 挂件默认订阅 `ws://127.0.0.1:8000/ws`，与 `web/` 控制面板共享同一条事件流（`state` / `asr.partial` / `proactive.suggest` / `task.update` / `privacy.request`）。
- 后端在收到 `POST /api/personas/{id}/hire`（含 `launch_pet: true`）后，直接通过 `subprocess.Popen(["python3", "desktop/pet.py"])` 拉起即可实现**「初始化完成 → 自动唤醒系统级桌面挂件」**。
- 单击挂件：若正在 `speaking/thinking` 则立即打断转 `listening`，否则在浏览器打开/聚焦 `http://127.0.0.1:5173`。
- 拖拽支持 12px 贴边吸附；右键菜单支持安静 30 分钟、唤醒、打开面板、退出。

## 系统 OS 权限检测与 Web 控制桥接 (`desktop/os_permissions.py`)
零第三方依赖，可独立检测 macOS TCC（屏幕录制 / 摄像头 / 麦克风 / 辅助功能）并提供 HTTP 控制接口对接 `web/`：
```bash
python3 desktop/os_permissions.py --check    # 打印当前 OS 权限 JSON
python3 desktop/os_permissions.py --request  # 依次触发缺失的系统授权/打开系统设置
python3 desktop/os_permissions.py --serve    # 启动 HTTP 桥接（127.0.0.1:8000）
```
- `GET /api/permissions`：返回各通道 `status`（`granted | denied | not_determined | unknown`）、`enabled`、`active`。
- `POST /api/permissions/{screen|camera|mic|accessibility}`：`{ "enabled": true/false }` 触发授权并启停后台采集（在 `on_capture_toggle()` 接入 `mss` / `cv2` / `sounddevice` 线程即可）。
- `POST /api/permissions/open-settings`：`{ "channel": "screen" }` 一键打开系统「隐私与安全性」对应页面。

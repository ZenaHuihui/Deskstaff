# Deskstaff React 工作台

访问 `?demo=morning` 进入独立的 [早间开工演示](../Deskstaff-current.md#录制早间开工演示)，不写正式数据。

首次运行请先完成 [本机语音转写与人格演化配置](../companion_demo/docs/Adaptation.md)。

前端使用 React 18、TypeScript、Vite、Zustand、Tailwind CSS 和 Framer Motion。先按 [项目说明](../README.md) 启动 Chief 和模型端口。

```bash
cd web
npm ci
npm run dev
```

工作台监听 [127.0.0.1:5173](http://127.0.0.1:5173/)。开发和预览均通过 Vite 同源转发 API 和 WebSocket。单独打开构建后的 HTML 无法使用这些转发规则。隔离测试时，可指定 `DESKSTAFF_PORT=8789 npm run dev -- --port 5174` 连接另一个数据库实例。

## 浏览器操作

1. 首次使用时发布岗位，选择候选人并面试。面试问题独立请求模型，录用和入职结束后才保存工作台配置。
2. 打开「性格」，修改五个滑杆后点击「保存」。刷新后应保留数值。通话中会分别提示推理端收到新配置和新配置首次参与计算。
3. 在「会话」输入问题，按 Enter 发送。开启摄像头后，文字请求会附最近一帧。截图提问使用浏览器屏幕共享，可只选择一个窗口。
4. 点击「语音」发起连续通话。摄像头或屏幕有画面时随声音送帧，同时开启时实时帧上方为屏幕，下方为摄像头。通话中发送文字会随下一块声音补充给模型。模型自行决定回复时机。切到其他页面或收起面板不会停麦。按 Esc 或「结束语音」结束通话，摄像头和屏幕共享各自关闭。
5. 文字对话会查找长期记忆。明确要求「记住……」会在当轮尝试写入合适的事实，也可以在「记忆」中手动新增、整理、自然语言搜索或暂停检索单条记忆。删除操作有 5 秒撤销期，等待提交后再关闭页面。
6. 输入任务并点击「派发子任务」。看板会展示模型任务的状态和结果摘要。手动卡片可拖动，模型任务由后端管理。可以在任务看板审核外派或查看成稿。
7. 麦克风、相机和屏幕由浏览器按需授权。独立的桌面权限桥为可选项，检查系统权限时才需要 `desktop/os_permissions.py --serve`。

## 验证

使用 Node.js 24 在 `web` 目录执行。单元测试覆盖五维映射、SSE 分片与中断、语音分段和编解码。真机验收见 [工作台接口](../companion_demo/docs/Dashboard.md)。

```bash
node --test tests/*.mjs
npm run build
npm run preview
```

预览默认也使用 5173，启动前先结束同端口开发服务。用 ⌘/Ctrl + K 打开命令面板，Esc 可中断当前文字输出或通话。

## 公网子路径

在 `web` 目录中用 `VITE_PUBLIC_N1X=1 npm run build -- --base=/deskstaff/` 生成公网版。此版本面向 N1X 的 Python 3.10 转写服务，麦克风分句使用 IMA 压缩，工作台隐藏本机调试台入口。常规 `npm run dev` 和 `npm run build` 继续使用 PCM16。

将 `dist` 放在相同的 HTTPS 子路径下。该路径及下列转发都需登录保护。过滤非本站 Origin，转发时移除浏览器的 Authorization 和 Cookie。

| 相对子路径 | 目标 |
| --- | --- |
| `api/chief/dashboard/*`、`api/chief/health` | Chief 对应接口 |
| `api/chief/stream`、`api/chief/chat/stream`、`api/chief/memory/consolidate` | Chief 对应接口，关闭 SSE 缓冲 |
| `ws/perception` | MiniCPM 的 `/ws`，启用 WebSocket 升级 |

反向代理只需对外提供上述工作台能力。保留开发者控制台、系统权限桥和模型端口在内网。公网与本地实例可以用 `--db` 分别指定数据库。单个实例中所有访问者共用同一份长期记忆。

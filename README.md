# Deskstaff

[早间开工演示、录制快捷键与当前联调说明](Deskstaff-current.md)

首次运行请先完成 [本机语音转写与人格演化配置](companion_demo/docs/Adaptation.md)。

React 工作台通过 Chief 后端使用 N1X 上常驻的 MiniCPM-o 4.5 和独立 Qwen3-Embedding-0.6B 服务。工作台支持候选人面试、五维人格调整、图文对话、实时音视频、任务和长期记忆。

## 本机启动

先按 [N1X 联调说明](companion_demo/docs/N1X.md) 检查三个推理端口及 SSH 转发。仓库包含应用、模型接口适配和嵌入服务代码。MiniCPM 推理引擎与两份模型权重需在 N1X 上单独部署。

在仓库根目录打开两个终端。第一个终端运行 Python 后端。

```bash
cd companion_demo
data/asr-venv/bin/python run_chief.py --config config/chief.n1x.json --no-browser
```

第二个终端运行前端。首次安装或依赖锁文件变更时执行 `npm ci`。

```bash
cd web
npm ci
npm run dev
```

打开 [React 工作台](http://127.0.0.1:5173/) 完成录用，在「会话」内发送文字、打开摄像头或开启语音。[幕僚控制台](http://127.0.0.1:8788/chief) 可用于查看任务产物、审批外派请求和检查嵌入服务。应用面向单人本机使用，保持回环地址监听。

- [浏览器操作和前端测试](web/README.md)
- [工作台接口与音视频协议](companion_demo/docs/Dashboard.md)
- [模型端口、启动恢复和真机测试](companion_demo/docs/N1X.md)
- [Chief 原有功能与其他配置](companion_demo/README.md)

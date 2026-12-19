# 实时通话记忆和五维人格演化

此功能由 Deskstaff 工作台、Chief 和 N1X 协同完成。单独访问推理端的 WebSocket 时，上层应用需要自行调用以下接口。后端面向单人本机运行，多个角色共用使用者的长期记忆。人格基准和变化记录仅属于当前雇员。

## 使用方式

在「性格」页可以分别控制「自动演化」和「通话长期记忆」。两项首次默认开启，直接切换角色时保留开关选择。手动保存滑杆会设置新的演化基准，清空此前的调整记录及行为计数。两项都关闭时，工作台停止向本机转写器提交新的音频片段，实时推理仍按原协议接收声音。

- 通话时说「请记住，我每天早上都喝温豆浆」。见到写入提示后可到「记忆」页校正。结束通话再拨入，问「我每天早上喝什么」。通话中键入补充文字也走同样的检索流程。
- 在语音或文字中说「回答简短一点，温柔一点」，查看性格页的变化。通话时先看 `personality_updated` 的版本号，再看相同版本的 `ack.revision_steps` 是否大于 0。文字端在成功回答后调整，下一次请求从 `done.inference.personality` 核对数值。
- 在「记忆」里暂停或删除一条记忆后，后续检索会排除该条。已经进入模型当前上下文的内容要等结束通话后才会清除。关闭通话记忆不删除旧记录，也不关闭文字会话的记忆检索。

## 在 Mac 配置离线转写

已配置的机器可直接用下方最后一条命令启动。首次安装在 `companion_demo` 目录中依次执行。此配置在 Apple Silicon、Python 3.14 环境验证。需要已启动的 [N1X 服务与端口转发](N1X.md)。

```bash
python3 -m venv data/asr-venv
data/asr-venv/bin/python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --only-binary=:all: sherpa-onnx==2.0.4 numpy==2.5.5
mkdir -p data/sensevoice
ASR_URL='https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07'
curl -fL -C - "$ASR_URL/model.int8.onnx" -o data/sensevoice/model.int8.onnx
curl -fL "$ASR_URL/tokens.txt" -o data/sensevoice/tokens.txt
data/asr-venv/bin/python run_chief.py --config config/chief.n1x.json --no-browser
```

首段转写前，后端会按固定版本校验两个文件的 SHA-256。转写器使用 Mac CPU，推理主模型及 Qwen 保持在 N1X。缺少模型、文件不完整或未安装依赖时，通话仍可继续，语音记忆和语音驱动的演化不可用。文字输入不依赖转写器。

## 数据流与限制

1. 原音视频通道保持运行。浏览器额外按停顿切出用户麦克风片段，单段最长 24 秒，送同源业务后端。转写片段仅供当前页面显示和计算。应用不保存原始录音、整段通话转写和助手语音回复。环境声、扬声器回声和识别错误都可能影响记录，建议佩戴耳机。通话原始媒体仍会送往 N1X，不能把浏览器后台采集当作已停止。
2. 提取规则限于中文明确的记忆请求和一部分稳定偏好，过滤常见疑问、敏感字段及风格反馈。记录以「实时通话」为来源写入现有 SQLite 和 Qwen 向量索引。相同内容不重复创建。内容过滤不能识别所有敏感信息，避免说出密码等隐私数据。
3. 默认用 Qwen 检索。向量请求超出 650 毫秒、服务不可用或已有查询未结束时，用最近 200 条有效记录中的关键词重合匹配。最多两条事实随当次音频或补充文字发送。语音命中记忆时一并附上当句转写，帮助模型对应问题和答案。浏览器在本机模式下最多等待 1 秒，公网 N1X 构建最多等待 1.35 秒，拥塞时缩短到 400 毫秒，超时后继续发送媒体，避免把迟到的事实放入下一句。
4. 五维属性由可解释的中文规则驱动。明确偏好每次每维最多增减 3 分，两次主动打断已有内容的文字回复使外向性降低 1 分，两次完成手动任务使尽责性提高 1 分。每维限制在 0 到 100，且相对基准最多上下浮动 15 分。保留最近八条调整记录。规则可能误解反讽、方言、否定和转述，可暂停演化或手动修正。
5. 人格数值单独经 `personality` 和 `set_personality` 传递，模型在第 24 层注入向量。事实由文本上下文传入，规则不会把五维值或人格指令拼入记忆上下文。此过程不训练模型权重。向量注入成功也无法保证每次回复体现明显差异。

## 接口

先从 `GET /api/chief/dashboard/state` 获取当前 `generation`、`version`、`traits_vector`、`learning`、`call_memory`、`baseline` 和 `changes`。手动保存、录用、切换开关后，请使用回包中新的 `profile.generation`，并忽略旧版本事件。对同一个事件重试时复用 `event_id`，最近 128 个 ID 去重。

`POST /api/chief/dashboard/interaction` 接收以下格式。语音用 `kind=voice` 和 `pcm` 字段，默认 `codec=pcm16`，内容为 16 kHz 单声道小端 PCM16 的 Base64。公网 N1X 构建使用 `codec=ima4`，同样在 `pcm` 字段传 Base64。每句以零状态独立编码为 IMA ADPCM，高位半字节在先，最长 24 秒。N1X 的 Python 3.10 提供解码所需的 `audioop`。文字用 `kind=supplement`。行为事件用 `interrupt` 或 `complete`，不需要文字。

```json
{"kind":"supplement","text":"我早上喝什么？","generation":"替换为当前值","event_id":"call_001_turn_02"}
```

回包包含 `profile`，根据事件可附 `transcript`、`saved`、`hits`、`retrieval` 或 `warning`。推理客户端根据返回的事实和向量组装 [通话消息](Dashboard.md)，不能直接把整个返回对象交给模型。

`PATCH /api/chief/dashboard/adaptation` 可以单独修改一个或两个开关。

```json
{"generation":"替换为当前值","learning":true,"call_memory":false}
```

普通文字 `POST /api/chief/chat` 和 `/api/chief/chat/stream` 继续传归一化的 `personality`。另附 `interaction` 对象，包含 `generation` 和 `event_id`，主会话成功完成后返回新的 `profile`。面试、模型回复和失败请求不会作为学习输入。
